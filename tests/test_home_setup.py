"""scripts/home_setup.py: the steps that make a home install safe by default."""

import json
import smtplib
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from scripts import home_setup as hs

KEY = "k" * 64


@pytest.fixture
def env(tmp_path):
    path = tmp_path / ".env.home"
    path.write_text(
        "# keep this comment\n"
        "DB_ENCRYPTION_ENABLED=true\n"
        f"DB_ENCRYPTION_KEY={KEY}\n"
        f"INTERNAL_API_KEY={KEY}\n"
        "SMTP_ENABLED=false\n"
        "# SMTP_HOST=smtp.gmail.com\n"
    )
    return hs.EnvFile(path)


@pytest.fixture
def lan(monkeypatch):
    monkeypatch.setattr(hs, "detect_lan_ip", lambda: "192.168.1.50")
    monkeypatch.setattr(hs, "running_in_wsl", lambda: False)
    monkeypatch.setattr(hs.socket, "gethostname", lambda: "Den-PC")


# --- .env.home ---------------------------------------------------------------


def test_env_update_replaces_adds_and_keeps_comments(env):
    assert env.update({"SMTP_ENABLED": "true", "NEW": "a b"}) is True
    text = env.path.read_text()
    assert "# keep this comment" in text and "# SMTP_HOST=smtp.gmail.com" in text
    assert text.count("SMTP_ENABLED=") == 1
    assert env.get("SMTP_ENABLED") == "true" and env.get("NEW") == "a b"
    assert env.path.stat().st_mode & 0o777 == 0o600
    assert env.update({"NEW": "a b"}) is False


def test_env_update_collapses_duplicates_to_the_new_value(env):
    env.path.write_text("A=1\nB=x\nA=2\n")
    assert env.get("A") == "2"  # bash semantics
    env.update({"A": "3"})
    assert env.path.read_text() == "A=3\nB=x\n"


