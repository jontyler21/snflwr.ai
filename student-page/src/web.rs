//! What the page asks this program for.

use std::sync::Arc;

use axum::body::Body;
use axum::extract::{DefaultBodyLimit, FromRequestParts, Path, Request, State};
use axum::http::header::{
    CACHE_CONTROL, CONTENT_SECURITY_POLICY, CONTENT_TYPE, COOKIE, HOST, HeaderName, ORIGIN,
    REFERRER_POLICY, SET_COOKIE, X_CONTENT_TYPE_OPTIONS,
};
use axum::http::request::Parts;
use axum::http::{HeaderMap, HeaderValue, Method, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use tokio::sync::Semaphore;
use tokio_stream::wrappers::ReceiverStream;
use tokio_util::task::TaskTracker;

use crate::answers::{Answers, Asked, NO_ANSWER};
use crate::assets;
use crate::attempts::Attempts;
use crate::config::Config;
use crate::passwords;
use crate::store::{Layout, SIGN_IN_LASTS, Store, StoreError, Student, sign_in_name};
use crate::tutor::{Tutor, Writer};

/// Far more than a student types. snflwr-api says when a message is too long for it.
const LARGEST_REQUEST: usize = 256 * 1024;
/// Checking a password takes 19 MB of memory and a processor for a moment.
pub const PASSWORDS_AT_ONCE: usize = 4;
const LONGEST_PASSWORD: usize = 200;

/// Only this program's own files run, and nothing connects anywhere else.
const ONLY_OURS: &str = "default-src 'none'; script-src 'self'; style-src 'self'; \
    img-src 'self'; font-src 'self'; connect-src 'self'; form-action 'none'; \
    base-uri 'none'; frame-ancestors 'none'";

struct App {
    store: Store,
    tutor: Tutor,
    answers: Answers,
    attempts: Attempts,
    passwords: Semaphore,
    secure_cookies: bool,
}

type Shared = State<Arc<App>>;

pub fn app(config: &Config, store: Store, turns: TaskTracker) -> Result<Router, reqwest::Error> {
    let tutor = Tutor::new(&config.api_url, &config.api_key)?;
    let app = Arc::new(App {
        answers: Answers::new(store.clone(), tutor.clone(), turns),
        store,
        tutor,
        attempts: Attempts::default(),
        passwords: Semaphore::new(PASSWORDS_AT_ONCE),
        secure_cookies: config.secure_cookies,
    });
    let student_only = Router::new()
        .route("/me", get(me))
        .route("/sign-in", post(sign_in))
        .route("/sign-out", post(sign_out))
        .route("/chats", get(chats))
        .route("/chats/{id}", get(chat))
        .route("/messages", post(message))
        .route("/settings", post(settings))
        .layer(middleware::map_response(never_kept))
        .layer(middleware::from_fn(only_from_our_page));
    Ok(Router::new()
        .route("/", get(assets::page))
        .route("/page/{file}", get(assets::file))
        .route("/health", get(health))
        .nest("/student", student_only)
        .layer(DefaultBodyLimit::max(LARGEST_REQUEST))
        .layer(middleware::map_response(protected))
        .with_state(app))
}

// -- what holds for every answer ------------------------------------------------------

async fn protected(mut response: Response) -> Response {
    let headers = response.headers_mut();
    for (name, value) in [
        (CONTENT_SECURITY_POLICY, ONLY_OURS),
        (X_CONTENT_TYPE_OPTIONS, "nosniff"),
        (REFERRER_POLICY, "no-referrer"),
        (
            HeaderName::from_static("cross-origin-opener-policy"),
            "same-origin",
        ),
        (
            HeaderName::from_static("cross-origin-resource-policy"),
            "same-origin",
        ),
        (
            HeaderName::from_static("permissions-policy"),
            "camera=(), geolocation=(), microphone=()",
        ),
    ] {
        headers.insert(name, HeaderValue::from_static(value));
    }
    response
}

async fn never_kept(mut response: Response) -> Response {
    response
        .headers_mut()
        .insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}

/// Another website can't write in a student's name.
async fn only_from_our_page(request: Request, next: Next) -> Response {
    if request.method() == Method::GET || is_from_our_page(request.headers()) {
        next.run(request).await
    } else {
        StatusCode::FORBIDDEN.into_response()
    }
}

fn is_from_our_page(headers: &HeaderMap) -> bool {
    let text = |name: HeaderName| headers.get(name).and_then(|value| value.to_str().ok());
    match text(HeaderName::from_static("sec-fetch-site")) {
        Some(site) => site == "same-origin",
        // Browsers from before 2023 on an iPad don't send it.
        None => match (text(ORIGIN), text(HOST)) {
            (Some(origin), Some(host)) => origin
                .split_once("://")
                .is_some_and(|(_, from)| from == host),
            _ => false,
        },
    }
}

#[derive(Debug)]
enum Refused {
    SignInFirst,
    WrongPassword,
    TooManyTries,
    NoSuchChat,
    StillAnswering,
    NothingWritten,
    NotPossible,
    NoAnswer,
    Broken,
}

impl From<StoreError> for Refused {
    fn from(problem: StoreError) -> Self {
        tracing::error!("{problem}");
        Self::Broken
    }
}

#[derive(Serialize)]
struct Problem {
    /// Shown to the student.
    problem: &'static str,
}

impl IntoResponse for Refused {
    fn into_response(self) -> Response {
        let (status, problem) = match self {
            Self::SignInFirst => (StatusCode::UNAUTHORIZED, "Please sign in first."),
            Self::WrongPassword => (
                StatusCode::FORBIDDEN,
                "That name and password don't go together. Check both and try again, or ask \
                 the grown-up who gave them to you.",
            ),
            Self::TooManyTries => (
                StatusCode::TOO_MANY_REQUESTS,
                "That was a lot of tries. Wait three minutes and try again, or ask a \
                 grown-up for a new password.",
            ),
            Self::NoSuchChat => (StatusCode::NOT_FOUND, "This chat isn't here any more."),
            Self::StillAnswering => (
                StatusCode::CONFLICT,
                "I'm still answering your last message in this chat.",
            ),
            Self::NothingWritten => (StatusCode::BAD_REQUEST, "Write something first."),
            Self::NotPossible => (StatusCode::BAD_REQUEST, "That setting doesn't exist."),
            Self::NoAnswer | Self::Broken => (StatusCode::SERVICE_UNAVAILABLE, NO_ANSWER),
        };
        (status, Json(Problem { problem })).into_response()
    }
}

// -- signing in -----------------------------------------------------------------------

impl App {
    fn cookie_name(&self) -> &'static str {
        // Browsers take a name with this beginning only over HTTPS and from this host.
        if self.secure_cookies {
            "__Host-snflwr-student"
        } else {
            "snflwr-student"
        }
    }

    fn cookie(&self, token: &str, seconds: u64) -> String {
        format!(
            "{}={token}; Path=/; Max-Age={seconds}; HttpOnly; SameSite=Strict{}",
            self.cookie_name(),
            if self.secure_cookies { "; Secure" } else { "" }
        )
    }

    fn token(&self, headers: &HeaderMap) -> Option<String> {
        headers
            .get_all(COOKIE)
            .iter()
            .filter_map(|value| value.to_str().ok())
            .flat_map(|cookies| cookies.split(';'))
            .filter_map(|cookie| cookie.trim().split_once('='))
            .find(|(name, _)| *name == self.cookie_name())
            .map(|(_, token)| token.to_owned())
    }
}

