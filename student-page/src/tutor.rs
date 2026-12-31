//! Asks snflwr-api, the only place that this program gets answers from.
//!
//! It uses the interface that snflwr-api offers its chat page already: `/api/chat` in
//! Ollama's form, with headers that say which student writes and in which chat. The checks
//! for harm, the consent, the limits, the reports and the parent's copy all happen there.

use std::convert::Infallible;
use std::time::Duration;

use bytes::{Buf, Bytes, BytesMut};
use futures_util::stream;
use reqwest::header::{AUTHORIZATION, CONTENT_LENGTH, CONTENT_TYPE};
use serde::{Deserialize, Serialize};
use thiserror::Error;
use tokio::sync::watch;

use crate::store::{Message, Role};

/// snflwr-api replaces this name by the tutor of the installation (it lets a student use
/// no other model).
const MODEL: &str = "snflwr.ai";
/// How snflwr-api recognizes that a chat needs a name (api/routes/ollama_proxy/chat_title.py).
const NAME_THIS_CHAT: &str = "[snflwr.ai] Name this chat:";
const LETTERS_FOR_A_NAME: usize = 300;
/// snflwr-api gives up on its models before this.
const LONGEST_SILENCE: Duration = Duration::from_secs(360);
const LONGEST_LINE: usize = 1024 * 1024;

#[derive(Debug, Error)]
pub enum TutorError {
    #[error("snflwr-api was not reached or broke off: {0}")]
    Connection(#[from] reqwest::Error),
    #[error("snflwr-api answered with status {0}")]
    Status(u16),
    #[error("snflwr-api answered in an unknown form")]
    Form,
}

/// Who writes, and where.
#[derive(Clone, Copy)]
pub struct Writer<'a> {
    pub snflwr_user: &'a str,
    pub chat_id: &'a str,
}

#[derive(Clone)]
pub struct Tutor {
    http: reqwest::Client,
    url: String,
    key: String,
}

#[derive(Serialize)]
struct Request<'a> {
    model: &'static str,
    stream: bool,
    messages: Vec<Said<'a>>,
}

#[derive(Serialize)]
struct Said<'a> {
    role: Role,
    content: &'a str,
}

#[derive(Deserialize)]
struct Line {
    message: Option<Content>,
    error: Option<serde_json::Value>,
}

#[derive(Deserialize)]
struct Content {
    #[serde(default)]
    content: String,
}

#[derive(Deserialize)]
struct Title {
    title: String,
}

impl Tutor {
    pub fn new(api_url: &str, api_key: &str) -> Result<Self, reqwest::Error> {
        Ok(Self {
            http: reqwest::Client::builder()
                .connect_timeout(Duration::from_secs(5))
                .read_timeout(LONGEST_SILENCE)
                // The key goes to snflwr-api and nowhere else.
                .redirect(reqwest::redirect::Policy::none())
                .no_proxy()
                .build()?,
            url: format!("{api_url}/api/chat"),
            key: format!("Bearer {api_key}"),
        })
    }

    /// Sends the chat, whose last message is new. `handed_over` turns true when the whole
    /// message was given to the connection. From then on snflwr-api checks it, also when
    /// the student leaves.
    pub async fn ask(
        &self,
        from: Writer<'_>,
        messages: &[Message],
        handed_over: watch::Sender<bool>,
    ) -> Result<Answer, TutorError> {
        let said = messages
            .iter()
            .filter(|message| !message.text.is_empty())
            .map(|message| Said {
                role: message.role,
                content: &message.text,
            })
            .collect();
        let response = self.send(from, true, said, Some(handed_over)).await?;
        Ok(Answer {
            response,
            unread: BytesMut::new(),
            ended: false,
        })
    }

    /// One of the student's own settings, in the words that snflwr-api knows for it.
    pub async fn settings(&self, from: Writer<'_>, words: &str) -> Result<String, TutorError> {
        self.whole_answer(from, words).await
    }

