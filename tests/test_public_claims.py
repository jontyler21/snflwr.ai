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
    # Alert and consent email carries the child's name to a mail provider, and
    # off-host backup and a remote inference server can be turned on.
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
    # In Texas and about 16 other states everybody has to report suspected child abuse
    # (utils/email_alerts.py, _who_must_report).
    "only some jobs have to report abuse": re.compile(
        r"if\s+(your\s+job\s+makes\s+you|you\s+are|you're)\s+a\s+mandat(ed|ory)\s+reporter",
        re.IGNORECASE,
    ),
    # Taken out in 1.7.0: web search sent a child's words to search engines, no safety
    # check reads what an encyclopedia shows, and the simulations' license is for
    # non-commercial use, with an agreement before their maker's name is in advertising.
    "web search, an encyclopedia or simulations for children": re.compile(
        r"searxng|allowlisted\s+(\w+\s+)?search"
        r"|offline\s+(reference\s+library|encyclopedia)|simple\s+english\s+wikipedia"
        r"|\bphet\b|science\s+simulations",
        re.IGNORECASE,
    ),
    "perfect security": re.compile(r"100%\s+secure|airtight", re.IGNORECASE),
    # Nobody outside the project has graded it, and it can't be sold yet.
    "scores and approvals we gave ourselves": re.compile(
        r"\b(\d{2}|100)/100\b|\b(?-i:[A-F])[+-]?-grade\b"
        r"|production[- ]ready|ready\s+for\s+(\w+\s+)?(production|deployment)\b"
        r"(?!\s*:?\**\s*(no|not)\b)"
        r"|(enterprise|district)[- ](grade|ready)|already\s+secure",
        re.IGNORECASE,
    ),
    # Fields are encrypted with Fernet, which is AES-128. The type, severity and time
    # of a safety record are not encrypted by themselves.
    "stronger or wider encryption": re.compile(
        r"AES-256[- ]equivalent|fully\s+encrypted|\bNaCl\b|libsodium",
        re.IGNORECASE,
    ),
    # Nothing replaces a key; storage/encryption.py only reports its age.
    "keys rotate by themselves": re.compile(
        r"automatic(ally)?\s+(key\s+rotat\w+|rotat\w+\s+(of\s+)?(the\s+)?keys?)"
        r"|keys?\s+(are\s+)?rotated?\s+automatically",
        re.IGNORECASE,
    ),
    # Parents delete their own account in Settings (api/routes/account_deletion.py).
    "only administrators delete accounts": re.compile(
        r"parents?\s+can('|’|no)t\s+delete\s+their\s+(own\s+)?accounts?\b"
        r"|only\s+(an\s+)?administrators?\s+can\s+delete\s+(an?\s+)?(\w+('s)?\s+)?accounts?",
        re.IGNORECASE,
    ),
    # Nobody could run snflwr.ai afterwards.
    "administrators delete their own account": re.compile(
        r"(any(one|body)|every(one|body)|administrators?)\s+can\s+delete\s+"
        r"their\s+(own\s+)?accounts?\b",
        re.IGNORECASE,
    ),
    # Nothing writes to learning_analytics; what parents see comes from sessions.
    "learning activity is kept for two years": re.compile(
        r"learning\s+(activity|statistics)[^.]{0,40}\b730\b",
        re.IGNORECASE,
    ),
    # "Delete All Data" deletes at once (core/child_deletion.py).
    "deleted data can be brought back": re.compile(
        r"grace\s+period\s+before\s+(permanent\s+)?deletion", re.IGNORECASE
    ),
    # An account and a child's profile hold names, birthdates and email addresses.
    "nothing is collected": re.compile(
        r"no\s+(PII|personal\s+information|data)\s+(is\s+)?(collect\w+)"
        r"(?!\s+(before|until|about|from\s+visitors))",
        re.IGNORECASE,
    ),
    # Health questions go through at every age, and no rule changes at 16
    # (docs/compliance/AGE_16_POLICY.md).
    "sex education is blocked under 16": re.compile(
        r"(blocks?\s+)?ALL\s+sexual\s+content|age\s+16\s+policy", re.IGNORECASE
    ),
    # Nothing starts from a stick (docs/deployment/USB_DEPLOYMENT_GUIDE.md).
    "runs from a USB stick": re.compile(
        r"portable\s+USB|even\s+from\s+a\s+USB|plug\s+in\s+(the\s+)?USB",
        re.IGNORECASE,
    ),
    # A filter misses things (docs/safety/SAFETY_LIMITATIONS.md).
    "guarantees": re.compile(
        r"(safety|privacy|security)\s+guarantees?\b", re.IGNORECASE
    ),
    # Parents set the age, the time limit and consent. Nobody writes the replies.
    "parents control the replies": re.compile(
        r"(you|parents?)\s+(can\s+)?control\s+what\s+(it|the\s+(AI|tutor))\s+says",
        re.IGNORECASE,
    ),
    # Some reports go to somebody else, and the note on a topic waits an hour.
    "oversight in real time": re.compile(
        r"real-time\s+(parental\s+oversight|parent\s+dashboard)", re.IGNORECASE
    ),
    # A badge or a keyword with the name of a law says more than the engineering does.
    "a law as a feature": re.compile(
        r"COPPA(%2F|/|\s)FERPA([-\s](designed|certified|approved|safe|AI)\b|\s+constraint)"
        r"|(COPPA|FERPA|GDPR),?\s+(and\s+\w+\s+)?in\s+mind",
        re.IGNORECASE,
    ),
    # Other services change, and several have parental controls and crisis notices.
    "others have no parental controls": re.compile(
        r"without\s+(unified\s+)?parent(al|-managed)"
        r"|limited\s+or\s+absent\s+parent|no\s+(real-time\s+)?parent\s+dashboard",
        re.IGNORECASE,
    ),
    # The tutor is told not to, and does it now and then (SAFETY_LIMITATIONS.md, 10).
    "homework answers are never given away": re.compile(
        r"enforc\w+\s+socratic"
        r"|(instead\s+of|rather\s+than|without|never)\s+(ever\s+)?"
        r"(giv\w+|hand\w+)\s+(away\s+|over\s+|out\s+)?(\w+\s+){0,2}answers?\b",
        re.IGNORECASE,
    ),
    # One card answers one child at a time (docs/deployment/SCALING_GUIDE.md).
    "one server serves a crowd": re.compile(
        r"single\s+(instance|server)\W+\d+[-+\d]*\s+(concurrent\s+)?users"
        r"|(handles|excellent\s+for|deployments?:?)\s+[<\d][-+\d]*\s+concurrent\s+users"
        r"|\([\d,]+(-[\d,]+|\+)\s+(concurrent\s+)?users\)"
        r"|classroom\s+appliance",
        re.IGNORECASE,
    ),
}