/// The student who is signed in. A handler that takes this can't be used by anyone else.
struct SignedIn(Student);

impl FromRequestParts<Arc<App>> for SignedIn {
    type Rejection = Refused;

    async fn from_request_parts(parts: &mut Parts, app: &Arc<App>) -> Result<Self, Refused> {
        let token = app.token(&parts.headers).ok_or(Refused::SignInFirst)?;
        let student = app.store.signed_in(token).await?;
        student.map(Self).ok_or(Refused::SignInFirst)
    }
}

#[derive(Serialize)]
struct Me {
    name: String,
    layout: Layout,
}

impl From<Student> for Me {
    fn from(student: Student) -> Self {
        Self {
            name: student.name,
            layout: student.layout,
        }
    }
}

#[derive(Deserialize)]
struct SignInForm {
    name: String,
    password: String,
}

async fn sign_in(
    State(app): Shared,
    headers: HeaderMap,
    Json(form): Json<SignInForm>,
) -> Result<Response, Refused> {
    let name = sign_in_name(&form.name);
    if name.len() > LONGEST_PASSWORD || form.password.len() > LONGEST_PASSWORD {
        return Err(Refused::WrongPassword);
    }
    if !app.attempts.allow(&name) {
        return Err(Refused::TooManyTries);
    }
    let (student, hash) = app.store.student_named(name.clone()).await?.unzip();
    let turn = app.passwords.acquire().await.map_err(|_| Refused::Broken)?;
    let typed = form.password;
    let right = tokio::task::spawn_blocking(move || passwords::is_right(&typed, hash.as_deref()))
        .await
        .map_err(|_| Refused::Broken)?;
    drop(turn);
    let student = student.filter(|_| right).ok_or(Refused::WrongPassword)?;
    app.attempts.forget(&name);
    // Whoever was signed in on this device before is signed out.
    if let Some(before) = app.token(&headers) {
        app.store.sign_out(before).await?;
    }
    let token = app.store.sign_in(student.id.clone()).await?;
    let cookie = app.cookie(&token, SIGN_IN_LASTS.as_secs());
    Ok(([(SET_COOKIE, cookie)], Json(Me::from(student))).into_response())
}

