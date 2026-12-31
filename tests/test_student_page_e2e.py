"""The student page in a real browser."""

import re
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

from tests.test_dashboards_e2e import _launch_chromium  # noqa: E402
from tests.test_student_page import StandIn, page_for, served  # noqa: E402

pytestmark = pytest.mark.e2e

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """The program, the stand-in for snflwr-api, and a browser."""
    api = StandIn()
    folder = tmp_path_factory.mktemp("student-page")
    with served(api.app) as api_url:
        with page_for(api_url, folder, secure_cookies=False) as client:
            with sync_playwright() as pw:
                browser = _launch_chromium(pw)
                yield str(client.base_url), api, browser
                browser.close()


@pytest.fixture
def page(site):
    """The page before anybody signed in. Fails if it did anything it shouldn't."""
    url, _, browser = site
    context = browser.new_context()
    page = context.new_page()
    strange = []
    page.on("dialog", lambda dialog: (strange.append("dialog"), dialog.dismiss()))
    page.on("pageerror", lambda error: strange.append(str(error)))
    page.on(
        "request",
        lambda request: request.url.startswith(url) or strange.append(request.url),
    )
    page.goto(url)
    page.wait_for_selector("#name")
    yield page
    context.close()
    assert not strange


def _words(page, call, *arguments):
    """Run a function of words.js in the page."""
    return page.evaluate(
        "async ([call, values]) => (await import('/page/words.js'))[call](...values)",
        [call, list(arguments)],
    )


def _shown(page, answer):
    """The HTML that an answer becomes."""
    return page.evaluate(
        """async (answer) => {
          const { inParts } = await import('/page/words.js');
          document.body.replaceChildren(inParts(answer));
          return document.body.innerHTML;
        }""",
        answer,
    )


def test_a_student_signs_in_asks_stops_and_comes_back(site, page):
    _, api, _ = site
    page.fill("#name", "Maya")
    page.fill("#password", "tigercloudpian")
    page.keyboard.press("Enter")
    expect(page.get_by_text("don't go together")).to_be_visible()
    page.fill("#password", "Tiger cloud piano")
    page.keyboard.press("Enter")
    expect(page.locator("#hello")).to_be_visible()

    page.fill("#message", "slowly please")
    page.keyboard.press("Enter")
    expect(page.locator(".tutors .answer")).to_contain_text("What do you")
    page.click(".send")  # which says "Stop" now
    expect(page.locator(".send")).to_have_text("Send")
    api.go_on.set()

    page.fill("#message", "And now?")
    page.keyboard.press("Enter")
    expect(page.locator(".tutors .answer").last).to_contain_text("know already?")

    page.reload()
    page.click("#open-chats")
    expect(page.locator("#chats li")).to_have_count(1)
    page.click("#chats li button")
    expect(page.locator(".talk li")).to_have_count(4)
    page.click("#sign-out")
    expect(page.locator("#name")).to_be_visible()
    expect(page.locator("#chats li")).to_have_count(0)


def test_a_late_answer_is_not_shown_to_the_next_student(site, page):
    """On a shared tablet Maya signs out while the tutor still writes to her."""
    _, api, _ = site
    api.go_on.clear()

    def sign_in(name):
        page.fill("#name", name)
        page.fill("#password", "tigercloudpiano")
        page.keyboard.press("Enter")
        expect(page.locator("#hello")).to_be_visible()

    sign_in("maya")
    page.fill("#message", "slowly, a secret")
    page.keyboard.press("Enter")
    expect(page.locator(".tutors .answer")).to_contain_text("What do you")
    page.click("#sign-out")
    sign_in("leo")
    with page.expect_event(
        "requestfinished", lambda request: request.url.endswith("/messages")
    ):
        api.go_on.set()
    page.click("#open-chats")
    expect(page.locator("#chats .note")).to_have_text("Your chats will be here.")
    expect(page.locator("body")).not_to_contain_text("secret")


def test_nothing_in_an_answer_runs_or_loads(page):
    hostile = (
        "<script>alert(1)</script>",
        '<img src="https://evil.example/a.png" onerror="alert(1)">',
        "![picture](https://evil.example/a.png)",
        "[click](javascript:alert(1))",
        "[click](https://evil.example/)",
        "https://evil.example/ and https://988lifeline.org.evil.example/",
        "https://988lifeline.org@evil.example/",
        "# <iframe src=https://evil.example>",
    )
    _shown(page, "\n\n".join(hostile))
    page.wait_for_timeout(200)
    made = page.evaluate(
        "[...document.body.querySelectorAll('*')]"
        ".map((node) => [node.localName, node.attributes.length])"
    )
    assert made
    for name, attributes in made:
        assert name in {"p", "h3", "br", "strong", "em"} and attributes == 0


def test_an_answer_that_is_cut_anywhere_can_be_shown(page):
    answer = (
        "A **bold** and *soft* `x < 1`:\n\n1. one\n2. two\n\n- a\n- b\n\n"
        "```\ncode\n```\n[a](b"
    )
    for end in range(len(answer) + 1):
        _shown(page, answer[:end])


@pytest.mark.parametrize(
    "answer, html",
    [
        ("One\ntwo", "<p>One<br>two</p>"),
        ("**4** and 2 * 3 * 4", "<p><strong>4</strong> and 2 * 3 * 4</p>"),
        ("- a\n- b", "<ul><li>a</li><li>b</li></ul>"),
        ("3. c", '<ol start="3"><li>c</li></ol>'),
        (
            "```\n<b>x</b>\n```",
            '<pre tabindex="0"><code>&lt;b&gt;x&lt;/b&gt;</code></pre>',
        ),
        (
            "See https://988lifeline.org/chat.",
            '<p>See <a href="https://988lifeline.org/chat" target="_blank" '
            'rel="noopener noreferrer">https://988lifeline.org/chat</a>.</p>',
        ),
    ],
)
def test_the_parts_of_an_answer(page, answer, html):
    assert _shown(page, answer) == html


def test_help_lines_are_found_and_other_numbers_are_not(page):
    def names(text):
        return [line["name"] for line in _words(page, "helpLinesIn", text)]

    assert names("If you are in danger right now, call 911.") == ["Call 911"]
    assert "Call 988" in names("Call or text 988 any time.")
    assert "Call Childhelp" in names("Call 1-800-422-4453 (Childhelp)")
    assert names("500 + 411 = 911. The sum is 988, or 1988 apples.") == []

    # Each time that a fixed reply of snflwr.ai names 911 or 988, it is found.
    for file in ("safety/disclosure_response.py", "core/proxy_messages.py"):
        source = (REPO_ROOT / file).read_text(encoding="utf-8")
        written = "".join(re.findall(r'^ +f?"(.*)"', source, re.M))
        numbers = list(re.finditer(r"(?<!\d-)\b(911|988)\b", written))
        assert numbers
        for found in numbers:
            around = written[max(0, found.start() - 90) : found.start() + 20]
            assert any(name.endswith(found[1]) for name in names(around)), around