@pytest.mark.parametrize("value", ['p$HOME`id`"\\ #!&', "https://a:1, https://b:2"])
def test_written_values_survive_bash_source(env, value):
    env.update({"SMTP_PASSWORD": value})
    out = subprocess.run(
        [
            "bash",
            "-c",
            'set -a; source "$1"; printf %s "$SMTP_PASSWORD"',
            "_",
            env.path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout == value
    assert env.get("SMTP_PASSWORD") == value


@pytest.mark.parametrize("value", ["it's", "a\nINTERNAL_API_KEY=x"])
def test_values_that_cannot_be_quoted_are_refused(env, value):
    before = env.path.read_text()
    with pytest.raises(ValueError):
        env.update({"SMTP_PASSWORD": value})
    assert env.path.read_text() == before


# --- network -----------------------------------------------------------------


def test_network_points_gateway_and_email_links_at_the_lan_address(env, lan):
    assert hs.configure_network(env) == hs.EXIT_OK
    assert env.get("HOME_LAN_HOST") == "192.168.1.50"
    assert env.get("GATEWAY_CHAT_SITES").split(", ") == [
        "https://192.168.1.50:3443",
        "https://den-pc.local:3443",
        "https://localhost:3443",
    ]
    assert "https://192.168.1.50:3444" in env.get("GATEWAY_DASHBOARD_SITES")
    assert env.get("BASE_URL") == "https://192.168.1.50:3444"


def test_network_follows_a_changed_address(env, lan, monkeypatch):
    hs.configure_network(env)
    monkeypatch.setattr(hs, "detect_lan_ip", lambda: "192.168.1.77")
    hs.configure_network(env)
    assert env.get("BASE_URL") == "https://192.168.1.77:3444"
    assert "192.168.1.50" not in env.path.read_text()


def test_network_keeps_a_base_url_the_family_set(env, lan):
    env.update({"BASE_URL": "https://learn.example.org"})
    hs.configure_network(env)
    assert env.get("BASE_URL") == "https://learn.example.org"


def test_network_sets_the_chat_address_shown_to_parents(env, lan, monkeypatch):
    hs.configure_network(env)
    assert env.get("OPEN_WEBUI_URL") == "https://192.168.1.50:3443"
    env.update({"GATEWAY_CHAT_PORT": "8443"})
    monkeypatch.setattr(hs, "detect_lan_ip", lambda: "192.168.1.77")
    hs.configure_network(env)
    assert env.get("OPEN_WEBUI_URL") == "https://192.168.1.77:8443"
    env.update({"OPEN_WEBUI_URL": "https://chat.example.org"})
    hs.configure_network(env)
    assert env.get("OPEN_WEBUI_URL") == "https://chat.example.org"


def test_network_honours_home_host_and_rejects_nonsense(env, lan):
    env.update({"HOME_HOST": "tutor.lan"})
    hs.configure_network(env)
    assert env.get("HOME_LAN_HOST") == "tutor.lan"
    env.update({"HOME_HOST": "x} respond pwned"})
    hs.configure_network(env)
    assert env.get("HOME_LAN_HOST") == "192.168.1.50"


def test_unencrypted_install_keeps_a_base_url_that_lets_it_start(env, lan, capsys):
    """A LAN BASE_URL makes config.py refuse to start without encryption."""
    env.update({"DB_ENCRYPTION_ENABLED": "false"})
    hs.configure_network(env)
    assert env.get("BASE_URL") == ""
    assert "database encryption is off" in capsys.readouterr().out


def test_network_without_a_lan_address_stays_on_this_computer(env, lan, monkeypatch):
    monkeypatch.setattr(hs, "detect_lan_ip", lambda: None)
    assert hs.configure_network(env) == hs.EXIT_OK
    assert env.get("HOME_LAN_HOST") == "localhost"
    assert env.get("BASE_URL") == ""


# --- owner -------------------------------------------------------------------


class FakeStack:
    """Stands in for Open WebUI and snflwr-api on one port."""

    def __init__(self, onboarding=True, signup_open=False, role="admin"):
        self.calls = []
        stack = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self, body, code=200):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                body = {"features": {"enable_signup": signup_open}}
                if onboarding:
                    body["onboarding"] = True
                self._reply(body)

            def do_POST(self):
                size = int(self.headers["Content-Length"])
                payload = json.loads(self.rfile.read(size))
                stack.calls.append((self.path, payload))
                self._reply({"role": role})

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def stack():
    started = []

    def start(**kwargs):
        started.append(FakeStack(**kwargs))
        return started[-1]

    yield start
    for item in started:
        item.server.shutdown()
        item.server.server_close()


@pytest.fixture
def typed(monkeypatch):
    """Answer prompts in order, as if at a terminal."""

    def _typed(answers=(), secrets=()):
        answers, secrets = iter(answers), iter(secrets)
        monkeypatch.setattr(hs, "interactive", lambda: True)
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))
        monkeypatch.setattr(hs.getpass, "getpass", lambda *_: next(secrets))

    return _typed


def test_owner_is_created_in_both_apps(stack, typed):
    fake = stack()
    typed(["Pat", "not-an-email", "pat@example.com"], ["short"] + ["long-enough-1"] * 2)
    assert hs.ensure_owner(fake.url, fake.url) == hs.EXIT_OK
    creds = {"email": "pat@example.com", "password": "long-enough-1"}
    assert fake.calls == [
        ("/api/v1/auths/signup", {"name": "Pat", **creds}),
        ("/api/admin/login", creds),
    ]


def test_owner_needed_but_no_terminal(stack, monkeypatch):
    monkeypatch.setattr(hs, "interactive", lambda: False)
    fake = stack()
    assert hs.ensure_owner(fake.url, fake.url) == hs.EXIT_NEEDS_OWNER
    assert fake.calls == []


def test_existing_owner_is_left_alone(stack, capsys):
    fake = stack(onboarding=False)
    assert hs.ensure_owner(fake.url, fake.url) == hs.EXIT_OK
    assert fake.calls == [] and "OPEN" not in capsys.readouterr().out


def test_open_signups_are_reported(stack, capsys):
    fake = stack(onboarding=False, signup_open=True)
    assert hs.ensure_owner(fake.url, fake.url) == hs.EXIT_OK
    assert "signups are OPEN" in capsys.readouterr().out


