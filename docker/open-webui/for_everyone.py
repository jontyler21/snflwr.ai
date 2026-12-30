"""Lets a child who can't see the screen, or can't use a mouse, use the chat page too.

Open WebUI does much of this by itself. Its own "Accessibility Mode", with darker grays,
a visible focus and zoom on phones, is switched on by scripts/owui_connect.py. This changes
what is left:

* AN ANSWER IS ANNOUNCED ONCE, WHOLE AND IN ORDER. Open WebUI marks the newest message as
  live and then draws it twice, in pieces. A screen reader said the pieces in any order:
  Orca began the answer to "my dad hits me" in the middle. We take the mark away, wait
  until the answer stands still and hand it over as one text. An answer with help lines
  goes ahead of anything else that waits to be said.
* A formula is a formula. Open WebUI makes it a button without a name, which hides it. The
  button copied it, as the button "Copy" below the answer does.
* A button that has the focus can be seen, and a child's own message begins with "You:"
  for a screen reader, because only its place on the page says whose it is.
* An answer is shown in its chat only, not a second time in a box over whatever is open.

If a new version of Open WebUI is built differently, this stops the chat page rather than
let answers go unheard, like the scripts beside it.

Run before Open WebUI starts, in every kind of install, like adults_add_files.py:
docker/open-webui/Dockerfile, docker/compose/docker-compose.yml,
frontend/open-webui/docker-compose.yaml and enterprise/k8s/open-webui-deployment.yaml,
which holds a copy. Running it again changes nothing.
"""

import re
import sys
from pathlib import Path

BACKEND = Path("/app/backend/open_webui")
BUILD = Path("/app/build")

# What our lines look for in Open WebUI's page. ("chat-assistant" is put together there. If
# only that name changes, answers keep Open WebUI's own mark and are heard as before.)
_IN_THE_PROGRAM = (
    "message-listitem",
    "response-content-container",
    "chat-user",
    "katex-html",
)

_PAGE_LINES = r"""<!-- snflwr.ai: for everyone -->
		<style>
			/* snflwr.ai: what the keyboard is on can be seen. */
			:is(a, button, [role='button'], [tabindex]):focus-visible,
			.hover-reveal:focus-within {
				opacity: 1 !important;
			}
			/* An error message is grey on grey: 2.6 to 1. */
			html:not(.dark) .chat-assistant .text-base-500\! > * {
				color: #595959;
			}
			.chat-user::before {
				content: 'You: ';
			}
			.chat-user::before,
			.snflwr-said {
				position: absolute;
				width: 1px;
				height: 1px;
				overflow: hidden;
				clip-path: inset(50%);
				white-space: nowrap;
			}
		</style>
		<script>
			// snflwr.ai: a screen reader gets an answer once, whole and in order (for_everyone.py).
			(() => {
				const LOOK_AGAIN_MS = 400;
				const KEEP_MS = 5000;
				const HELP_LINES = /\b(988|911|800-422-4453)\b/;
				const BLOCKS = 'p, li, h1, h2, h3, h4, h5, h6, th, td, pre, blockquote, div';
				const NOT_SAID = 'button, svg, style, script, [hidden], [aria-hidden="true"]';
				const heard = new WeakMap();
				const regions = {};
				let next = 0;

				const region = (manners) => {
					if (!regions[manners]?.isConnected) {
						const place = document.createElement('div');
						place.className = 'snflwr-said';
						place.setAttribute('aria-live', manners);
						place.setAttribute('aria-atomic', 'true');
						document.body.append(place);
						regions[manners] = place;
					}
					return regions[manners];
				};

				const inWords = (formula) =>
					` ${formula} `
						.replace(/\\(?:left|right|displaystyle|text|mathrm)(?![a-z])|\\[,;:! ]/g, ' ')
						.replace(/\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, ' $1 over $2 ')
						.replace(/\\sqrt(?![a-z])/g, ' square root of ')
						.replace(/\\(?:times|cdot)(?![a-z])/g, ' times ')
						.replace(/\\div(?![a-z])/g, ' divided by ')
						.replace(/\\leq?(?![a-z])/g, ' is at most ')
						.replace(/\\geq?(?![a-z])/g, ' is at least ')
						.replace(/\\neq?(?![a-z])/g, ' is not equal to ')
						.replace(/\^\s*(?:\{\s*2\s*\}|2)/g, ' squared ')
						.replace(/\^\s*(?:\{\s*3\s*\}|3)/g, ' cubed ')
						.replace(/\^\s*(?:\\circ|\{\s*\\circ\s*\})/g, ' degrees ')
						.replace(/\^/g, ' to the power of ')
						.replace(/-/g, ' minus ')
						.replace(/[\\{}]/g, ' ');

				const wordsOf = (message) => {
					const answer = message.querySelector('.chat-assistant').cloneNode(true);
					for (const formula of answer.querySelectorAll('.katex')) {
						const source = formula.querySelector('annotation');
						if (source) formula.replaceWith(inWords(source.textContent));
					}
					answer.querySelectorAll(NOT_SAID).forEach((part) => part.remove());
					answer.querySelectorAll(BLOCKS).forEach((block) => block.append('\n'));
					return answer.textContent
						.split('\n')
						.map((line) => line.replace(/\s+/g, ' ').replace(/ (?=[.,!?])/g, '').trim())
						.filter(Boolean)
						.map((line) => (/[.!?:;,]["')\u201d]?$/.test(line) ? line : `${line}.`))
						.join(' ');
				};

				const say = (words) => {
					const place = region(HELP_LINES.test(words) ? 'assertive' : 'polite');
					place.textContent = words;
					// Nobody should come across it a second time when they read the page.
					setTimeout(() => {
						if (place.textContent === words) place.textContent = '';
					}, KEEP_MS);
				};

				const listen = () => {
					next = 0;
					// Nothing is said in a window that isn't in front. It is when it comes back.
					if (document.hidden) return;
					let waiting = false;
					for (const message of document.querySelectorAll('.message-listitem[aria-live="off"]')) {
						const known = heard.get(message);
						if (!known || !message.querySelector('.chat-assistant')) continue;
						const words = wordsOf(message);
						if (words === known.said) continue;
						if (words !== known.seen) {
							known.seen = words;
							waiting = true;
							continue;
						}
						const more = words.startsWith(known.said)
							? words.slice(known.said.length).trim()
							: known.written && words;
						known.said = words;
						if (more) say(more);
					}
					if (waiting) listenSoon();
				};
				const listenSoon = () => {
					next ||= setTimeout(listen, LOOK_AGAIN_MS);
				};

				const look = () => {
					for (const formula of document.querySelectorAll('[role="button"]:has(> .katex)')) {
						formula.removeAttribute('role');
						formula.removeAttribute('tabindex');
					}
					const live = '.message-listitem[aria-live="polite"]:has(.chat-assistant)';
					for (const message of document.querySelectorAll(live)) {
						region('polite');
						region('assertive');
						if (!heard.has(message)) {
							// An answer that is there already comes from an earlier visit.
							const words = wordsOf(message);
							heard.set(message, { said: words, seen: words, written: !words });
						}
						message.setAttribute('aria-live', 'off');
					}
					listenSoon();
				};
				new MutationObserver(look).observe(document, {
					subtree: true,
					childList: true,
					characterData: true,
					attributes: true,
					attributeFilter: ['aria-live', 'role']
				});
				document.addEventListener('visibilitychange', listenSoon);
			})();
		</script><!-- snflwr.ai: that was for everyone -->"""