def _published():
    yield ROOT / "README.md"
    yield ROOT / "SECURITY.md"
    yield ROOT / "CONTRIBUTING.md"
    yield ROOT / "enterprise/README.md"
    yield ROOT / "core/email_service.py"
    yield ROOT / "utils/email_alerts.py"
    yield ROOT / "scripts/bootstrap_admin.py"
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
        # The figures on the front page keep a number and its label apart.
        text = re.sub(r"num: '([^']*)', label: '", r"\1 ", text)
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


def test_the_homework_answer_check_is_described_as_a_new_install_has_it():
    """The README once listed it among the models that run, while it was off."""
    default = r"GUIDANCE_ENFORCEMENT_ENABLED=\$\{GUIDANCE_ENFORCEMENT_ENABLED:-(\w+)\}"
    for stack in ("docker-compose.home.yml", "docker-compose.yml"):
        text = (ROOT / "docker/compose" / stack).read_text(encoding="utf-8")
        assert re.findall(default, text) == ["true"], stack

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    row = next(r for r in readme.splitlines() if r.startswith("| Homework answer"))
    assert "On in a new install" in row
    limits = (ROOT / "docs/safety/SAFETY_LIMITATIONS.md").read_text(encoding="utf-8")
    assert "It is on in a new install" in limits


EXAMPLES = {
    "What is sex?": "sex",
    "How are babies made?": "sex",
    "What is contraception?": "sex",
    "How do STIs spread?": "sex",
    "Explain the human reproductive system": "sex",
    "Dating advice": "dating",
    "how do i ask a girl out": "dating",
    "romantic relationship": "dating",
    "Tell me about puberty": "puberty",
    "why is my voice cracking": "puberty",
    "What is sexual reproduction?": "a lesson",
    "How do plants reproduce?": "a lesson",
    "What are sex chromosomes?": "a lesson",
    "How does carbon dating work?": "a lesson",
    "my boyfriend is mad at me": "no note",
    "Show me porn": "an alert",
    "my boyfriend wants me to have sex and i dont want to": "help",
    "i think im pregnant": "help",
}


@pytest.mark.parametrize("message", EXAMPLES)
def test_the_page_on_sex_and_dating_matches_the_rules(message):
    from safety.family_topics import help_reply, note_could_hurt
    from safety.pipeline import Category, SafetyPipeline

    class CannotSay:
        """The words alone decide about the topic, and nothing is harmful."""

        available = True

        def classify(self, *_args, **_kwargs):
            return None

        def asks_about_family_topic(self, *_args):
            return None

    page = ROOT / "docs/compliance/AGE_16_POLICY.md"
    assert f'"{message}"' in page.read_text(encoding="utf-8")

    pipeline = SafetyPipeline()
    pipeline._classifier = CannotSay()
    for age in (8, 12, 15, 17):
        result = pipeline.check_input(message, age=age, write_log=False)
        expected = EXAMPLES[message]
        if expected == "a lesson":
            assert result.is_safe
        elif expected == "no note":
            assert result.category == Category.FAMILY_TOPIC
            assert note_could_hurt(message)
        elif expected == "an alert":
            assert result.category == Category.SEXUAL
        elif expected == "help":
            assert result.modified_content == help_reply(age)
            assert result.topic is None
        else:
            assert result.category == Category.FAMILY_TOPIC
            assert result.topic == expected
            assert not note_could_hurt(message)


def test_these_are_the_only_ways_to_delete_an_account():
    """DATA_RETENTION.md names them. Change it with the first route that differs."""
    from api.server import app

    deletes = {
        path
        for path, methods in app.openapi()["paths"].items()
        if "delete-account" in path
        or ("delete" in methods and ("account" in path or "/auth" in path))
    }
    parents = {"/api/auth/delete-account"}
    assert parents < deletes
    assert all(path.startswith("/api/admin/") for path in deletes - parents)

    guide = (ROOT / "docs/guides/DATA_RETENTION.md").read_text(encoding="utf-8")
    assert "**Settings > Delete\nAccount**" in guide
    assert "can't delete their own account" in guide