def test_losing_the_race_for_the_first_account_is_a_failure(stack, typed):
    fake = stack(role="user")
    typed(["Pat", "pat@example.com"], ["long-enough-1"] * 2)
    assert hs.ensure_owner(fake.url, fake.url) == hs.EXIT_FAILED


def test_unreachable_webui_is_not_mistaken_for_a_finished_setup():
    dead = "http://127.0.0.1:1"
    assert hs.ensure_owner(dead, dead) == hs.EXIT_FAILED


# --- email -------------------------------------------------------------------


@pytest.fixture
def smtp(monkeypatch):
    """Records what is sent; set .error to make sign-in fail."""

    class Server:
        error = None
        sent: list = []
        steps: list = []

        def __init__(self, host, port, timeout=None):
            Server.steps.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context):
            Server.steps.append(("starttls",))

        def login(self, user, password):
            Server.steps.append(("login", user, password))
            if Server.error:
                error, Server.error = Server.error, None
                raise error

        def send_message(self, message):
            Server.sent.append(message)

    class EncryptedServer(Server):
        def __init__(self, host, port, timeout=None, context=None):
            assert context is not None
            Server.steps.append(("connect encrypted", host, port))

    Server.sent, Server.steps = [], []
    monkeypatch.setattr(hs.smtplib, "SMTP", Server)
    monkeypatch.setattr(hs.smtplib, "SMTP_SSL", EncryptedServer)
    return Server


def test_gmail_setup_sends_a_test_then_saves(env, typed, smtp):
    typed(["", "alerts.home@gmail.com", "pat@gmail.com"], ["abcd efgh ijkl mnop"])
    assert hs.configure_email(env, force=False) == hs.EXIT_OK
    assert smtp.steps == [
        ("connect", "smtp.gmail.com", 587),
        ("starttls",),
        ("login", "alerts.home@gmail.com", "abcdefghijklmnop"),
    ]
    (test,) = smtp.sent
    assert test["To"] == "pat@gmail.com"
    assert test["From"] == '"snflwr.ai Safety Monitor" <alerts.home@gmail.com>'
    assert test["Date"] and test["Message-ID"].endswith("@gmail.com>")
    assert env.get("SMTP_FROM_EMAIL") == "alerts.home@gmail.com"
    assert env.get("SMTP_ENABLED") == "true"
    assert env.get("SMTP_PASSWORD") == "abcdefghijklmnop"
    assert env.get("ADMIN_EMAIL") == "pat@gmail.com"
    assert hs.missing_email_settings(env) == []


def test_settings_that_do_not_work_are_never_saved(env, typed, smtp):
    smtp.error = smtplib.SMTPAuthenticationError(535, b"no")
    typed(["y", "pat@gmail.com", "", "n"], ["wrong"])
    before = env.path.read_text()
    assert hs.configure_email(env, force=False) == hs.EXIT_OK
    assert env.path.read_text() == before


def test_outlook_is_refused_and_custom_server_accepted(env, typed, smtp):
    typed(
        ["pat@outlook.com", "pat@example.org", "mail.example.org", "0", "2525", "", ""],
        ["it's", "s3cret$x"],
    )
    assert hs.configure_email(env, force=True) == hs.EXIT_OK
    assert smtp.steps[0] == ("connect", "mail.example.org", 2525)
    assert env.get("SMTP_USERNAME") == "pat@example.org"
    assert env.get("SMTP_PASSWORD") == "s3cret$x"


def test_a_provider_that_only_offers_port_465_can_be_used(env, typed, smtp):
    typed(["pat@example.org", "mail.example.org", "465", "", ""], ["s3cret"])
    assert hs.configure_email(env, force=True) == hs.EXIT_OK
    assert smtp.steps == [
        ("connect encrypted", "mail.example.org", 465),
        ("login", "pat@example.org", "s3cret"),
    ]
    assert len(smtp.sent) == 1 and env.get("SMTP_PORT") == "465"