async fn sign_out(State(app): Shared, headers: HeaderMap) -> Result<Response, Refused> {
    if let Some(token) = app.token(&headers) {
        app.store.sign_out(token).await?;
    }
    Ok(([(SET_COOKIE, app.cookie("", 0))], StatusCode::NO_CONTENT).into_response())
}

async fn me(SignedIn(student): SignedIn) -> Json<Me> {
    Json(student.into())
}

// -- chats ----------------------------------------------------------------------------

async fn chats(State(app): Shared, SignedIn(student): SignedIn) -> Result<Response, Refused> {
    Ok(Json(app.store.chats(student.id).await?).into_response())
}

async fn chat(
    State(app): Shared,
    SignedIn(student): SignedIn,
    Path(id): Path<String>,
) -> Result<Response, Refused> {
    match app.store.messages(student.id, id).await? {
        Some(messages) => Ok(Json(messages).into_response()),
        None => Err(Refused::NoSuchChat),
    }
}

#[derive(Deserialize)]
struct NewMessage {
    chat: Option<String>,
    text: String,
}

async fn message(
    State(app): Shared,
    SignedIn(student): SignedIn,
    Json(new): Json<NewMessage>,
) -> Result<Response, Refused> {
    let text = new.text.trim();
    if text.is_empty() {
        return Err(Refused::NothingWritten);
    }
    match app.answers.ask(student, new.chat, text.to_owned()).await? {
        Asked::Answering(lines) => Ok((
            [(CONTENT_TYPE, "application/x-ndjson")],
            Body::from_stream(ReceiverStream::new(lines).map(Ok::<_, std::convert::Infallible>)),
        )
            .into_response()),
        Asked::NoSuchChat => Err(Refused::NoSuchChat),
        Asked::StillAnswering => Err(Refused::StillAnswering),
    }
}

/// What a student may set for themselves. snflwr-api keeps these settings and allows
/// nothing looser than the parent's or the school's (core/student_settings.py).
#[derive(Deserialize)]
#[serde(tag = "set", rename_all = "lowercase", deny_unknown_fields)]
enum Setting {
    Show,
    Limit { minutes: Option<u16> },
    Breaks { minutes: Option<u16> },
    Memory { on: bool },
    Fresh,
}

impl Setting {
    /// The words that snflwr-api takes for a command. They can't hold anything that a
    /// student typed, because snflwr-api answers a command without checking it for harm.
    fn in_words(&self) -> Option<String> {
        let minutes = |what: &str, minutes: Option<u16>| match minutes {
            Some(minutes @ 1..=1439) => Some(format!("my {what} {minutes}")),
            Some(_) => None,
            None => Some(format!("my {what} off")),
        };
        match self {
            Self::Show => Some("my settings".into()),
            Self::Limit { minutes: chosen } => minutes("limit", *chosen),
            Self::Breaks { minutes: chosen } => minutes("breaks", *chosen),
            Self::Memory { on: true } => Some("my memory on".into()),
            Self::Memory { on: false } => Some("my memory off".into()),
            Self::Fresh => Some("start fresh".into()),
        }
    }
}

#[derive(Serialize)]
struct Said {
    text: String,
}

async fn settings(
    State(app): Shared,
    SignedIn(student): SignedIn,
    Json(setting): Json<Setting>,
) -> Result<Json<Said>, Refused> {
    let words = setting.in_words().ok_or(Refused::NotPossible)?;
    let from = Writer {
        snflwr_user: &student.snflwr_user,
        chat_id: "settings",
    };
    match app.tutor.settings(from, &words).await {
        Ok(text) => Ok(Json(Said { text })),
        Err(problem) => {
            tracing::error!("a setting was not changed: {problem}");
            Err(Refused::NoAnswer)
        }
    }
}

async fn health(State(app): Shared) -> StatusCode {
    if app.store.is_working().await {
        StatusCode::OK
    } else {
        StatusCode::SERVICE_UNAVAILABLE
    }
}

#[cfg(test)]
mod tests;
