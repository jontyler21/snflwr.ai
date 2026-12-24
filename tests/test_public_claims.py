"""What we tell parents and schools must match what the code does.

Each pattern below is a sentence that was published and was not true. They are
blocked here because the same copy lives in a README, a website, text files for AI
crawlers and in-app strings, and a claim corrected in one place keeps coming back
from another.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

FALSE_CLAIMS = {
    # Alert and consent email carries the child's name to a mail provider, and web
    # search, off-host backup and a remote inference server can be turned on.
    "data never leaves": re.compile(
        r"(no|zero|without)\s+(\w+\s+)?data\s+(\w+\s+)?leav(e|es|ing)"
        r"|nothing\s+leaves|(data|chats?|conversations?)\s+never\s+leaves?"
        r"|never\s+sent\s+to\s+external|nothing\s+is\s+sent\s+to\s+the\s+cloud"
        r"|NO\s+data\s+sent",
        re.IGNORECASE,
    ),
    # Under-13 consent and parent alerts need email, which needs a connection.
    "fully offline": re.compile(
        r"(100%|fully|completely)\s+offline(?!-capable)", re.IGNORECASE
    ),
    # audit_log is an ordinary table; nothing detects an edited row.
    "tamper-evident": re.compile(r"tamper[- ](evident|proof)", re.IGNORECASE),
    # Study Vault notes are plain Markdown files.
    "no plaintext": re.compile(
        r"never\s+stored\s+in\s+plaintext|no\s+plaintext\s+pii"
        r"|encrypted\s+(\*\*)?(silverbullet\s+)?study\s+vault",
        re.IGNORECASE,
    ),
    # An admin account chats without the safety pipeline (SAFETY_LIMITATIONS.md).
    "no bypass": re.compile(
        r"zero\s+bypass|no\s+(path|way)\s+around\s+it", re.IGNORECASE
    ),
    # The only certified tutor needs a 24 GB graphics card, and the two safety
    # models use about 14 GB of memory (core/serving_plan.py).
    "small hardware": re.compile(
        r"\b[48]\s?GB\+?\s+RAM\s+(is\s+)?recommended"
        r"|recommend(s|ed)?(\s+minimum)?:?\s+[48]\s?GB",
        re.IGNORECASE,
    ),
    # Some reports go to somebody else first, and email has to be set up.
    "every alert reaches parents at once": re.compile(
        r"(immediately|always|instantly)\s+(alert|notif)\w*\s+parents"
        r"|(alert|notif)\w*\s+parents\s+(immediately|instantly|in\s+real\s+time)"
        r"|real-time\s+parent\s+alerts",
        re.IGNORECASE,
    ),
    # Open WebUI keeps the chat page's messages in its own database, which only home
    # installs made with deploy.sh encrypt (docs/guides/CHAT_STORAGE.md).
    "all chats encrypted": re.compile(
        r"emails,?\s+and\s+chats\s+(are\s+)?encrypted"
        r"|encrypts\s+names,\s+birthdates,\s+emails\s+and\s+chats",
        re.IGNORECASE,
    ),
    # No lawyer has reviewed the product and its legal documents are drafts.
    "legally compliant": re.compile(
        r"(COPPA|FERPA|GDPR|S9051-?B)(\s+(and|&|&amp;)\s+(COPPA|FERPA))?"
        r"[-\s:*]+(\w+\s+)?complian(t\b|ce:?\**:?\s+\d)"
        r"|FULLY\s+COMPL(Y|IES|IANT)|(COPPA|FERPA)\s+ready"
        r"|\*\*COMPLIES\*\*"
        r"|(COPPA|FERPA)\s+score|follows\s+these\s+compliance\s+frameworks",
        re.IGNORECASE,
    ),
    # The privacy policy, terms and school agreement are drafts in legal/.
    "legal documents are published": re.compile(
        r"(privacy\s+policy|terms\s+of\s+service)\s+published"
        r"|\[x\]\s+data\s+processing\s+agreement",
        re.IGNORECASE,
    ),
    # The mail provider gets the child's name, and see "data never leaves" above.
    "nothing is shared": re.compile(
        r"(no|zero|without)\s+third[- ]party\s+(data\s+)?sharing"
        r"|never\s+shared?\s+with\s+third\s+part"
        r"|SHARE_DATA_WITH_THIRD_PARTIES\s*=\s*False",
        re.IGNORECASE,
    ),
    # Consent is for children under 13, and the parent enters the child's name and
    # birthdate before giving it (core/coppa_gate.py).
    "consent covers all data": re.compile(
        r"all\s+child(ren's)?\s+data\s+is\s+collected\s+with"
        r"|consent\s+(is\s+)?required\s+before\s+(any\s+)?data\s+collection",
        re.IGNORECASE,
    ),
    # A report about somebody at home is held back (SAFETY_LIMITATIONS.md, 6).
    "parents see every chat": re.compile(
        r"complete\s+conversation\s+history|every\s+chat\s+is\s+shown",
        re.IGNORECASE,
    ),
    "perfect security": re.compile(r"100%\s+secure", re.IGNORECASE),
}


def _published():
    yield ROOT / "README.md"
    yield ROOT / "SECURITY.md"
    for folder, suffixes in {
        "docs": {".md"},
        "website/app": {".tsx", ".ts"},
        "website/content": {".json"},
        "website/public": {".txt", ".svg"},
        "api/static/dashboard": {".js", ".html"},
        "installer": {".py"},
    }.items():
        for path in sorted((ROOT / folder).rglob("*")):
            if path.suffix in suffixes and "node_modules" not in path.parts:
                yield path


@pytest.mark.parametrize("claim", FALSE_CLAIMS)
def test_claim_is_not_published(claim):
    found = []
    for path in _published():
        # Copy wraps across lines, and Markdown quotes start each one with ">".
        text = re.sub(r"\s*\n[\s>]*", " ", path.read_text(encoding="utf-8"))
        for match in FALSE_CLAIMS[claim].finditer(text):
            around = text[max(0, match.start() - 40) : match.end() + 40]
            found.append(f"{path.relative_to(ROOT)}: ...{around}...")
    assert not found, "\n".join(found)


def test_the_real_exception_is_stated_where_the_privacy_claim_is_made():
    """Saying what does leave is the point, not just dropping the slogan."""
    for name in (
        "README.md",
        "website/public/llms-full.txt",
        "website/public/llms.txt",
    ):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
        assert "child's name" in text, f"{name} must say alert email names the child"