def test_declining_changes_nothing(env, typed):
    typed(["n"])
    before = env.path.read_text()
    assert hs.configure_email(env, force=False) == hs.EXIT_OK
    assert env.path.read_text() == before


def test_email_is_not_offered_where_it_would_stop_the_api_starting(env, typed, capsys):
    env.update({"INTERNAL_API_KEY": "short"})
    typed()  # any prompt would raise StopIteration
    assert hs.configure_email(env, force=False) == hs.EXIT_OK
    assert "cannot be turned on yet" in capsys.readouterr().out


def test_enabled_but_incomplete_email_is_reported(env, capsys):
    env.update({"SMTP_ENABLED": "true"})
    assert hs.configure_email(env, force=False) == hs.EXIT_OK
    assert "SMTP_PASSWORD" in capsys.readouterr().out


def test_no_terminal_never_blocks_a_deploy(env, monkeypatch):
    monkeypatch.setattr(hs, "interactive", lambda: False)
    assert hs.configure_email(env, force=False) == hs.EXIT_OK
    assert hs.configure_email(env, force=True) == hs.EXIT_FAILED


def test_an_adult_outside_the_family_is_asked_for(env, typed):
    env.update({"SMTP_ENABLED": "true", "ADMIN_EMAIL": "pat@gmail.com"})
    typed(["Pat@gmail.com", "nurse", "nurse@school.org", "Nurse@school.org"])
    assert hs.configure_contact(env, force=False) == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == "nurse@school.org"

    typed()  # asked once: another prompt would raise StopIteration
    assert hs.configure_contact(env, force=False) == hs.EXIT_OK
    typed([""])
    assert hs.configure_contact(env, force=True) == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == "nurse@school.org"


@pytest.mark.parametrize("own", ["pat@gmail.com", "P.a.t+kids@GoogleMail.com"])
def test_another_spelling_of_the_owners_address_is_refused(env, typed, own):
    env.update({"SMTP_ENABLED": "true", "ADMIN_EMAIL": "pat@gmail.com"})
    typed([own, ""])
    assert hs.configure_contact(env, force=True) == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == ""


def _docker(monkeypatch, inspect, check):
    """Stand in for docker. ``check`` maps what is typed to an exit code."""
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if "inspect" in command:
            # Alone, "docker inspect" also finds an image that has the container's name.
            assert tuple(command[1:3]) == ("container", "inspect")
            code = inspect
        else:
            code = check(kwargs["input"].strip())
        if isinstance(code, Exception):
            raise code
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(hs.subprocess, "run", run)
    return commands


def test_a_parent_with_an_account_is_refused(env, typed, monkeypatch, capsys):
    env.update({"SMTP_ENABLED": "true"})
    answers = {"": 5, "dad@example.org": 4, "nurse@school.org": 0}
    commands = _docker(monkeypatch, 0, answers.__getitem__)
    typed(["dad@example.org", "nurse@school.org", "nurse@school.org"])
    assert hs.configure_contact(env, force=True, container="api") == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == "nurse@school.org"
    assert "has an account here" in capsys.readouterr().out
    # The address is not in the list of processes that others on the computer can see.
    assert len(commands) == 4 and "@" not in str(commands)


def test_a_first_install_without_accounts_is_not_stopped(env, typed, monkeypatch):
    env.update({"SMTP_ENABLED": "true"})
    _docker(monkeypatch, 1, lambda _typed: 1)
    typed(["nurse@school.org"] * 2)
    assert hs.configure_contact(env, force=False, container="api") == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == "nurse@school.org"


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize(
    "failure", [1, 2, 126, FileNotFoundError(), subprocess.TimeoutExpired("docker", 1)]
)
def test_nobody_is_named_while_the_accounts_cannot_be_checked(
    env, typed, monkeypatch, capsys, failure, force
):
    """The image left the check out once, and setup saved a parent's own address."""
    env.update({"SMTP_ENABLED": "true"})
    _docker(monkeypatch, 0, lambda _typed: failure)
    typed()  # no question: a prompt would raise StopIteration
    expected = hs.EXIT_FAILED if force else hs.EXIT_OK
    assert hs.configure_contact(env, force=force, container="api") == expected
    assert env.get("SAFETY_CONTACT_EMAIL") == ""
    assert "--setup-safety-contact" in capsys.readouterr().out


