//! Settings, all from the environment, as for the rest of snflwr.ai.

use std::env;
use std::net::SocketAddr;
use std::path::PathBuf;

use thiserror::Error;

#[derive(Debug, Error)]
pub enum ConfigError {
    #[error("{0} is not set")]
    Missing(&'static str),
    #[error("{name} is not valid: {why}")]
    Invalid { name: &'static str, why: String },
}

pub struct Config {
    pub listen: SocketAddr,
    /// Where snflwr-api is, without a slash at the end.
    pub api_url: String,
    /// The same INTERNAL_API_KEY as snflwr-api has.
    pub api_key: String,
    /// False only where students open the page over plain HTTP on this computer.
    pub secure_cookies: bool,
}

impl Config {
    pub fn from_environment() -> Result<Self, ConfigError> {
        let listen = optional("STUDENT_PAGE_LISTEN").unwrap_or_else(|| "127.0.0.1:3100".into());
        Ok(Self {
            listen: listen.parse().map_err(|_| ConfigError::Invalid {
                name: "STUDENT_PAGE_LISTEN",
                why: "write an address and a port, such as 127.0.0.1:3100".into(),
            })?,
            api_url: optional("SNFLWR_API_URL")
                .unwrap_or_else(|| "http://127.0.0.1:39150".into())
                .trim_end_matches('/')
                .to_owned(),
            api_key: required("INTERNAL_API_KEY")?,
            secure_cookies: optional("STUDENT_PAGE_PLAIN_HTTP").as_deref() != Some("true"),
        })
    }
}

pub fn data_file() -> Result<PathBuf, ConfigError> {
    Ok(PathBuf::from(required("STUDENT_PAGE_DATA")?).join("student-page.db"))
}

/// The key that seals the chats: 32 bytes as 64 hexadecimal digits (`openssl rand -hex 32`).
pub fn key() -> Result<[u8; 32], ConfigError> {
    const NAME: &str = "STUDENT_PAGE_KEY";
    parse_key(&required(NAME)?).ok_or_else(|| ConfigError::Invalid {
        name: NAME,
        why: "it has to be 64 hexadecimal digits, as `openssl rand -hex 32` makes them".into(),
    })
}

fn parse_key(text: &str) -> Option<[u8; 32]> {
    if text.len() != 64 || !text.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let mut key = [0_u8; 32];
    for (at, byte) in key.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&text[2 * at..2 * at + 2], 16).ok()?;
    }
    Some(key)
}

fn optional(name: &'static str) -> Option<String> {
    env::var(name).ok().filter(|value| !value.trim().is_empty())
}

fn required(name: &'static str) -> Result<String, ConfigError> {
    optional(name).ok_or(ConfigError::Missing(name))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_key_is_64_hexadecimal_digits() {
        let key = parse_key(&"0f".repeat(32)).expect("a valid key");
        assert_eq!(key, [15; 32]);
        for wrong in [
            "",
            "0f",
            &"0g".repeat(32),
            &"é".repeat(32),
            &"0f".repeat(33),
        ] {
            assert!(parse_key(wrong).is_none(), "{wrong}");
        }
    }
}
