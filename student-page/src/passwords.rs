//! Passwords, kept as Argon2id hashes only.

use argon2::Argon2;
use argon2::password_hash::phc::PasswordHash;
use argon2::password_hash::{PasswordHasher, PasswordVerifier};
use thiserror::Error;

pub const SHORTEST: usize = 8;

/// The hash of a password that nobody has. It makes a name that doesn't exist take as
/// long as one that does, so the time doesn't tell which names there are.
const NOBODYS: &str = "$argon2id$v=19$m=19456,t=2,p=1$c25mbHdyLm5vYm9keQ$\
                       MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY";

#[derive(Debug, Error)]
#[error("the password could not be protected: {0}")]
pub struct HashError(String);

pub fn hash(password: &str) -> Result<String, HashError> {
    Argon2::default()
        .hash_password(password.as_bytes())
        .map(|hash| hash.to_string())
        .map_err(|problem| HashError(problem.to_string()))
}

/// Whether `typed` is the password. `hash` is None when nobody has the name.
///
/// A tablet likes to begin a word with a capital and to put a space after it. The
/// passwords that snflwr.ai hands out are small letters without spaces, so that spelling
/// is tried too.
pub fn is_right(typed: &str, hash: Option<&str>) -> bool {
    let Ok(parsed) = PasswordHash::new(hash.unwrap_or(NOBODYS)) else {
        tracing::error!("a stored password hash is damaged");
        return false;
    };
    let fits = |password: &str| {
        Argon2::default()
            .verify_password(password.as_bytes(), &parsed)
            .is_ok()
    };
    let plain: String = typed
        .chars()
        .filter(|letter| !letter.is_whitespace())
        .flat_map(char::to_lowercase)
        .collect();
    let right = fits(typed) || (plain != typed && fits(&plain));
    right && hash.is_some()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_child_may_type_the_three_words_as_a_tablet_writes_them() {
        let stored = hash("tigercloudpiano").expect("a hash");
        for typed in ["tigercloudpiano", "Tiger cloud piano ", "TIGER CLOUD PIANO"] {
            assert!(is_right(typed, Some(&stored)), "{typed}");
        }
        for typed in ["", "tigercloud", "tiger-cloud-piano"] {
            assert!(!is_right(typed, Some(&stored)), "{typed}");
        }
    }

    #[test]
    fn a_password_with_capitals_has_to_be_typed_with_them() {
        let stored = hash("Blue Whale 7").expect("a hash");
        assert!(is_right("Blue Whale 7", Some(&stored)));
        assert!(!is_right("blue whale 7", Some(&stored)));
    }

    #[test]
    fn nobody_signs_in_without_an_account() {
        assert!(PasswordHash::new(NOBODYS).is_ok());
        assert!(!is_right("anything", None));
    }
}