def test_an_address_whose_check_fails_is_not_saved(env, typed, monkeypatch, capsys):
    env.update({"SMTP_ENABLED": "true"})
    _docker(monkeypatch, 0, lambda address: 1 if address else 5)
    typed(["nurse@school.org", ""])
    assert hs.configure_contact(env, force=True, container="api") == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == ""
    assert "not saved" in capsys.readouterr().out


@pytest.mark.parametrize(
    "code, says",
    [
        (0, ""),
        (4, "HAS AN ACCOUNT HERE"),
        (6, "HAS NOT CONFIRMED YET"),
        (8, "A MAILBOX THAT A PARENT READS"),
        (1, "COULD NOT BE CHECKED"),
    ],
)
def test_status_says_when_the_named_adult_is_no_good(tmp_path, code, says):
    root = Path(__file__).resolve().parents[1]
    script = (root / "deploy.sh").read_text()
    start = script.index("contact_check() {")
    functions = script[start : script.index("# --- Port availability check")]
    docker = tmp_path / "docker"
    docker.write_text(f"#!/bin/sh\nexit {code}\n")
    docker.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", f'_bold() {{ echo "$1"; }}\n_yellow() {{ echo "$1"; }}\n{functions}\ncontact_check'],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )  # fmt: skip
    assert result.stderr == ""
    assert (says in result.stdout) if says else result.stdout == ""


@pytest.mark.parametrize("own, warned", [("P.at@gmail.com", True), ("mom@x.org", False)])
def test_a_sender_that_the_parent_reads_is_pointed_out(env, typed, capsys, own, warned):
    env.update(
        {"SMTP_ENABLED": "true", "SMTP_FROM_EMAIL": "pat@gmail.com", "ADMIN_EMAIL": own}
    )
    typed([""])
    assert hs.configure_contact(env, force=True) == hs.EXIT_OK
    assert ("which is your own address" in capsys.readouterr().out) is warned


def test_naming_somebody_says_that_a_code_comes(env, typed, capsys):
    env.update({"SMTP_ENABLED": "true"})
    typed(["nurse@school.org"] * 2)
    assert hs.configure_contact(env, force=True) == hs.EXIT_OK
    assert "--confirm-safety-contact" in capsys.readouterr().out


def test_the_code_is_typed_until_it_is_right(typed, monkeypatch, capsys):
    answers = {"": 6, "ABCD-2345": 7, "WXYZ-6789": 0}
    commands = _docker(monkeypatch, 0, answers.__getitem__)
    typed(["ABCD-2345", "WXYZ-6789"])
    assert hs.confirm_contact("api") == hs.EXIT_OK
    assert "not the code" in capsys.readouterr().out
    # Others on the computer can see the list of processes. The API keeps the state as
    # its own user, so a file it writes stays readable for it.
    assert "WXYZ" not in str(commands)
    assert ["exec", "-i", "-u", "snflwr", "api"] == list(commands[-1][1:6])


def test_giving_up_on_the_code_confirms_nothing(typed, monkeypatch):
    _docker(monkeypatch, 0, {"": 6}.__getitem__)
    typed([""])
    assert hs.confirm_contact("api") == hs.EXIT_FAILED


@pytest.mark.parametrize(
    "code, result, says",
    [
        (0, hs.EXIT_OK, "confirmed already"),
        (4, hs.EXIT_FAILED, "has an account here"),
        (5, hs.EXIT_FAILED, "Nobody is named"),
        (1, hs.EXIT_FAILED, "has to be running"),
    ],
)
def test_no_code_is_asked_for_when_there_is_nothing_to_confirm(
    typed, monkeypatch, capsys, code, result, says
):
    _docker(monkeypatch, 0, lambda _typed: code)
    typed()  # no question: a prompt would raise StopIteration
    assert hs.confirm_contact("api") == result
    assert says in capsys.readouterr().out


