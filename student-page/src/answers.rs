//! One message of a student, from the page to snflwr-api and back.
//!
//! WHAT A STUDENT SENT IS ALWAYS HEARD. The work goes on in a task of its own, so closing
//! the page can't stop a message on its way to the checks. Only when snflwr-api has it does
//! the end of the page's request reach snflwr-api too, which then decides what of its work
//! is still needed (api/routes/ollama_proxy/presence.py).
//!
//! The page gets one JSON object a line:
//!
//! ```text
//! {"chat":"5f…"}         which chat this is, first
//! {"text":"Let's look"}  the next words
//! {"failed":"…"}         in place of the rest, when there is no answer
//! {"title":"Fractions"}  the name of a new chat
//! {"done":true}          always last
//! ```

use std::collections::HashSet;
use std::pin::pin;
use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

use bytes::Bytes;
use serde::Serialize;
use tokio::sync::{mpsc, watch};
use tokio_util::task::TaskTracker;

use crate::store::{Store, StoreError, Student, Turn};
use crate::tutor::{Tutor, TutorError, Writer};

/// What a message handed to the connection needs at most to reach snflwr-api.
const ON_ITS_WAY: Duration = Duration::from_secs(1);
/// A page that takes nothing for so long is gone. The answer is saved all the same.
const PAGE_STANDS_STILL: Duration = Duration::from_secs(30);

/// Said when snflwr-api can't be reached. Nobody has read the message then, so this ends
/// with the sentence that snflwr-api adds in such cases (HELP_ANY_TIME in
/// core/proxy_messages.py).
pub const NO_ANSWER: &str = "I can't answer right now. Please send your question again in a \
    moment. If something is worrying you or you don't feel safe, tell a grown-up you trust, \
    or call or text 988 any time.";

