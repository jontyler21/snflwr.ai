# The student page (prototype)

A page of our own on which a student talks to the tutor. It is made around a child who is
learning: a start page for a young child and one for a teenager, help from a person on every
screen, the student's own time limit and breaks, larger text and reading aloud. There is no
choice of models and there are no technical settings.

**This is a prototype for a decision. No install uses it.** The chat page of every install is
still Open WebUI.

## How it fits together

```
browser  ──►  student page (this program)  ──►  snflwr-api  ──►  tutor
              sign-in, saved chats               every safety check, limits, parents, reports
```

- The program is written in Rust (`src/`). It serves the page, signs students in and keeps
  their chats, encrypted, in one SQLite file.
- The page (`page/`) is plain HTML, CSS and JavaScript modules without a build step. It is part
  of the program file and loads nothing from anywhere else.
- **It has no safety check of its own and must never get one.** It sends each message to
  `POST /api/chat` of snflwr-api, in the same form as the chat page does today. So the checks,
  the help replies, the daily limit, breaks and what a parent can see are the same.
- A message that was sent is checked even if the student closes the page or presses Stop.
- It keeps the chats in a file of its own, apart from what parents can open.

| File | What it does |
|------|--------------|
| `src/web.rs` | the addresses of the page, who may use them, security headers |
| `src/answers.rs` | one message from start to end |
| `src/tutor.rs` | talks to snflwr-api |
| `src/store.rs`, `src/sealed.rs` | saved chats and their encryption (XChaCha20-Poly1305) |
| `src/passwords.rs`, `src/attempts.rs` | Argon2id, 15 tries in 3 minutes |
| `page/chat.js` | start page and chat |
| `page/dialogs.js` | "Get help" and "My settings" |
| `page/words.js` | turns the tutor's text into parts of the page, without HTML from it |

## Trying it

It needs Rust 1.100 or newer and a running snflwr-api with a child's profile. `--snflwr-user` is
the `owui_user_id` of that profile.

```sh
cd student-page
export STUDENT_PAGE_DATA=/some/folder STUDENT_PAGE_KEY=$(openssl rand -hex 32)
export INTERNAL_API_KEY=... SNFLWR_API_URL=http://127.0.0.1:39150
export STUDENT_PAGE_PLAIN_HTTP=true   # only without HTTPS, on your own computer
cargo build --release
echo tigercloudpiano | target/release/snflwr-student-page add-student \
    --name maya --snflwr-user THE-ID --layout young
target/release/snflwr-student-page serve
```

Then open <http://127.0.0.1:3100>. Keep the key: without it the saved chats can't be read.

| Setting | Meaning |
|---------|---------|
| `STUDENT_PAGE_DATA` | folder for `student-page.db` |
| `STUDENT_PAGE_KEY` | 64 hexadecimal digits, the key of the saved chats |
| `INTERNAL_API_KEY` | the same as in snflwr-api |
| `SNFLWR_API_URL` | where snflwr-api is, `http://127.0.0.1:39150` if not set |
| `STUDENT_PAGE_LISTEN` | where the page listens, `127.0.0.1:3100` if not set |
| `STUDENT_PAGE_PLAIN_HTTP` | `true` allows sign-in without HTTPS |

## Tests

```sh
cargo test                       # the whole program with a stand-in for snflwr-api
cargo clippy --all-targets
node --test 'tests/*.mjs'        # answers in a real browser; needs Playwright's Chromium
```

One test compares the help lines and first questions with those in snflwr-api, so that they
can't drift apart.

## What it can't do yet

- Show formulas. An answer with LaTeX is shown as it was written.
- Speaking to the tutor.
- Accounts made in the dashboard: students are added on the command line.
- Sign-in for the owner of an install, which Open WebUI does today.
- Delete chats after the time that an install has set, or when a parent asks for it.
- More than one server for a school, which needs PostgreSQL in place of the SQLite file.
- Show the time that is left today: snflwr-api only says it in its replies.