def test_confirming_needs_a_terminal(monkeypatch, capsys):
    monkeypatch.setattr(hs, "interactive", lambda: False)
    assert hs.main(["confirm-contact"]) == hs.EXIT_FAILED
    assert "terminal" in capsys.readouterr().out


def test_both_copies_agree_on_what_one_mailbox_is():
    from safety.safety_contact import same_mailbox

    for address in (
        "A.b+c@Gmail.com",
        "A.b+c@school.org",
        " x@y.org. ",
        "",
        "nonsense",
    ):
        assert hs.same_mailbox(address) == same_mailbox(address)


@pytest.mark.parametrize("second", ["nurse@school.org", ""])
def test_a_typing_mistake_in_the_outside_adults_address_is_noticed(
    env, typed, capsys, second
):
    env.update({"SMTP_ENABLED": "true"})
    typed(["nurse@shcool.org", second, "nurse@school.org", "nurse@school.org"])
    assert hs.configure_contact(env, force=False) == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == "nurse@school.org"
    assert "not the same" in capsys.readouterr().out

    typed(["nurse@shcool.org", second, ""])  # and it is still possible to give up
    assert hs.configure_contact(env, force=True) == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == "nurse@school.org"


def test_skipping_the_outside_adult_says_what_it_means(env, typed, capsys):
    env.update({"SMTP_ENABLED": "true"})
    typed([""])
    assert hs.configure_contact(env, force=False) == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == ""
    assert "no adult will hear" in capsys.readouterr().out


def test_the_outside_adult_needs_email_and_a_terminal(env, typed, monkeypatch):
    typed()
    assert hs.configure_contact(env, force=False) == hs.EXIT_OK
    assert hs.configure_contact(env, force=True) == hs.EXIT_FAILED
    env.update({"SMTP_ENABLED": "true"})
    monkeypatch.setattr(hs, "interactive", lambda: False)
    assert hs.configure_contact(env, force=False) == hs.EXIT_OK
    assert hs.configure_contact(env, force=True) == hs.EXIT_FAILED


def test_ctrl_c_at_the_owner_prompt_keeps_the_network_out(monkeypatch):
    def interrupt(*_, **__):
        raise KeyboardInterrupt

    monkeypatch.setattr(hs, "ensure_owner", interrupt)
    args = ["owner", "--webui-url", "http://x", "--api-url", "http://x"]
    assert hs.main(args) == hs.EXIT_NEEDS_OWNER


def test_strict_mode_blocker_matches_what_config_enforces():
    """The guard is only useful while config.py still enforces these checks."""
    config = (Path(__file__).resolve().parents[1] / "config.py").read_text()
    assert 'or "localhost" not in self.BASE_URL' in config
    assert "or self.SMTP_ENABLED" in config
    assert "len(internal_key) < 32" in config


# --- chat database key -------------------------------------------------------


def _chat_key(env):
    assert hs.main(["chat-key", "--env-file", str(env.path)]) == 0
    return env.get("CHAT_DB_ENCRYPTION_KEY")


def test_chat_key_is_added_once_and_never_replaced(env, capsys):
    key = _chat_key(env)
    assert hs.re.fullmatch(r"[0-9a-f]{64}", key) and key != KEY
    assert key not in capsys.readouterr().out
    env.update({"DB_ENCRYPTION_KEY": "changed"})
    assert _chat_key(env) == key


def test_an_env_file_saved_before_the_chat_key_existed_still_opens_chats(env):
    saved = env.path.read_text()
    key = _chat_key(env)
    env.path.write_text(saved)
    assert _chat_key(env) == key


def test_chat_key_without_a_database_key_is_random(env):
    env.update({"DB_ENCRYPTION_KEY": ""})
    first = _chat_key(env)
    env.update({"CHAT_DB_ENCRYPTION_KEY": ""})
    assert _chat_key(env) != first and len(first) == 64


# --- notes editor ------------------------------------------------------------


def _notes_login(env):
    assert hs.main(["notes-key", "--env-file", str(env.path)]) == 0
    return env.get("VAULT_AUTH_USER")