#[derive(Serialize)]
#[serde(rename_all = "lowercase")]
enum Line<'a> {
    Chat(&'a str),
    Text(&'a str),
    Failed(&'a str),
    Title(&'a str),
    Done(bool),
}

/// Chats in which the tutor is writing. A second message has to wait for the answer.
#[derive(Clone, Default)]
struct Busy(Arc<Mutex<HashSet<String>>>);

struct Claim {
    busy: Busy,
    chat_id: String,
}

impl Busy {
    fn claim(&self, chat_id: &str) -> Option<Claim> {
        let mut chats = self.0.lock().unwrap_or_else(PoisonError::into_inner);
        chats.insert(chat_id.to_owned()).then(|| Claim {
            busy: self.clone(),
            chat_id: chat_id.to_owned(),
        })
    }
}

impl Drop for Claim {
    fn drop(&mut self) {
        let mut chats = self.busy.0.lock().unwrap_or_else(PoisonError::into_inner);
        chats.remove(&self.chat_id);
    }
}

pub enum Asked {
    Answering(mpsc::Receiver<Bytes>),
    NoSuchChat,
    StillAnswering,
}

#[derive(Clone)]
pub struct Answers {
    store: Store,
    tutor: Tutor,
    busy: Busy,
    running: TaskTracker,
}

impl Answers {
    pub fn new(store: Store, tutor: Tutor, running: TaskTracker) -> Self {
        Self {
            store,
            tutor,
            busy: Busy::default(),
            running,
        }
    }

    /// Takes a message, and gives the lines for the page.
    pub async fn ask(
        &self,
        student: Student,
        chat_id: Option<String>,
        text: String,
    ) -> Result<Asked, StoreError> {
        // In a task, because the page can be closed while the message is being saved.
        let (taken, answer) = tokio::sync::oneshot::channel();
        let this = self.clone();
        self.running.spawn(async move {
            let claim = match chat_id.as_deref().map(|id| this.busy.claim(id)) {
                Some(None) => {
                    let _ = taken.send(Ok(Asked::StillAnswering));
                    return;
                }
                claim => claim.flatten(),
            };
            let saved = this.store.add_question(student.id.clone(), chat_id, text);
            match saved.await {
                Ok(Some(turn)) => {
                    let _claim = claim.or_else(|| this.busy.claim(&turn.chat_id));
                    let (page, lines) = mpsc::channel(64);
                    let _ = taken.send(Ok(Asked::Answering(lines)));
                    this.answer(&student, &turn, page).await;
                }
                Ok(None) => {
                    let _ = taken.send(Ok(Asked::NoSuchChat));
                }
                Err(problem) => {
                    let _ = taken.send(Err(problem));
                }
            }
        });
        answer.await.unwrap_or(Err(StoreError::BrokenOff))
    }

    async fn answer(&self, student: &Student, turn: &Turn, page: mpsc::Sender<Bytes>) {
        let mut page = Page(Some(page));
        page.tell(&Line::Chat(&turn.chat_id)).await;
        let from = Writer {
            snflwr_user: &student.snflwr_user,
            chat_id: &turn.chat_id,
        };
        let (handed_over, on_its_way) = watch::channel(false);
        let left = page.left(on_its_way);
        let mut words = String::new();
        let outcome = {
            let arriving = pin!(self.pass_on(from, turn, handed_over, &mut words, &mut page));
            tokio::select! {
                outcome = arriving => Some(outcome),
                () = left => None,
            }
        };
        let whole = matches!(outcome, Some(Ok(()))) && !words.is_empty();
        if !words.is_empty()
            && let Err(problem) = self
                .store
                .add_answer(turn.chat_id.clone(), words, whole)
                .await
        {
            tracing::error!("an answer was not saved: {problem}");
        }
        if let Some(outcome) = outcome
            && !whole
        {
            match outcome {
                Err(problem) => tracing::error!("no answer: {problem}"),
                Ok(()) => tracing::error!("snflwr-api sent an empty answer"),
            }
            page.tell(&Line::Failed(NO_ANSWER)).await;
        }
        if turn.is_new {
            self.name(from, turn, &mut page).await;
        }
        page.tell(&Line::Done(true)).await;
    }

    async fn pass_on(
        &self,
        from: Writer<'_>,
        turn: &Turn,
        handed_over: watch::Sender<bool>,
        words: &mut String,
        page: &mut Page,
    ) -> Result<(), TutorError> {
        let mut answer = self.tutor.ask(from, &turn.messages, handed_over).await?;
        while let Some(next) = answer.next().await? {
            words.push_str(&next);
            page.tell(&Line::Text(&next)).await;
        }
        Ok(())
    }

    async fn name(&self, from: Writer<'_>, turn: &Turn, page: &mut Page) {
        let Some(question) = turn.messages.last() else {
            return;
        };
        let title = match self.tutor.name_for(from, &question.text).await {
            Ok(title) => title,
            Err(problem) => {
                tracing::warn!("a chat keeps the name \"New chat\": {problem}");
                return;
            }
        };
        page.tell(&Line::Title(&title)).await;
        if let Err(problem) = self.store.name_chat(turn.chat_id.clone(), title).await {
            tracing::error!("the name of a chat was not saved: {problem}");
        }
    }
}

/// The page that waits for the answer, for as long as it is there.
struct Page(Option<mpsc::Sender<Bytes>>);

impl Page {
    async fn tell(&mut self, line: &Line<'_>) {
        let Some(page) = &self.0 else { return };
        let mut bytes = match serde_json::to_vec(line) {
            Ok(bytes) => bytes,
            Err(problem) => {
                tracing::error!("a line for the page could not be written: {problem}");
                return;
            }
        };
        bytes.push(b'\n');
        if page
            .send_timeout(bytes.into(), PAGE_STANDS_STILL)
            .await
            .is_err()
        {
            self.0 = None;
        }
    }

    /// Ends when the page is closed or the student pressed Stop, but not before
    /// snflwr-api has the message.
    fn left(&self, mut on_its_way: watch::Receiver<bool>) -> impl Future<Output = ()> + use<> {
        let page = self.0.clone();
        async move {
            if let Some(page) = page {
                page.closed().await;
            }
            if on_its_way
                .wait_for(|handed_over| *handed_over)
                .await
                .is_err()
            {
                // It never got out. The other branch ends by itself and says why.
                std::future::pending::<()>().await;
            }
            tokio::time::sleep(ON_ITS_WAY).await;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_chat_is_busy_until_its_answer_is_there() {
        let busy = Busy::default();
        let claim = busy.claim("a");
        assert!(claim.is_some());
        assert!(busy.claim("a").is_none());
        assert!(busy.claim("b").is_some());
        drop(claim);
        assert!(busy.claim("a").is_some());
    }
}