# The page shows a box with the answer unless another answer is on its way.
_IN_ANSWERS = """

# snflwr.ai: an answer is shown in its chat only.
async def has_upcoming_reply(*_args, **_kwargs) -> bool:
    return True
"""


def with_page_lines(page: str) -> str:
    """The page with our lines first, so that they see everything that it draws."""
    # An older version of the lines, in a container that was started again after an update.
    first, last = (
        _PAGE_LINES.splitlines()[0],
        "<!-- snflwr.ai: that was for everyone -->",
    )
    page = re.sub(re.escape(first) + ".*?" + re.escape(last), "", page, flags=re.DOTALL)
    start, head, rest = page.partition("<head>")
    if not head or "<head>" in rest or "<script" in start:
        raise ValueError("Open WebUI's page has changed: for_everyone.py doesn't fit")
    return start + head + _PAGE_LINES + rest


def without_boxes(source: str) -> str:
    """utils/subagents.py, so that the page puts no box with an answer over itself."""
    if _IN_ANSWERS in source:
        return source
    if "\nasync def has_upcoming_reply(" not in source:
        raise ValueError("Open WebUI has changed: for_everyone.py doesn't fit")
    return source.rstrip("\n") + "\n" + _IN_ANSWERS


def check_program(build: Path) -> None:
    """Whether the page still has the parts that our lines look for."""
    missing = {part.encode() for part in _IN_THE_PROGRAM}
    for script in (build / "_app").rglob("*.js"):
        text = script.read_bytes()
        missing = {part for part in missing if part not in text}
        if not missing:
            return
    raise ValueError(
        "Open WebUI's page has changed: for_everyone.py doesn't find "
        + ", ".join(sorted(part.decode() for part in missing))
    )


def put_in_place(backend: Path = BACKEND, build: Path = BUILD) -> None:
    """Change Open WebUI's files, all or none of them."""
    check_program(build)
    page = build / "index.html"
    answers = backend / "utils/subagents.py"
    changed = {
        page: with_page_lines(page.read_text(encoding="utf-8")),
        answers: without_boxes(answers.read_text(encoding="utf-8")),
    }
    for path, text in changed.items():
        path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    try:
        put_in_place()
    except (OSError, ValueError) as problem:
        sys.exit(str(problem))
