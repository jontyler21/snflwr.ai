# The student page

A page of our own on which a student talks to the tutor. It is made around a child who is
learning: a start page for a young child and one for a teenager, help from a person on every
screen, the student's own time limit and breaks, larger text and reading aloud. There is no
choice of models and there are no technical settings.

**No install uses it yet.** The chat page of every install is still Open WebUI. "What is
missing" below says what has to come first.

## How it fits together

```
browser  ──►  student page (this program)  ──►  snflwr-api  ──►  tutor
              sign-in, saved chats               every safety check, limits, parents, reports
```

- The program is a small Python server. It uses only libraries that `requirements.txt` has
  already: Starlette, uvicorn, httpx, argon2-cffi and sqlcipher3.
- It runs **beside** snflwr-api, not inside it, and saves the chats in an encrypted file of its
  own with a key of its own. So what a child wrote stays apart from what the dashboards for
  adults can open.
- The page (`page/`) is plain HTML, CSS and JavaScript modules without a build step. It loads
  nothing from anywhere else.
- **It has no safety check of its own and must never get one.** It sends each message to
  `POST /api/chat` of snflwr-api, in the same form as the chat page does today. So the checks,
  the help replies, the daily limit, breaks and what a parent can see are the same.
- A message that was sent is checked even if the student closes the page or presses Stop.

| File | What it does |
|------|--------------|
| `web.py`, `incoming.py` | the addresses of the page, who may use them, security headers |
| `answers.py` | one message from start to end |
| `tutor.py` | talks to snflwr-api |
| `store.py` | students, sign-ins and saved chats in one SQLCipher file (AES-256) |
| `accounts.py` | lets snflwr-api make, change, close and delete accounts, and see no chat |
| `open_webui.py` | asks Open WebUI once for the password of a child who comes from there |
| `passwords.py`, `attempts.py` | Argon2id, 15 tries in 3 minutes |
| `__main__.py` | starts the program, and adds and removes students |
| `page/chat.js` | start page and chat |
| `page/dialogs.js` | "Get help" and "My settings" |
| `old_chats.py` | deletes chats that nobody has used for 180 days, like snflwr-api its copy |
| `page/words.js` | turns the tutor's text into parts of the page, without HTML from it |
| `page/math.js` | draws the formulas in it as MathML, and says them in words for reading aloud |

`page/noto-sans-math.woff2` is the font of the formulas: Noto Sans Math by Google, under the
SIL Open Font License 1.1 (`page/noto-sans-math-OFL.txt`). A browser loads it only when there
is a formula.

A formula that `math.js` doesn't know in full is shown as the tutor wrote it, never half right.

## Trying it

It needs a running snflwr-api with a child's profile. `--snflwr-user` is the `owui_user_id` of
that profile. Run it from the top folder of the repository.

```sh
export STUDENT_PAGE_DATA=/some/folder STUDENT_PAGE_KEY=$(openssl rand -hex 32)
export INTERNAL_API_KEY=... SNFLWR_API_URL=http://127.0.0.1:39150
export STUDENT_PAGE_PLAIN_HTTP=true   # only without HTTPS, on your own computer
echo tigercloudpiano | python -m student_page add-student \
    --name maya --snflwr-user THE-ID --layout young
python -m student_page serve
```

Then open <http://127.0.0.1:3100>. Keep the key: without it the saved chats can't be read.

| Setting | Meaning |
|---------|---------|
| `STUDENT_PAGE_DATA` | folder for `student-page.db` |
| `STUDENT_PAGE_KEY` | 64 hexadecimal digits, the key of the saved chats |
| `INTERNAL_API_KEY` | the same as in snflwr-api |
| `SNFLWR_API_URL` | where snflwr-api is, `http://127.0.0.1:39150` if not set |
| `STUDENT_PAGE_LISTEN` | where the page listens, `127.0.0.1:3100` if not set |
| `STUDENT_PAGE_OPEN_WEBUI_URL` | where Open WebUI is, while children come over from it |
| `STUDENT_PAGE_PLAIN_HTTP` | `true` allows sign-in without HTTPS |

Run one process of it for each file: a process knows by itself in which chats the tutor is
writing.

## Bringing logins and chats from Open WebUI

`scripts/chats_to_student_page.py` gives each child an account here with the same sign-in
name, and copies the chats of the last 180 days. It runs where snflwr-api runs, while both
pages run. Open WebUI keeps what it has. The program never says anything about chats.

Children keep their passwords. Open WebUI gives nobody the hash of one, so the first time
that a child signs in here, the page asks Open WebUI (`open_webui.py`), and from then on it
knows the password itself. For that it needs `STUDENT_PAGE_OPEN_WEBUI_URL`. A child who
hasn't signed in before Open WebUI is removed needs a new password.

## Tests

```sh
pytest tests/test_student_page.py --no-cov                         # with a stand-in for snflwr-api
pytest tests/test_chats_to_student_page.py --no-cov                # with a stand-in for Open WebUI
pytest tests/test_student_page_e2e.py --override-ini="addopts="    # in a real browser
```

Two tests compare the help lines, the first questions and how long chats are kept with
snflwr-api, so that they can't drift apart.

## What is missing

- Speaking to the tutor.
- The dashboards. This program can make, close and delete accounts for them
  (`accounts.py`), but nothing in snflwr-api asks it to yet.
- Sign-in for the owner of an install, which Open WebUI does today.
- Telling the owner when something goes wrong. It is only in the log of the program.
- Backups on a schedule. The functions that save the chat page's file today
  (`storage/app_data_backup.py`) also save and restore this one, which a test tries.
- More than one server for a school, which needs PostgreSQL in place of the file.
- The time that is left today: snflwr-api only says it in its replies.