def test_the_notes_editor_gets_a_password_once(env, capsys):
    env.path.write_text(env.path.read_text() + "VAULT_AUTH_USER=\n")
    login = _notes_login(env)
    assert hs.re.fullmatch(r"parent:([a-z2-9]{4}-){3}[a-z2-9]{4}", login)
    said = capsys.readouterr().out
    assert "VAULT_AUTH_USER" in said and login.split(":")[1] not in said
    assert _notes_login(env) == login
    assert env.path.read_text().count("VAULT_AUTH_USER") == 1


def test_two_homes_get_different_passwords_for_the_notes_editor(env):
    first = _notes_login(env)
    env.update({"VAULT_AUTH_USER": ""})
    assert _notes_login(env) != first


@pytest.mark.parametrize("login", ["ana:my own words", "ana"])
def test_a_sign_in_that_somebody_chose_stays(env, capsys, login):
    env.update({"VAULT_AUTH_USER": login})
    assert _notes_login(env) == login
    assert ("has to be name:password" in capsys.readouterr().out) == (":" not in login)


def test_deploy_makes_the_password_before_anything_starts_and_says_where_it_is():
    script = (Path(__file__).resolve().parents[1] / "deploy.sh").read_text()
    made = script.index('home_setup.py" notes-key')
    assert made < script.index("# Export env vars for compose")
    assert "Name and password: VAULT_AUTH_USER in" in script[made:]


# --- without containers (start_snflwr) ----------------------------------------


def test_without_a_container_the_address_is_checked_right_here(
    env, typed, monkeypatch, capsys
):
    env.update({"SMTP_ENABLED": "true"})
    monkeypatch.setattr(hs, "COMMAND", "./start_snflwr.sh")
    answers = {"": 5, "nurse@school.org": 0}
    commands = _docker(monkeypatch, 1, answers.__getitem__)
    typed(["nurse@school.org"] * 2)
    assert hs.configure_contact(env, force=True, container="") == hs.EXIT_OK
    assert env.get("SAFETY_CONTACT_EMAIL") == "nurse@school.org"
    assert {command[:2] for command in commands} == {(hs.sys.executable, hs._CHECK)}
    assert "@" not in str(commands)
    assert "./start_snflwr.sh --confirm-safety-contact" in capsys.readouterr().out


def test_the_owner_step_promises_no_block_that_is_not_there(monkeypatch, capsys):
    monkeypatch.setattr(hs, "interactive", lambda: True)
    monkeypatch.setattr(hs, "_call", lambda *_: {"onboarding": True})
    monkeypatch.setattr(hs, "_ask", lambda *_: (_ for _ in ()).throw(EOFError))
    for options, promised in ((["--no-gateway"], False), ([], True)):
        args = ["owner", "--webui-url", "http://x", "--api-url", "http://x", *options]
        assert hs.main(args) == hs.EXIT_NEEDS_OWNER
        said = capsys.readouterr().out
        assert ("Other devices stay blocked" in said) is promised
        assert ("whoever on your network makes it" in said) is not promised


SETUP_STEPS = ("--setup-email", "--setup-safety-contact", "--confirm-safety-contact")


@pytest.mark.parametrize(
    "name", ["start_snflwr.sh", "start_snflwr.ps1", "START_SNFLWR.bat"]
)
def test_each_start_script_has_the_steps_of_deploy_sh(name):
    raw = (Path(__file__).resolve().parents[1] / name).read_bytes()
    text = raw.decode("ascii" if name != "start_snflwr.sh" else "utf-8")
    deploy = (Path(__file__).resolve().parents[1] / "deploy.sh").read_text("utf-8")
    for step in SETUP_STEPS:
        assert step in text and step in deploy
    assert "SNFLWR_SETUP_COMMAND" in text
    if name.endswith(".bat"):  # start_snflwr.ps1 does the work
        assert raw.count(b"\n") == raw.count(b"\r\n")
        return
    assert "--no-gateway" in text
    # The accounts are on this computer, so no container is asked for them.
    assert text.count("--api-container") == 3
