//! How often a password may be guessed: as often as before, 15 times in three minutes.

use std::collections::{HashMap, VecDeque};
use std::sync::{Mutex, PoisonError};
use std::time::{Duration, Instant};

const MOST: usize = 15;
const WITHIN: Duration = Duration::from_secs(180);
/// Above this many names, those that nobody tried lately are forgotten.
const TIDY_ABOVE: usize = 2_000;

#[derive(Default)]
pub struct Attempts(Mutex<HashMap<String, VecDeque<Instant>>>);

impl Attempts {
    /// Counts one more try for this name, and says whether it is allowed.
    pub fn allow(&self, name: &str) -> bool {
        self.allow_at(name, Instant::now())
    }

    /// A right password ends the counting.
    pub fn forget(&self, name: &str) {
        self.names().remove(name);
    }

    fn allow_at(&self, name: &str, now: Instant) -> bool {
        let mut names = self.names();
        let recent = |at: &Instant| now.saturating_duration_since(*at) < WITHIN;
        if names.len() > TIDY_ABOVE {
            names.retain(|_, tries| tries.back().is_some_and(recent));
        }
        let tries = names.entry(name.to_owned()).or_default();
        while tries.front().is_some_and(|at| !recent(at)) {
            tries.pop_front();
        }
        if tries.len() >= MOST {
            return false;
        }
        tries.push_back(now);
        true
    }

    fn names(&self) -> std::sync::MutexGuard<'_, HashMap<String, VecDeque<Instant>>> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn guessing_stops_after_15_tries_and_goes_on_later() {
        let attempts = Attempts::default();
        let start = Instant::now();
        for _ in 0..MOST {
            assert!(attempts.allow_at("maya", start));
        }
        assert!(!attempts.allow_at("maya", start + WITHIN / 2));
        assert!(attempts.allow_at("leo", start));
        assert!(attempts.allow_at("maya", start + WITHIN));
    }

    #[test]
    fn a_right_password_ends_the_counting() {
        let attempts = Attempts::default();
        for _ in 0..MOST {
            assert!(attempts.allow("maya"));
        }
        attempts.forget("maya");
        assert!(attempts.allow("maya"));
    }
}
