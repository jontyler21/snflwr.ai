"""The student page in a real browser."""

import re
from pathlib import Path

import httpx
import pytest

pytest.importorskip("playwright")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

from tests.test_dashboards_e2e import _launch_chromium  # noqa: E402
from tests.test_student_page import API_KEY, StandIn, page_for, served  # noqa: E402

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


def test_a_closed_account_leads_to_help_and_leaves_the_device_free(site, page):
    url, api, _ = site

    def set_open(is_open):
        answer = httpx.patch(
            f"{url}/accounts/snflwr-leo",
            json={"open": is_open},
            headers={"Authorization": f"Bearer {API_KEY}"},
        )
        assert answer.status_code == 200

    def sign_in(name):
        page.fill("#name", name)
        page.fill("#password", "tigercloudpiano")
        page.keyboard.press("Enter")

    sign_in("leo")
    expect(page.locator("#hello")).to_be_visible()
    set_open(False)
    try:
        # The open page finds out with the next message, which reaches nobody.
        asked = len(api.asked)
        page.fill("#message", "hi")
        page.keyboard.press("Enter")
        expect(page.locator("#name")).to_be_visible()
        assert len(api.asked) == asked
        sign_in("leo")
        expect(page.locator("#problem")).to_contain_text("open right now")
        expect(page.locator("#problem")).to_contain_text("1-800-422-4453")
        sign_in("maya")
        expect(page.locator("#hello")).to_be_visible()
    finally:
        set_open(True)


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
        "```\ncode\n```\n$$\n\\frac{1}{\\sqrt{2}}\n$$\n$x^{2}$ [a](b"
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


# What the tutor writes, and how a person would say it.
FORMULAS = [
    (
        r"$\frac{3}{4} + \frac12 = 1\frac{1}{4}$",
        "3 fourths plus 1 half equals 1 and 1 fourth",
    ),
    (r"$-5 + (-3) \times -2$", "negative 5 plus negative 3 times negative 2"),
    (r"$3(x - 1)$", "3 times open parenthesis x minus 1 close parenthesis"),
    (r"$f'(x) = 3x^2$", "f prime of x equals 3 x squared"),
    (
        r"$10^12 > 10^{-3}$",
        "10 to the power of 12 is greater than 10 to the power of negative 3",
    ),
    (
        r"$\sqrt[3]{27} \le \sqrt{16}$",
        "the cube root of 27 is less than or equal to the square root of 16",
    ),
    (r"$36\text{ g}$ of $\text{H}_2\text{O}$", "36 g of H 2 O"),
    (r"\(90^\circ\) and \[5\%\]", "90 degrees and 5 percent"),
    (r"$\sin(x) + \log_2 8$", "sine of x plus log base 2 of 8"),
    (r"$0.\overline{3}$", "0 point 3 with a line above"),
    (
        "$$\n\\begin{aligned}\n2x + 3 &= 11 \\\\\nx &= 4\n\\end{aligned}\n$$",
        "2 x plus 3 equals 11. x equals 4",
    ),
    (
        r"$x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$",
        "x equals the fraction negative b plus or minus the square root of b squared "
        "minus 4 a c, end of root, over 2 a, end of fraction",
    ),
]


@pytest.mark.parametrize("written, said", FORMULAS)
def test_a_formula_is_drawn_and_can_be_said(page, written, said):
    drawn = _shown(page, written)
    assert "<math" in drawn and "$" not in drawn and "\\" not in drawn
    assert _words(page, "asSpoken", written) == f"{said}."


@pytest.mark.parametrize(
    "text",
    [
        "It costs $5 and $10, or $3-$4.",
        "A $20 item with 5% tax: multiply 20 by 0.05 to get $1.00.",
        "Take $2 for every pen you buy$ and go on",
        # Not shown half right, but as it was written.
        r"$\unknown{x}$ and $\frac{1}$ and $\sqrt{2$ and $\left( x$",
        r"$\begin{array}{c} x \end{array}$",
        r"$\text{a} \href{https://evil.example}{b}$",
        "$$ x = 5",
        "$$",
    ],
)
def test_what_is_no_formula_stays_as_it_was_written(page, text):
    _shown(page, text)
    assert page.evaluate("document.querySelector('math')") is None
    assert page.evaluate("document.body.textContent") == text


def test_two_lines_of_a_sum_are_aligned(page):
    _shown(page, "$$\\begin{aligned} 2x + 3 &= 11 \\\\ x &= 4 \\end{aligned}$$")
    ends = page.evaluate(
        "[...document.querySelectorAll('mtd:first-child > *')]"
        ".map((sum) => Math.round(sum.getBoundingClientRect().right))"
    )
    assert len(ends) == 2 and ends[0] == ends[1]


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