    /// A name for a chat that begins with this message. It never shows anything personal.
    pub async fn name_for(&self, from: Writer<'_>, message: &str) -> Result<String, TutorError> {
        let start: String = message.chars().take(LETTERS_FOR_A_NAME).collect();
        let answer = self
            .whole_answer(from, &format!("{NAME_THIS_CHAT}{start}"))
            .await?;
        let named: Title = serde_json::from_str(&answer).map_err(|_| TutorError::Form)?;
        Ok(named.title)
    }

    async fn whole_answer(&self, from: Writer<'_>, words: &str) -> Result<String, TutorError> {
        let said = vec![Said {
            role: Role::User,
            content: words,
        }];
        let response = self.send(from, false, said, None).await?;
        read_line(&response.bytes().await?)
    }

    async fn send(
        &self,
        from: Writer<'_>,
        stream: bool,
        messages: Vec<Said<'_>>,
        handed_over: Option<watch::Sender<bool>>,
    ) -> Result<reqwest::Response, TutorError> {
        let body = serde_json::to_vec(&Request {
            model: MODEL,
            stream,
            messages,
        })
        .map_err(|_| TutorError::Form)?;
        let length = body.len();
        let once = stream::once(async move {
            if let Some(handed_over) = handed_over {
                handed_over.send_replace(true);
            }
            Ok::<_, Infallible>(Bytes::from(body))
        });
        let response = self
            .http
            .post(&self.url)
            .header(AUTHORIZATION, &self.key)
            .header(CONTENT_TYPE, "application/json")
            .header(CONTENT_LENGTH, length)
            // The names that snflwr-api reads, whichever chat page asks.
            .header("X-OpenWebUI-User-Id", from.snflwr_user)
            .header("X-OpenWebUI-User-Role", "user")
            .header("X-OpenWebUI-Chat-Id", from.chat_id)
            .body(reqwest::Body::wrap_stream(once))
            .send()
            .await?;
        if response.status().is_success() {
            Ok(response)
        } else {
            Err(TutorError::Status(response.status().as_u16()))
        }
    }
}

/// An answer while it arrives.
pub struct Answer {
    response: reqwest::Response,
    unread: BytesMut,
    ended: bool,
}

impl Answer {
    /// The next words, or None at the end.
    pub async fn next(&mut self) -> Result<Option<String>, TutorError> {
        loop {
            if let Some(end) = self.unread.iter().position(|byte| *byte == b'\n') {
                let line = self.unread.split_to(end);
                self.unread.advance(1);
                if let Some(words) = words_in(&line)? {
                    return Ok(Some(words));
                }
            } else if self.ended {
                let line = self.unread.split();
                return words_in(&line);
            } else if self.unread.len() > LONGEST_LINE {
                return Err(TutorError::Form);
            } else {
                match self.response.chunk().await? {
                    Some(bytes) => self.unread.extend_from_slice(&bytes),
                    None => self.ended = true,
                }
            }
        }
    }
}

fn words_in(line: &[u8]) -> Result<Option<String>, TutorError> {
    if line.iter().all(u8::is_ascii_whitespace) {
        return Ok(None);
    }
    read_line(line).map(|words| (!words.is_empty()).then_some(words))
}

fn read_line(line: &[u8]) -> Result<String, TutorError> {
    let line: Line = serde_json::from_slice(line).map_err(|_| TutorError::Form)?;
    match (line.error, line.message) {
        (None, Some(message)) => Ok(message.content),
        _ => Err(TutorError::Form),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words_are_read_and_nothing_else_is() {
        let line = br#"{"model":"x","message":{"role":"assistant","content":"Hi"},"done":false}"#;
        assert_eq!(words_in(line).expect("read").as_deref(), Some("Hi"));
        let last = br#"{"message":{"role":"assistant","content":""},"done":true}"#;
        assert_eq!(words_in(last).expect("read"), None);
        assert_eq!(words_in(b" \r").expect("read"), None);
        for wrong in [&br#"{"error":"out of memory"}"#[..], b"<html>", b"{}"] {
            assert!(words_in(wrong).is_err());
        }
    }
}
