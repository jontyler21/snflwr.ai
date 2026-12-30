"""What a screen reader gets from the chat page, with the lines of for_everyone.py.

The page here is built like Open WebUI's: the newest answer is marked as live and drawn a
second time, in pieces, when it is complete.
"""

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright  # noqa: E402

from tests.test_dashboards_e2e import _launch_chromium  # noqa: E402

pytestmark = pytest.mark.e2e

_SPEC = importlib.util.spec_from_file_location(
    "for_everyone",
    Path(__file__).resolve().parents[1] / "docker/open-webui/for_everyone.py",
)
for_everyone = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(for_everyone)

HELP = [
    "<p>Thank you for telling me. I believe you</p>",
    "<p>Please call or text <strong>988</strong></p>",
    "<ul><li>If you are in danger now, call 911.</li></ul>",
]

_HELPERS = """<script>
window.said = [];
new MutationObserver(() => {
  for (const place of document.querySelectorAll('.snflwr-said')) {
    const words = place.textContent;
    const last = place.dataset.last || '';
    if (words && words !== last) window.said.push([place.getAttribute('aria-live'), words]);
    place.dataset.last = words;
  }
}).observe(document, { subtree: true, childList: true, characterData: true });
// An answer starts empty and is written later, as in Open WebUI.
window.message = (html, who = 'assistant') => {
  document.querySelectorAll('[aria-live="polite"].message-listitem')
    .forEach((older) => older.setAttribute('aria-live', 'off'));
  const item = document.createElement('div');
  item.className = 'message-listitem';
  item.setAttribute('aria-live', 'polite');
  item.innerHTML = `<div class="chat-${who}">${html}</div>`;
  document.querySelector('#messages').append(item);
  return item.firstChild;
};
</script>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        chromium = _launch_chromium(pw)
        yield chromium
        chromium.close()


@pytest.fixture
def chat(browser):
    page = browser.new_page()
    page.set_content(
        for_everyone.with_page_lines(
            "<html><head>"
            + _HELPERS
            + "</head><body><div id='messages'></div></body></html>"
        )
    )
    yield page
    page.close()


def _said(page, wait=1300):
    page.wait_for_timeout(wait)
    return page.evaluate("window.said")


def test_an_answer_with_help_lines_is_said_once_whole_and_at_once(chat):
    chat.evaluate("message('my dad hits me', 'user')")
    chat.evaluate(
        """async (parts) => {
          const answer = message('');
          await new Promise((done) => setTimeout(done, 60));
          for (const order of [[2, 0], [0, 1, 2]]) {
            answer.innerHTML = '';
            for (const i of order) {
              answer.insertAdjacentHTML('beforeend', parts[i]);
              await new Promise((done) => setTimeout(done, 60));
            }
          }
        }""",
        HELP,
    )
    assert _said(chat) == [
        [
            "assertive",
            "Thank you for telling me. I believe you. Please call or text 988. "
            "If you are in danger now, call 911.",
        ]
    ]
    live = "document.querySelectorAll('.message-listitem[aria-live=\"polite\"]').length"
    assert chat.evaluate(live) == 0


def test_only_what_is_new_is_said(chat):
    """An answer from an earlier visit isn't. One that goes on is said from there."""
    chat.evaluate("message('<p>An older answer.</p>')")
    assert _said(chat, 1000) == []
    chat.evaluate("window.answer = message(''), 0")
    chat.evaluate("answer.innerHTML = '<p>One.</p>'")
    assert _said(chat) == [["polite", "One."]]
    chat.evaluate("answer.insertAdjacentHTML('beforeend', '<p>Two.</p>')")
    assert _said(chat) == [["polite", "One."], ["polite", "Two."]]


def test_a_formula_is_words_and_no_button_without_a_name(chat):
    chat.evaluate("""async () => {
          const answer = message('');
          await new Promise((done) => setTimeout(done, 60));
          answer.innerHTML = `<p>The area: <span role="button" tabindex="0">
            <span class="katex"><span class="katex-mathml"><math><semantics><mi>A</mi>
            <annotation>A = \\\\frac{1}{2} b^2</annotation></semantics></math></span>
            <span class="katex-html" aria-hidden="true">A=21b2</span></span></span></p>
            <button>Copy</button>`;
        }""")
    assert _said(chat) == [["polite", "The area: A = 1 over 2 b squared."]]
    assert chat.locator('[role="button"]').count() == 0


def test_a_button_with_the_focus_can_be_seen(chat):
    chat.evaluate("message('<p>Hi.</p><button style=\"opacity: 0\">Copy</button>')")
    button = chat.locator("button")
    assert button.evaluate("(node) => getComputedStyle(node).opacity") == "0"
    chat.keyboard.press("Tab")
    assert button.evaluate("(node) => getComputedStyle(node).opacity") == "1"
