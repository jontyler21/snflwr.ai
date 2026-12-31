//! Encrypts what a student and the tutor wrote, before it reaches the database.
//!
//! It works the same with every database, so a school's chats are sealed like a family's.
//! What a sealed text belongs to is sealed with it: a text that somebody moves to another
//! chat in the database can't be opened there.

use chacha20poly1305::aead::{Aead, Generate, KeyInit, Payload};
use chacha20poly1305::{Key, XChaCha20Poly1305, XNonce};
use thiserror::Error;

const NONCE: usize = 24;

#[derive(Debug, Error)]
#[error("a saved text could not be opened with this key")]
pub struct Unreadable;

pub struct Sealer(XChaCha20Poly1305);

impl Sealer {
    pub fn new(key: &[u8; 32]) -> Self {
        Self(XChaCha20Poly1305::new(&Key::from(*key)))
    }

    /// `place` names the row that the text is written to.
    pub fn seal(&self, place: &str, text: &str) -> Result<Vec<u8>, Unreadable> {
        let nonce = XNonce::try_generate().map_err(|_| Unreadable)?;
        let payload = Payload {
            msg: text.as_bytes(),
            aad: place.as_bytes(),
        };
        let mut sealed = nonce.to_vec();
        sealed.extend(self.0.encrypt(&nonce, payload).map_err(|_| Unreadable)?);
        Ok(sealed)
    }

    pub fn open(&self, place: &str, sealed: &[u8]) -> Result<String, Unreadable> {
        let (nonce, msg) = sealed.split_at_checked(NONCE).ok_or(Unreadable)?;
        let nonce = XNonce::try_from(nonce).map_err(|_| Unreadable)?;
        let payload = Payload {
            msg,
            aad: place.as_bytes(),
        };
        let text = self.0.decrypt(&nonce, payload).map_err(|_| Unreadable)?;
        String::from_utf8(text).map_err(|_| Unreadable)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_text_opens_only_with_its_key_and_in_its_place() {
        let sealer = Sealer::new(&[7; 32]);
        let sealed = sealer
            .seal("message:a", "Why is the sky blue?")
            .expect("sealed");
        assert_eq!(
            sealer.open("message:a", &sealed).expect("opened"),
            "Why is the sky blue?"
        );
        assert!(sealer.open("message:b", &sealed).is_err());
        assert!(Sealer::new(&[8; 32]).open("message:a", &sealed).is_err());
        assert!(sealer.open("message:a", &sealed[..10]).is_err());
        let mut changed = sealed.clone();
        changed[NONCE] ^= 1;
        assert!(sealer.open("message:a", &changed).is_err());
    }

    #[test]
    fn the_same_text_is_never_sealed_the_same_way() {
        let sealer = Sealer::new(&[7; 32]);
        let seal = || sealer.seal("message:a", "hi").expect("sealed");
        assert_ne!(seal(), seal());
    }
}
