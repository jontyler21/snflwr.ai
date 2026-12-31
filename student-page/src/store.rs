//! Students, who is signed in, and their chats.
//!
//! One SQLite file. The words of a chat are sealed (sealed.rs). Names, times and how many
//! messages there are can be read by somebody who has the file.
//!
//! No function here gives one student's chat to another person, and none lists chats
//! without a student: what an adult may read is decided by snflwr-api alone.

use std::path::Path;
use std::sync::{Arc, Mutex, PoisonError};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use clap::ValueEnum;
use rusqlite::types::{Assign, FromSql, FromSqlError, FromSqlResult, ToSql, ValueRef};
use rusqlite::{Connection, ErrorCode, OptionalExtension, TransactionBehavior, params};
use serde::Serialize;
use sha2::{Digest, Sha256};
use thiserror::Error;

use crate::sealed::{Sealer, Unreadable};

/// The name of a chat until snflwr-api has named it, as in core of snflwr-api.
pub const NEW_CHAT: &str = "New chat";

/// How long to wait for another process that is writing.
const PATIENCE: Duration = Duration::from_secs(10);

/// How long a student stays signed in on a device, as before: four weeks.
pub const SIGN_IN_LASTS: Duration = Duration::from_secs(28 * 24 * 3600);

const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS about (
    name TEXT PRIMARY KEY,
    sealed BLOB NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS students (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    snflwr_user TEXT NOT NULL UNIQUE,
    layout TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at INTEGER NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS sign_ins (
    token_hash BLOB PRIMARY KEY,
    student_id TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    ends_at INTEGER NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS sign_ins_of_student ON sign_ins(student_id);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    student_id TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    title BLOB NOT NULL,
    used_at INTEGER NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS chats_of_student ON chats(student_id, used_at DESC);
CREATE TABLE IF NOT EXISTS messages (
    position INTEGER PRIMARY KEY,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    text BLOB NOT NULL,
    is_whole INTEGER NOT NULL,
    written_at INTEGER NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS messages_of_chat ON messages(chat_id, position);
";

#[derive(Debug, Error)]
pub enum StoreError {
    #[error("the database failed: {0}")]
    Database(#[from] rusqlite::Error),
    #[error(transparent)]
    Unreadable(#[from] Unreadable),
    #[error(
        "the student is deleted, but the database was too busy to clear its log. \
         Run the same command again"
    )]
    StillInLog,
    #[error("STUDENT_PAGE_KEY is not the key that this database was made with")]
    WrongKey,
    #[error("no random numbers: {0}")]
    Random(#[from] getrandom::Error),
    #[error("a student with this name or this snflwr.ai account is there already")]
    Taken,
    #[error("the name needs a letter or a digit")]
    NoName,
    #[error("the work on the database was broken off")]
    BrokenOff,
}

/// How the page looks for a student.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, ValueEnum)]
#[serde(rename_all = "lowercase")]
pub enum Layout {
    /// Big buttons, few words, everything can be read aloud.
    Young,
    /// Compact, with the earlier chats beside the open one.
    Teen,
}

impl ToSql for Layout {
    fn to_sql(&self, place: Assign) -> rusqlite::Result<()> {
        place.assign_transient_text(match self {
            Self::Young => "young",
            Self::Teen => "teen",
        })
    }
}

impl FromSql for Layout {
    fn column_result(value: ValueRef<'_>) -> FromSqlResult<Self> {
        match value.as_str()? {
            "young" => Ok(Self::Young),
            "teen" => Ok(Self::Teen),
            _ => Err(FromSqlError::InvalidType),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Role {
    /// The words that the interface of snflwr-api has for the two.
    User,
    Assistant,
}

impl ToSql for Role {
    fn to_sql(&self, place: Assign) -> rusqlite::Result<()> {
        place.assign_transient_text(match self {
            Self::User => "user",
            Self::Assistant => "assistant",
        })
    }
}

impl FromSql for Role {
    fn column_result(value: ValueRef<'_>) -> FromSqlResult<Self> {
        match value.as_str()? {
            "user" => Ok(Self::User),
            "assistant" => Ok(Self::Assistant),
            _ => Err(FromSqlError::InvalidType),
        }
    }
}

pub struct NewStudent {
    pub name: String,
    pub snflwr_user: String,
    pub layout: Layout,
    pub password_hash: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Student {
    pub id: String,
    pub name: String,
    pub snflwr_user: String,
    pub layout: Layout,
}

#[derive(Debug, Serialize)]
pub struct ChatInList {
    pub id: String,
    pub title: String,
    pub used_at: i64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Message {
    pub role: Role,
    pub text: String,
    /// False for an answer that the student stopped or that broke off.
    pub whole: bool,
}

/// A chat to which the student has just added a message.
#[derive(Debug)]
pub struct Turn {
    pub chat_id: String,
    pub is_new: bool,
    /// Everything in the chat, the new message last.
    pub messages: Vec<Message>,
}

#[derive(Clone)]
pub struct Store {
    inner: Arc<Inner>,
}

struct Inner {
    db: Mutex<Connection>,
    sealer: Sealer,
}

impl Store {
    pub fn open(file: &Path, key: &[u8; 32]) -> Result<Self, StoreError> {
        Self::with(Connection::open(file)?, key)
    }

    fn with(mut db: Connection, key: &[u8; 32]) -> Result<Self, StoreError> {
        db.busy_timeout(PATIENCE)?;
        // A change that begins by reading would fail at once if another process, such as
        // one that adds a student, writes in between.
        db.set_transaction_behavior(TransactionBehavior::Immediate);
        keep_a_log(&db)?;
        db.pragma_update(None, "foreign_keys", true)?;
        // What is deleted is overwritten in the file.
        db.pragma_update_and_check(None, "secure_delete", true, |_| Ok(()))?;
        let sealer = Sealer::new(key);
        let change = db.transaction()?;
        change.execute_batch(SCHEMA)?;
        check_key(&change, &sealer)?;
        change.commit()?;
        Ok(Self {
            inner: Arc::new(Inner {
                db: Mutex::new(db),
                sealer,
            }),
        })
    }

    /// Runs work on the database away from the threads that serve students.
    async fn run<T, F>(&self, work: F) -> Result<T, StoreError>
    where
        T: Send + 'static,
        F: FnOnce(&mut Connection, &Sealer) -> Result<T, StoreError> + Send + 'static,
    {
        let inner = Arc::clone(&self.inner);
        tokio::task::spawn_blocking(move || {
            // After a panic SQLite has rolled the transaction back, so it can go on.
            let mut db = inner.db.lock().unwrap_or_else(PoisonError::into_inner);
            work(&mut db, &inner.sealer)
        })
        .await
        .map_err(|_| StoreError::BrokenOff)?
    }

    pub async fn is_working(&self) -> bool {
        self.run(|db, _| Ok(db.query_row("SELECT 1", [], |_| Ok(()))?))
            .await
            .is_ok()
    }

    // -- students --------------------------------------------------------------------

    pub async fn add_student(&self, new: NewStudent) -> Result<(), StoreError> {
        let name = sign_in_name(&new.name);
        if !name.chars().any(char::is_alphanumeric) {
            return Err(StoreError::NoName);
        }
        self.run(move |db, _| {
            db.execute(
                "INSERT INTO students (id, name, snflwr_user, layout, password_hash, created_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
                params![
                    random_id()?,
                    name,
                    new.snflwr_user,
                    new.layout,
                    new.password_hash,
                    now()
                ],
            )
            .map_err(|problem| match problem.sqlite_error_code() {
                Some(ErrorCode::ConstraintViolation) => StoreError::Taken,
                _ => problem.into(),
            })?;
            Ok(())
        })
        .await
    }

    /// A new password also ends every sign-in. False when there is no such student.
    pub async fn set_password(&self, name: String, hash: String) -> Result<bool, StoreError> {
        self.run(move |db, _| {
            let change = db.transaction()?;
            let name = sign_in_name(&name);
            change.execute(
                "DELETE FROM sign_ins WHERE student_id = (SELECT id FROM students WHERE name = ?1)",
                [&name],
            )?;
            let changed = change.execute(
                "UPDATE students SET password_hash = ?2 WHERE name = ?1",
                [&name, &hash],
            )?;
            change.commit()?;
            Ok(changed == 1)
        })
        .await
    }

    /// Deletes the student, their sign-ins and their chats. False when there was none.
    pub async fn remove_student(&self, name: String) -> Result<bool, StoreError> {
        self.run(move |db, _| {
            let deleted = db.execute(
                "DELETE FROM students WHERE name = ?1",
                [sign_in_name(&name)],
            )?;
            // Also out of the log that SQLite keeps beside the file.
            let still_in_use: bool =
                db.query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |row| row.get(0))?;
            if still_in_use {
                return Err(StoreError::StillInLog);
            }
            Ok(deleted == 1)
        })
        .await
    }

    /// The student with this name, and the hash of their password.
    pub async fn student_named(
        &self,
        name: String,
    ) -> Result<Option<(Student, String)>, StoreError> {
        self.run(move |db, _| {
            Ok(db
                .query_row(
                    "SELECT id, name, snflwr_user, layout, password_hash
                     FROM students WHERE name = ?1",
                    [name],
                    |row| Ok((student(row)?, row.get(4)?)),
                )
                .optional()?)
        })
        .await
    }

    // -- signing in ------------------------------------------------------------------

    /// Signs a student in, and gives the secret that their browser keeps.
    pub async fn sign_in(&self, student_id: String) -> Result<String, StoreError> {
        self.run(move |db, _| {
            let token = hex(&random::<32>()?);
            let ends_at = now() + i64::try_from(SIGN_IN_LASTS.as_secs()).unwrap_or(0);
            let change = db.transaction()?;
            change.execute("DELETE FROM sign_ins WHERE ends_at <= ?1", [now()])?;
            change.execute(
                "INSERT INTO sign_ins (token_hash, student_id, ends_at) VALUES (?1, ?2, ?3)",
                params![hash_of(&token), student_id, ends_at],
            )?;
            change.commit()?;
            Ok(token)
        })
        .await
    }

    pub async fn sign_out(&self, token: String) -> Result<(), StoreError> {
        self.run(move |db, _| {
            db.execute(
                "DELETE FROM sign_ins WHERE token_hash = ?1",
                [hash_of(&token)],
            )?;
            Ok(())
        })
        .await
    }

    pub async fn signed_in(&self, token: String) -> Result<Option<Student>, StoreError> {
        self.run(move |db, _| {
            Ok(db
                .query_row(
                    "SELECT id, name, snflwr_user, layout FROM students
                     WHERE id = (SELECT student_id FROM sign_ins
                                 WHERE token_hash = ?1 AND ends_at > ?2)",
                    params![hash_of(&token), now()],
                    student,
                )
                .optional()?)
        })
        .await
    }

    // -- chats -----------------------------------------------------------------------

    pub async fn chats(&self, student_id: String) -> Result<Vec<ChatInList>, StoreError> {
        self.run(move |db, sealer| {
            let mut query = db.prepare_cached(
                "SELECT id, title, used_at FROM chats
                 WHERE student_id = ?1 ORDER BY used_at DESC, rowid DESC",
            )?;
            let mut rows = query.query([student_id])?;
            let mut chats = Vec::new();
            while let Some(row) = rows.next()? {
                let id: String = row.get(0)?;
                let title: Vec<u8> = row.get(1)?;
                chats.push(ChatInList {
                    title: sealer.open(&title_place(&id), &title)?,
                    used_at: row.get(2)?,
                    id,
                });
            }
            Ok(chats)
        })
        .await
    }

    /// The messages of a chat, or None when this student has no such chat.
    pub async fn messages(
        &self,
        student_id: String,
        chat_id: String,
    ) -> Result<Option<Vec<Message>>, StoreError> {
        self.run(move |db, sealer| {
            if !is_chat_of(db, &student_id, &chat_id)? {
                return Ok(None);
            }
            messages_of(db, sealer, &chat_id).map(Some)
        })
        .await
    }

    /// Adds what a student wrote to one of their chats, or to a new one. None when
    /// `chat_id` isn't a chat of theirs.
    pub async fn add_question(
        &self,
        student_id: String,
        chat_id: Option<String>,
        text: String,
    ) -> Result<Option<Turn>, StoreError> {
        self.run(move |db, sealer| {
            let change = db.transaction()?;
            let is_new = chat_id.is_none();
            let chat_id = match chat_id {
                Some(id) if is_chat_of(&change, &student_id, &id)? => id,
                Some(_) => return Ok(None),
                None => {
                    let id = random_id()?;
                    change.execute(
                        "INSERT INTO chats (id, student_id, title, used_at)
                         VALUES (?1, ?2, ?3, ?4)",
                        params![
                            id,
                            student_id,
                            sealer.seal(&title_place(&id), NEW_CHAT)?,
                            now()
                        ],
                    )?;
                    id
                }
            };
            add_message(&change, sealer, &chat_id, Role::User, &text, true)?;
            let messages = messages_of(&change, sealer, &chat_id)?;
            change.commit()?;
            Ok(Some(Turn {
                chat_id,
                is_new,
                messages,
            }))
        })
        .await
    }

    pub async fn add_answer(
        &self,
        chat_id: String,
        text: String,
        whole: bool,
    ) -> Result<(), StoreError> {
        self.run(move |db, sealer| {
            let change = db.transaction()?;
            // The student may have been removed while the tutor was writing.
            let is_there: bool = change.query_row(
                "SELECT EXISTS (SELECT 1 FROM chats WHERE id = ?1)",
                [&chat_id],
                |row| row.get(0),
            )?;
            if is_there {
                add_message(&change, sealer, &chat_id, Role::Assistant, &text, whole)?;
            }
            change.commit()?;
            Ok(())
        })
        .await
    }

    pub async fn name_chat(&self, chat_id: String, title: String) -> Result<(), StoreError> {
        self.run(move |db, sealer| {
            db.execute(
                "UPDATE chats SET title = ?2 WHERE id = ?1",
                params![chat_id, sealer.seal(&title_place(&chat_id), &title)?],
            )?;
            Ok(())
        })
        .await
    }
}

/// `Maya `, `maya` and `maya@snflwr.local` are the same student.
pub fn sign_in_name(typed: &str) -> String {
    let name = typed.trim().to_lowercase();
    match name.strip_suffix("@snflwr.local") {
        Some(short) => short.to_owned(),
        None => name,
    }
}

/// Lets others read while something is written. SQLite doesn't wait by itself when another
/// process opens the same new database in this moment.
fn keep_a_log(db: &Connection) -> rusqlite::Result<()> {
    let end = Instant::now() + PATIENCE;
    loop {
        match db.pragma_update_and_check(None, "journal_mode", "WAL", |_| Ok(())) {
            Err(problem)
                if problem.sqlite_error_code() == Some(ErrorCode::DatabaseBusy)
                    && Instant::now() < end =>
            {
                thread::sleep(Duration::from_millis(20));
            }
            result => return result,
        }
    }
}

fn check_key(db: &Connection, sealer: &Sealer) -> Result<(), StoreError> {
    const PLACE: &str = "about:key";
    let sealed: Option<Vec<u8>> = db
        .query_row("SELECT sealed FROM about WHERE name = ?1", [PLACE], |row| {
            row.get(0)
        })
        .optional()?;
    match sealed {
        Some(sealed) => sealer
            .open(PLACE, &sealed)
            .map(drop)
            .map_err(|_| StoreError::WrongKey),
        None => {
            db.execute(
                "INSERT INTO about (name, sealed) VALUES (?1, ?2)",
                params![PLACE, sealer.seal(PLACE, "snflwr.ai")?],
            )?;
            Ok(())
        }
    }
}

fn student(row: &rusqlite::Row<'_>) -> rusqlite::Result<Student> {
    Ok(Student {
        id: row.get(0)?,
        name: row.get(1)?,
        snflwr_user: row.get(2)?,
        layout: row.get(3)?,
    })
}

fn is_chat_of(db: &Connection, student_id: &str, chat_id: &str) -> Result<bool, StoreError> {
    Ok(db.query_row(
        "SELECT EXISTS (SELECT 1 FROM chats WHERE id = ?1 AND student_id = ?2)",
        [chat_id, student_id],
        |row| row.get(0),
    )?)
}

fn messages_of(
    db: &Connection,
    sealer: &Sealer,
    chat_id: &str,
) -> Result<Vec<Message>, StoreError> {
    let mut query = db.prepare_cached(
        "SELECT role, text, is_whole FROM messages WHERE chat_id = ?1 ORDER BY position",
    )?;
    let mut rows = query.query([chat_id])?;
    let mut messages = Vec::new();
    while let Some(row) = rows.next()? {
        let role = row.get(0)?;
        let sealed: Vec<u8> = row.get(1)?;
        messages.push(Message {
            role,
            text: sealer.open(&message_place(chat_id, role), &sealed)?,
            whole: row.get(2)?,
        });
    }
    Ok(messages)
}

fn add_message(
    db: &Connection,
    sealer: &Sealer,
    chat_id: &str,
    role: Role,
    text: &str,
    whole: bool,
) -> Result<(), StoreError> {
    db.execute(
        "INSERT INTO messages (chat_id, role, text, is_whole, written_at)
         VALUES (?1, ?2, ?3, ?4, ?5)",
        params![
            chat_id,
            role,
            sealer.seal(&message_place(chat_id, role), text)?,
            whole,
            now()
        ],
    )?;
    db.execute(
        "UPDATE chats SET used_at = ?2 WHERE id = ?1",
        params![chat_id, now()],
    )?;
    Ok(())
}

fn title_place(chat_id: &str) -> String {
    format!("title:{chat_id}")
}

fn message_place(chat_id: &str, role: Role) -> String {
    match role {
        Role::User => format!("question:{chat_id}"),
        Role::Assistant => format!("answer:{chat_id}"),
    }
}

fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .ok()
        .and_then(|since| i64::try_from(since.as_secs()).ok())
        .unwrap_or(0)
}

fn random<const N: usize>() -> Result<[u8; N], StoreError> {
    let mut bytes = [0_u8; N];
    getrandom::fill(&mut bytes)?;
    Ok(bytes)
}

fn random_id() -> Result<String, StoreError> {
    Ok(hex(&random::<16>()?))
}

fn hash_of(token: &str) -> Vec<u8> {
    Sha256::digest(token.as_bytes()).to_vec()
}

pub fn hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    bytes
        .iter()
        .flat_map(|byte| [byte >> 4, byte & 15])
        .map(|digit| char::from(DIGITS[usize::from(digit)]))
        .collect()
}

#[cfg(test)]
pub mod tests {
    use super::*;

    const KEY: [u8; 32] = [3; 32];

    pub fn empty() -> Store {
        Store::with(Connection::open_in_memory().expect("a database"), &KEY).expect("a store")
    }

    pub async fn with_student(store: &Store, name: &str, layout: Layout) -> Student {
        store
            .add_student(NewStudent {
                name: name.into(),
                snflwr_user: format!("snflwr-{name}"),
                layout,
                password_hash: crate::passwords::hash("tigercloudpiano").expect("a hash"),
            })
            .await
            .expect("added");
        let found = store.student_named(name.into()).await.expect("asked");
        found.expect("the student").0
    }

    async fn ask(store: &Store, who: &Student, chat: Option<&str>, text: &str) -> Option<Turn> {
        store
            .add_question(who.id.clone(), chat.map(str::to_owned), text.into())
            .await
            .expect("saved")
    }

    #[tokio::test]
    async fn a_chat_belongs_to_one_student() {
        let store = empty();
        let maya = with_student(&store, "maya", Layout::Young).await;
        let leo = with_student(&store, "leo", Layout::Teen).await;
        let turn = ask(&store, &maya, None, "Why is the sky blue?")
            .await
            .expect("a chat");
        assert!(turn.is_new);
        store
            .add_answer(
                turn.chat_id.clone(),
                "What do you see at sunset?".into(),
                true,
            )
            .await
            .expect("saved");
        let messages = |who: &Student| store.messages(who.id.clone(), turn.chat_id.clone());

        let hers = messages(&maya).await.expect("asked").expect("her chat");
        assert_eq!(hers.len(), 2);
        assert_eq!(hers[1].text, "What do you see at sunset?");
        assert!(messages(&leo).await.expect("asked").is_none());
        assert!(ask(&store, &leo, Some(&turn.chat_id), "hi").await.is_none());
        assert!(store.chats(leo.id.clone()).await.expect("asked").is_empty());
        assert_eq!(
            messages(&maya)
                .await
                .expect("asked")
                .expect("her chat")
                .len(),
            2
        );
    }

    #[tokio::test]
    async fn no_word_of_a_chat_is_readable_in_the_file() {
        let folder = std::env::temp_dir().join(format!(
            "snflwr-student-page-{}",
            random_id().expect("random")
        ));
        std::fs::create_dir(&folder).expect("a folder");
        let file = folder.join("student-page.db");
        {
            let store = Store::open(&file, &KEY).expect("a store");
            let maya = with_student(&store, "maya", Layout::Young).await;
            let turn = ask(&store, &maya, None, "marmalade").await.expect("a chat");
            let chat = turn.chat_id;
            store
                .name_chat(chat.clone(), "rhubarb".into())
                .await
                .expect("named");
            store
                .add_answer(chat, "gooseberry".into(), true)
                .await
                .expect("saved");
        }
        for entry in std::fs::read_dir(&folder).expect("the folder") {
            let bytes = std::fs::read(entry.expect("a file").path()).expect("its content");
            for word in ["marmalade", "rhubarb", "gooseberry", "tigercloudpiano"] {
                assert!(
                    !bytes
                        .windows(word.len())
                        .any(|part| part == word.as_bytes())
                );
            }
        }
        assert!(matches!(
            Store::open(&file, &[4; 32]),
            Err(StoreError::WrongKey)
        ));
        std::fs::remove_dir_all(&folder).expect("removed");
    }

    #[tokio::test]
    async fn a_new_password_signs_out_everywhere() {
        let store = empty();
        let maya = with_student(&store, "maya", Layout::Young).await;
        let token = store.sign_in(maya.id.clone()).await.expect("signed in");
        let seen = store.signed_in(token.clone()).await.expect("asked");
        assert_eq!(seen, Some(maya));
        assert!(
            store
                .set_password("Maya@snflwr.local".into(), "hash".into())
                .await
                .expect("changed")
        );
        assert!(store.signed_in(token).await.expect("asked").is_none());
        assert!(
            !store
                .set_password("leo".into(), "hash".into())
                .await
                .expect("asked")
        );
    }

    #[test]
    fn several_programs_may_open_a_new_database_at_once() {
        let folder = std::env::temp_dir().join(format!("student-page-{}", random_id().unwrap()));
        std::fs::create_dir(&folder).expect("a folder");
        let file = folder.join("student-page.db");
        let opened: Vec<_> = thread::scope(|threads| {
            let all: Vec<_> = (0..8)
                .map(|_| threads.spawn(|| Store::open(&file, &KEY).map(drop)))
                .collect();
            all.into_iter().map(|one| one.join().unwrap()).collect()
        });
        std::fs::remove_dir_all(&folder).expect("removed");
        for result in opened {
            result.expect("opened");
        }
    }

    #[tokio::test]
    async fn removing_a_student_removes_everything_of_theirs() {
        let store = empty();
        let maya = with_student(&store, "maya", Layout::Young).await;
        let turn = ask(&store, &maya, None, "hi").await.expect("a chat");
        store.sign_in(maya.id).await.expect("signed in");
        assert!(store.remove_student("maya".into()).await.expect("removed"));
        // An answer that was still being written has nowhere to go.
        store
            .add_answer(turn.chat_id, "late".into(), true)
            .await
            .expect("ignored");
        let left = store
            .run(|db, _| {
                let mut rows = 0;
                for table in ["students", "sign_ins", "chats", "messages"] {
                    rows += db.query_row(&format!("SELECT count(*) FROM {table}"), [], |row| {
                        row.get::<_, i64>(0)
                    })?;
                }
                Ok(rows)
            })
            .await
            .expect("counted");
        assert_eq!(left, 0);
    }

    #[tokio::test]
    async fn a_name_is_used_once() {
        let store = empty();
        with_student(&store, "maya", Layout::Young).await;
        let again = store
            .add_student(NewStudent {
                name: " MAYA".into(),
                snflwr_user: "another".into(),
                layout: Layout::Teen,
                password_hash: "hash".into(),
            })
            .await;
        assert!(matches!(again, Err(StoreError::Taken)));
    }
}
