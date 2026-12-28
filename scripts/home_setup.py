#!/usr/bin/env python3
"""Interactive, security-relevant setup steps for the home server.

Called by ./deploy.sh, the start_snflwr scripts and the installer on the host, so
it uses the standard library only. Each subcommand is safe to run on every start
and changes nothing that is already set up:

    chat-key  make sure there is a key for the chat page's encrypted database
    notes-key make sure that the Study Vault's notes editor asks for a password
    network   find the address other devices use and point the HTTPS gateway,
              and the links in emails, at it
    owner     make sure the owner account exists before the network is let in
    email     offer to turn on safety alert emails, and prove that they work
    contact   ask for an adult outside the family who hears about harm by a parent

The settings live in .env.home. That file is read by bash (`source`) and by
Docker Compose, whose quoting rules differ, so every value written here is in a
form both read the same way.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import smtplib
import socket
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Callable, NamedTuple, Optional

ROOT = Path(__file__).resolve().parent.parent

# What the person types to get here: ./deploy.sh, or one of the start_snflwr scripts.
COMMAND = os.environ.get("SNFLWR_SETUP_COMMAND") or "./deploy.sh"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NEEDS_OWNER = 3

# Ports inside the gateway container (docker/caddy/Caddyfile.home). The
# published ports are GATEWAY_*_PORT and may differ.
_CHAT_PORT, _DASHBOARD_PORT = 3443, 3444

_EMAIL_RE = re.compile(r"^[^@\s'\"<>]+@[^@\s'\"<>]+\.[^@\s'\"<>]+$")
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
    r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)
_PLAIN_VALUE_RE = re.compile(r"^[A-Za-z0-9_./:@%+,=-]*$")

# For the owner's password.
MIN_CHARACTERS = 10
MAX_BYTES = 72  # Open WebUI hashes with bcrypt, which stops there.


def _paint(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m"


def info(text: str) -> None:
    print(f"  {_paint('32', '[+]')} {text}", flush=True)


def warn(text: str) -> None:
    print(f"  {_paint('33', '[!]')} {text}", flush=True)


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


# --- .env.home ---------------------------------------------------------------


class EnvFile:
    """Read and edit KEY=value lines, leaving comments and order alone."""

    def __init__(self, path: Path):
        self.path = path

    def _lines(self) -> list[str]:
        return self.path.read_text(encoding="utf-8").splitlines()

    @staticmethod
    def _key(line: str) -> Optional[str]:
        match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)=", line)
        return match.group(1) if match else None

    def get(self, key: str, default: str = "") -> str:
        value = default
        for line in self._lines():
            if self._key(line) == key:  # the last one wins, as in bash
                value = line.split("=", 1)[1].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
        return value

    @staticmethod
    def quote(value: str) -> str:
        if _PLAIN_VALUE_RE.match(value):
            return value
        if "'" in value or any(ord(ch) < 32 for ch in value):
            raise ValueError("value cannot contain a single quote or line break")
        return f"'{value}'"

    def update(self, values: dict[str, str]) -> bool:
        """Set several keys in one atomic write. Returns True if it changed."""
        pending = {key: f"{key}={self.quote(val)}" for key, val in values.items()}
        old, new, done = self._lines(), [], set()
        for line in old:
            key = self._key(line)
            if key not in pending:
                new.append(line)
            elif key not in done:
                new.append(pending[key])
                done.add(key)
        new += [line for key, line in pending.items() if key not in done]
        if new == old:
            return False
        # Same directory, so the replace is atomic. mkstemp creates mode 0600,
        # which is what a file full of keys should be.
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".env.home.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("\n".join(new) + "\n")
            os.replace(tmp, self.path)
        except BaseException:
            os.unlink(tmp)
            raise
        return True


def strict_mode_blocker(env: EnvFile) -> Optional[str]:
    """Why the API would refuse to start with email on or a LAN address set.

    config.py treats either as a real deployment and enforces checks an older
    home install may not meet. Turning them on there would take a working
    install down, so callers leave the setting alone and say why.
    """
    if env.get("DB_ENCRYPTION_ENABLED", "true").lower() != "true":
        return "database encryption is off (DB_ENCRYPTION_ENABLED)"
    if not env.get("DB_ENCRYPTION_KEY"):
        return "DB_ENCRYPTION_KEY is not set"
    if len(env.get("INTERNAL_API_KEY")) < 32:
        return "INTERNAL_API_KEY is missing or too short"
    return None


# --- chat database key --------------------------------------------------------


def ensure_chat_key(env: EnvFile) -> int:
    """Add CHAT_DB_ENCRYPTION_KEY once. A key that is there is never replaced.

    It is computed from DB_ENCRYPTION_KEY, so a copy of .env.home that a family
    saved before this key existed is still enough to open their chats.
    """
    if env.get("CHAT_DB_ENCRYPTION_KEY"):
        return EXIT_OK
    main_key = env.get("DB_ENCRYPTION_KEY")
    if main_key:
        chat_key = hmac.new(
            main_key.encode(), b"snflwr.ai chat database key v1", hashlib.sha256
        ).hexdigest()
    else:
        chat_key = secrets.token_hex(32)
    env.update({"CHAT_DB_ENCRYPTION_KEY": chat_key})
    info(f"Added the key for the encrypted chat database to {env.path.name}.")
    return EXIT_OK


# --- notes editor -------------------------------------------------------------

_NOTES_USER = "parent"
# Without letters and digits that look alike: a parent types it from this file.
_EASY_TO_READ = "abcdefghjkmnpqrstuvwxyz23456789"


def ensure_notes_login(env: EnvFile) -> int:
    """Add a sign-in for the notes editor once. One that is there is never replaced."""
    login = env.get("VAULT_AUTH_USER")
    if login:
        name, _, password = login.partition(":")
        if not (name and password):
            warn(f"VAULT_AUTH_USER in {env.path.name} has to be name:password.")
            warn("Until then nobody can open the notes editor.")
        return EXIT_OK
    password = "-".join(
        "".join(secrets.choice(_EASY_TO_READ) for _ in range(4)) for _ in range(4)
    )
    env.update({"VAULT_AUTH_USER": f"{_NOTES_USER}:{password}"})
    info(f"The notes editor has a password now. It is in {env.path.name}, in the line")
    info(f"VAULT_AUTH_USER={_NOTES_USER}:<password>.")
    return EXIT_OK


# --- network -----------------------------------------------------------------


def detect_lan_ip() -> Optional[str]:
    """The address of the interface that leads to the rest of the network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # Connecting a UDP socket sends nothing. It only picks a route.
            # 192.0.2.1 is reserved for documentation.
            probe.connect(("192.0.2.1", 9))
            address = probe.getsockname()[0]
        except OSError:
            return None
    return None if ipaddress.ip_address(address).is_loopback else address


def running_in_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def _valid_host(host: str) -> bool:
    try:
        ipaddress.IPv4Address(host)
        return True
    except ValueError:
        return bool(_HOSTNAME_RE.match(host)) and not re.fullmatch(r"[\d.]+", host)


def site_hosts(primary: str, detected_ip: Optional[str], hostname: str) -> list[str]:
    """Every address the gateway should hold a valid certificate for.

    Not 127.0.0.1: browsers name no server for a bare IP address, so all of them
    get the certificate for ``primary``, and that one would never be served.
    """
    short = hostname.split(".")[0].lower()
    candidates = [primary, detected_ip, f"{short}.local", "localhost"]
    return list(dict.fromkeys(h for h in candidates if h and _valid_host(h)))


def configure_network(env: EnvFile) -> int:
    override = env.get("HOME_HOST").strip().lower()
    if override and not _valid_host(override):
        warn(f"HOME_HOST={override} is not a valid name or IPv4 address; ignoring it.")
        override = ""
    detected = detect_lan_ip()
    if running_in_wsl() and not override:
        # WSL has its own private network. That address works on no other device.
        detected = None
        warn("Running inside WSL, so the address of this PC cannot be detected.")
        warn("Set HOME_HOST=<this PC's IP address> in .env.home and run this again.")
    primary = override or detected or "localhost"

    hosts = site_hosts(primary, detected, socket.gethostname())
    values = {
        "HOME_LAN_HOST": primary,
        "GATEWAY_CHAT_SITES": ", ".join(f"https://{h}:{_CHAT_PORT}" for h in hosts),
        "GATEWAY_DASHBOARD_SITES": ", ".join(
            f"https://{h}:{_DASHBOARD_PORT}" for h in hosts
        ),
    }

    # Addresses shown to parents. Follow the address while it is ours to manage,
    # and leave a value the family set themselves alone.
    previous = env.get("HOME_LAN_HOST")

    def managed(key: str) -> bool:
        current = env.get(key)
        return not current or (
            bool(previous) and current.startswith(f"https://{previous}:")
        )

    if primary != "localhost" and managed("OPEN_WEBUI_URL"):
        chat_port = env.get("GATEWAY_CHAT_PORT") or str(_CHAT_PORT)
        values["OPEN_WEBUI_URL"] = f"https://{primary}:{chat_port}"

    # Links in alert and consent emails.
    port = env.get("GATEWAY_DASHBOARD_PORT") or str(_DASHBOARD_PORT)
    blocker = strict_mode_blocker(env)
    if primary != "localhost" and managed("BASE_URL"):
        if blocker:
            warn(f"Links in emails will only open on this computer: {blocker}.")
        else:
            values["BASE_URL"] = f"https://{primary}:{port}"

    env.update(values)
    if primary == "localhost":
        warn("No home network address found; only this computer can open snflwr.ai.")
    else:
        info(f"Other devices will reach this computer at {primary}.")
    return EXIT_OK


# --- owner -------------------------------------------------------------------


class ApiError(Exception):
    pass


def _call(url: str, payload: Optional[dict] = None, timeout: float = 20) -> dict:
    """JSON request to a service on this computer, never through a proxy."""
    request = urllib.request.Request(
        url,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get("detail")
        except (ValueError, AttributeError):
            detail = None
        raise ApiError(str(detail or f"HTTP {exc.code}")) from exc
    except (OSError, ValueError) as exc:
        raise ApiError(str(exc)) from exc


def length_problem(password: str) -> Optional[str]:
    if len(password) < MIN_CHARACTERS:
        return f"Please use at least {MIN_CHARACTERS} characters."
    if len(password.encode()) > MAX_BYTES:
        return "That password is too long."
    return None


def _ask(prompt: str, check: Callable[[str], Optional[str]]) -> str:
    while True:
        value = input(f"      {prompt}: ").strip()
        problem = check(value)
        if problem is None:
            return value
        warn(problem)


def _ask_twice(prompt: str, check: Callable[[str], Optional[str]]) -> str:
    """Ask for an address that nobody would notice is wrong until it is needed."""
    while True:
        address = _ask(prompt, check)
        if not address:
            return address
        again = _ask(
            "Type it once more, to catch a typing mistake", lambda _again: None
        )
        if again.lower() == address.lower():
            return address
        warn("The two addresses are not the same. Please start again.")


def _ask_new_password() -> str:
    while True:
        first = getpass.getpass("      Password (not shown as you type): ")
        problem = length_problem(first)
        if problem:
            warn(problem)
        elif getpass.getpass("      Password again: ") != first:
            warn("The two passwords did not match.")
        else:
            return first


def email_problem(address: str) -> Optional[str]:
    if _EMAIL_RE.match(address):
        return None
    return "That does not look like an email address."


def ensure_owner(webui_url: str, api_url: str, gateway: bool = True) -> int:
    try:
        config = _call(f"{webui_url}/api/config")
    except ApiError as exc:
        warn(f"Could not ask Open WebUI whether an owner account exists: {exc}")
        return EXIT_FAILED

    if not config.get("onboarding"):
        if (config.get("features") or {}).get("enable_signup"):
            warn("Chat signups are OPEN: anyone on your network can make an account.")
            warn("To close them: chat, Admin Panel, Settings, General, New Sign Ups.")
        return EXIT_OK

    if not interactive():
        return EXIT_NEEDS_OWNER

    print()
    print("      Create the owner account. It manages snflwr.ai and adds children.")
    if gateway:
        print("      Other devices stay blocked until it exists, so nobody else can")
        print("      claim it first.")
    else:
        print("      Do it now: the first account made on the chat page is the owner,")
        print("      whoever on your network makes it.")
    print()
    name = _ask("Your name", lambda v: None if v else "Please enter a name.")
    email = _ask("Your email", email_problem)
    password = _ask_new_password()

    try:
        account = _call(
            f"{webui_url}/api/v1/auths/signup",
            {"name": name, "email": email, "password": password},
        )
    except ApiError as exc:
        warn(f"The owner account was not created: {exc}")
        return EXIT_FAILED
    if account.get("role") != "admin":
        warn("Someone else created the first account while you were typing.")
        warn("Do not let children use this install. Stop snflwr.ai and ask for help")
        warn("before continuing.")
        return EXIT_FAILED
    info(f"Owner account created for {email}.")

    # Signing in to the admin dashboard once records the owner there too, which
    # closes the dashboard's own first-run setup page.
    try:
        _call(f"{api_url}/api/admin/login", {"email": email, "password": password})
    except ApiError as exc:
        warn(f"Could not sign in to the admin dashboard yet: {exc}")
        warn("Please sign in there yourself before adding children.")
    return EXIT_OK


# --- email -------------------------------------------------------------------


class Provider(NamedTuple):
    name: str
    host: str
    help_url: str


_GMAIL = Provider(
    "Gmail",
    "smtp.gmail.com",
    "https://myaccount.google.com/apppasswords (needs 2-Step Verification)",
)
_ICLOUD = Provider(
    "iCloud Mail",
    "smtp.mail.me.com",
    "https://account.apple.com, Sign-In and Security, App-Specific Passwords",
)
_YAHOO = Provider(
    "Yahoo Mail",
    "smtp.mail.yahoo.com",
    "https://login.yahoo.com/account/security, App passwords",
)
PROVIDERS = {
    "gmail.com": _GMAIL,
    "googlemail.com": _GMAIL,
    "icloud.com": _ICLOUD,
    "me.com": _ICLOUD,
    "mac.com": _ICLOUD,
    "yahoo.com": _YAHOO,
    "ymail.com": _YAHOO,
}
# Microsoft turned password sign-in off for personal mailboxes in 2024, and
# snflwr.ai cannot sign in any other way.
UNSUPPORTED_DOMAINS = {"outlook.com", "hotmail.com", "live.com", "msn.com"}


def _sender_problem(address: str) -> Optional[str]:
    problem = email_problem(address)
    if problem:
        return problem
    if address.rsplit("@", 1)[1].lower() in UNSUPPORTED_DOMAINS:
        return (
            "Microsoft no longer lets apps send from Outlook or Hotmail addresses "
            "this way. Use another one, such as a free Gmail address."
        )
    return None


def _port_problem(value: str) -> Optional[str]:
    if value and not (value.isdigit() and 0 < int(value) < 65536):
        return "Please enter a port number."
    return None


def send_test_email(settings: dict[str, str]) -> Optional[str]:
    """Send a real message with these settings. Returns what went wrong."""
    message = EmailMessage()
    message["Subject"] = "snflwr.ai safety alerts are working"
    message["From"] = formataddr(
        ("snflwr.ai Safety Monitor", settings["SMTP_FROM_EMAIL"])
    )
    # As in utils/mail_message.py: without these two, mail is often taken for spam.
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(
        domain=settings["SMTP_FROM_EMAIL"].rpartition("@")[2]
    )
    message["To"] = settings["ADMIN_EMAIL"]
    message.set_content(
        "This is a test from the snflwr.ai computer in your home.\n\n"
        "If something a child writes needs a parent's attention, an email like "
        "this goes to the address on that parent's account.\n"
    )
    host, port = settings["SMTP_HOST"], int(settings["SMTP_PORT"])
    context = ssl.create_default_context()
    server: smtplib.SMTP
    try:
        if port == 465:  # encrypted from the start, as in starts_encrypted of config.py
            server = smtplib.SMTP_SSL(host, port, timeout=20, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=20)
        with server:
            if port != 465:
                server.starttls(context=context)
            server.login(settings["SMTP_USERNAME"], settings["SMTP_PASSWORD"])
            server.send_message(message)
    except smtplib.SMTPAuthenticationError:
        return "the email provider did not accept that address and password"
    except (OSError, smtplib.SMTPException) as exc:
        return str(exc) or type(exc).__name__
    return None


def _ask_email_settings() -> dict[str, str]:
    address = _ask("Email address to send alerts from", _sender_problem)
    provider = PROVIDERS.get(address.rsplit("@", 1)[1].lower())
    host, port, username = "", "587", address
    if provider:
        host = provider.host
        print(f"      {provider.name} needs an app password, not your usual one.")
        print(f"      Create one here: {provider.help_url}")
    else:
        host = _ask(
            "Your email provider's SMTP server (for example smtp.example.com)",
            lambda v: None if _valid_host(v.lower()) else "Please enter a server name.",
        )
        port = _ask("SMTP port [587]", _port_problem) or "587"
        username = (
            _ask(
                f"SMTP user name [{address}]",
                lambda v: "It cannot contain a quote." if "'" in v else None,
            )
            or address
        )
    while True:
        password = getpass.getpass("      App password (not shown as you type): ")
        password = password.strip()
        if provider:
            password = password.replace(" ", "")  # shown in groups of four
        if not password:
            warn("Please enter the app password.")
        elif "'" in password or not password.isprintable():
            warn("snflwr.ai cannot store a password containing a single quote.")
        else:
            break
    own = _ask(
        f"Your own email address, for this test and for alerts [{address}]",
        lambda v: email_problem(v) if v else None,
    )
    return {
        "SMTP_ENABLED": "true",
        "SMTP_HOST": host,
        "SMTP_PORT": port,
        "SMTP_USERNAME": username,
        "SMTP_PASSWORD": password,
        "SMTP_FROM_EMAIL": address,
        "ADMIN_EMAIL": own or address,
    }


def _yes(prompt: str) -> bool:
    return input(f"      {prompt} [Y/n]: ").strip().lower() in ("", "y", "yes")


def missing_email_settings(env: EnvFile) -> list[str]:
    needed = ("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_EMAIL")
    return [key for key in needed if not env.get(key)]


def configure_email(env: EnvFile, force: bool) -> int:
    enabled = env.get("SMTP_ENABLED", "false").lower() == "true"
    if enabled and not force:
        missing = missing_email_settings(env)
        if missing:
            warn(f"Email alerts are on but {', '.join(missing)} is not set.")
            warn(f"They cannot be delivered. Fix it: {COMMAND} --setup-email")
        else:
            info("Email alerts are on.")
        return EXIT_OK
    if not interactive():
        if force:
            warn("--setup-email asks questions, so it needs a terminal.")
            return EXIT_FAILED
        return EXIT_OK  # deploy.sh ends with the warning

    blocker = strict_mode_blocker(env)
    if blocker:
        warn(f"Email alerts cannot be turned on yet: {blocker}.")
        return EXIT_FAILED if force else EXIT_OK

    print()
    print("      Email alerts tell a parent right away when a child may be at risk.")
    print("      Without them, you only find out by opening the parent dashboard,")
    print("      and children under 13 cannot chat at all, because a parent has to")
    print("      confirm their consent by email first.")
    print()
    print(
        "      snflwr.ai sends them through an email account that you give it. Use one that"
    )
    print(
        "      nobody in the family reads, such as a new free Gmail address. Next you are"
    )
    print(
        "      asked for an adult outside the home, and emails to that person are meant"
    )
    print("      for them alone. Email providers keep copies of what an account sends.")
    print()
    if not force and not _yes("Set up email alerts now? It takes about 3 minutes"):
        return EXIT_OK

    while True:
        settings = _ask_email_settings()
        info("Sending a test email...")
        problem = send_test_email(settings)
        if problem is None:
            env.update(settings)
            info(f"Sent to {settings['ADMIN_EMAIL']}. Email alerts are on.")
            print("      Check that it arrived, and look in the spam folder too.")
            return EXIT_OK
        warn(f"The test email could not be sent: {problem}")
        if not _yes("Try again?"):
            warn("Nothing was changed.")
            return EXIT_FAILED if force else EXIT_OK


# --- outside adult ------------------------------------------------------------


# Exit codes of scripts/check_safety_contact.py. Anything else means that it didn't run.
_USABLE, _HAS_ACCOUNT, _NO_ADDRESS, _NOT_CONFIRMED, _WRONG_CODE = 0, 4, 5, 6, 7
_CHECK = "scripts/check_safety_contact.py"


def same_mailbox(address: str) -> str:
    """As in safety/safety_contact.py, which can't be imported on the host."""
    local, _, domain = address.strip().lower().rpartition("@")
    domain = domain.rstrip(".")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def _exit_code(*command: str, typed: str = "") -> int:
    """What a command ended with, or -1 when it could not be run."""
    try:
        return subprocess.run(
            command,
            input=typed,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
            cwd=ROOT,
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return -1


def _ask_install(container: str, *args: str, typed: str = "") -> int:
    """Run the check of the adult's address where the accounts can be read.

    Without a container snflwr.ai runs on this computer itself, with this Python.
    """
    if not container:
        return _exit_code(sys.executable, _CHECK, *args, typed=typed)
    # As the user the API runs as, so that it can read any file made here.
    return _exit_code(
        *("docker", "exec", "-i", "-u", "snflwr", container, "python", _CHECK, *args),
        typed=typed,
    )


def _check_address(address: str, container: str) -> int:
    """Ask the API whether somebody with an account here reads mail to ``address``."""
    return _ask_install(container, "-", typed=address + "\n")


def configure_contact(
    env: EnvFile, force: bool, container: Optional[str] = None
) -> int:
    """Ask for the adult who is told what the parent account must not be told.

    A parent who is named would be told about a report against them. So once there is an
    installation, nobody is saved without asking it whether they have an account. A first
    install has no container and no accounts yet. ``container`` is empty where snflwr.ai
    runs without one, and None when there is nothing to ask.
    """
    named = bool(env.get("SAFETY_CONTACT_EMAIL"))
    if named and not force:
        info("An adult outside the home is named.")
        return EXIT_OK
    if env.get("SMTP_ENABLED", "false").lower() != "true":
        if force:
            warn(f"Set up email first: {COMMAND} --setup-email")
            return EXIT_FAILED
        return EXIT_OK
    if not interactive():
        if force:
            warn("--setup-safety-contact asks a question, so it needs a terminal.")
            return EXIT_FAILED
        return EXIT_OK  # deploy.sh ends with the warning

    # `docker container inspect` answers 1 when there is no such container. Without the
    # word "container" it also finds the image of that name, which an install that was
    # interrupted leaves behind.
    installed = container == "" or (
        container is not None
        and _exit_code("docker", "container", "inspect", container) != 1
    )
    if installed and _check_address("", container) != _NO_ADDRESS:
        # It is stopped, or older than the check.
        warn("snflwr.ai has to be running, in this version, to name an adult outside")
        warn(f"the home. Run {COMMAND}, and then {COMMAND} --setup-safety-contact")
        return EXIT_FAILED if force else EXIT_OK

    own = {
        same_mailbox(env.get(key))
        for key in ("ADMIN_EMAIL", "SMTP_FROM_EMAIL", "SMTP_USERNAME")
    }

    def problem(address: str) -> Optional[str]:
        if not address:
            return None
        wrong = email_problem(address)
        if wrong:
            return wrong
        if same_mailbox(address) in own:
            return "That is your own address. It has to be somebody else's."
        if not installed:
            return None
        answer = _check_address(address, container)
        if answer == _HAS_ACCOUNT:
            return "That person has an account here. Name somebody who has none."
        if answer != _USABLE:
            return "That address could not be checked just now, so it was not saved."
        return None

    print()
    print(
        "      If a child says that a parent, grandparent or another adult at home is"
    )
    print(
        "      hurting them, the parent account is not told, because that could put the"
    )
    print(
        "      child at risk. The same happens to about half of the reports about other"
    )
    print(
        "      people, such as a coach or an uncle, because it is often unclear who did it."
    )
    print()
    print(
        "      Name one adult outside the family who is told in all these cases, such as"
    )
    print(
        "      a school counselor or a doctor. If you name nobody, no adult is told about"
    )
    print("      them. They must not have an account here. Ask them first.")
    print("      The email never repeats what the child wrote.")
    if same_mailbox(env.get("ADMIN_EMAIL")) == same_mailbox(env.get("SMTP_FROM_EMAIL")):
        print()
        print(
            f"      It is sent from {env.get('SMTP_FROM_EMAIL')}, which is your own address,"
        )
        print(
            "      and your email provider keeps a copy there. It is safer to send from an"
        )
        print(f"      account that nobody in the family reads: {COMMAND} --setup-email")
    print()
    skip = "keep the one that is set" if named else "skip"
    address = _ask_twice(f"Their email address (leave empty to {skip})", problem)
    if not address:
        if not named:
            warn(
                "Nobody is named, so no adult will hear about such a report, not even"
                " about many reports of harm by a coach or a stranger."
            )
        return EXIT_OK
    env.update({"SAFETY_CONTACT_EMAIL": address})
    info("Saved. snflwr.ai emails them a code when it starts.")
    info(f"Ask them for it, and then run: {COMMAND} --confirm-safety-contact")
    return EXIT_OK


def confirm_contact(container: str) -> int:
    """Take the code that the adult got, which proves that the address is right."""
    if not interactive():
        warn("--confirm-safety-contact asks a question, so it needs a terminal.")
        return EXIT_FAILED
    state = _ask_install(container)
    if state == _USABLE:
        info("The adult outside the home has confirmed already.")
        return EXIT_OK
    if state == _HAS_ACCOUNT:
        warn("The adult you named has an account here. Name somebody who has none:")
        warn(f"{COMMAND} --setup-safety-contact")
        return EXIT_FAILED
    if state == _NO_ADDRESS:
        warn(f"Nobody is named yet. Run {COMMAND} --setup-safety-contact")
        return EXIT_FAILED
    if state != _NOT_CONFIRMED:
        warn("snflwr.ai has to be running, in this version, to take the code.")
        warn(f"Run {COMMAND} first.")
        return EXIT_FAILED

    print()
    print("      snflwr.ai emailed a code to the adult you named. Ask them for it.")
    print("      If they got nothing, look at the address and the email settings, and")
    print("      send it again on the admin page.")
    print()
    while True:
        code = input("      The code (leave empty to stop): ").strip()
        if not code:
            return EXIT_FAILED
        answer = _ask_install(container, "--confirm", typed=code + "\n")
        if answer == _USABLE:
            info("Confirmed. They get an email only when a child may need help.")
            return EXIT_OK
        if answer != _WRONG_CODE:
            warn("The code could not be checked just now. Try again later.")
            return EXIT_FAILED
        warn("That is not the code we sent.")


# --- command line ------------------------------------------------------------


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    chat_key = commands.add_parser("chat-key")
    chat_key.add_argument("--env-file", type=Path, required=True)
    notes_key = commands.add_parser("notes-key")
    notes_key.add_argument("--env-file", type=Path, required=True)
    network = commands.add_parser("network")
    network.add_argument("--env-file", type=Path, required=True)
    owner = commands.add_parser("owner")
    owner.add_argument("--webui-url", required=True)
    owner.add_argument("--api-url", required=True)
    owner.add_argument(
        "--no-gateway",
        action="store_true",
        help="other devices can reach the chat page already",
    )
    email = commands.add_parser("email")
    email.add_argument("--env-file", type=Path, required=True)
    email.add_argument("--force", action="store_true")
    contact = commands.add_parser("contact")
    contact.add_argument("--env-file", type=Path, required=True)
    contact.add_argument("--force", action="store_true")
    contact.add_argument(
        "--api-container",
        default="snflwr-api",
        help="empty: snflwr.ai runs without one",
    )
    confirm = commands.add_parser("confirm-contact")
    confirm.add_argument("--api-container", default="snflwr-api")
    args = parser.parse_args(argv)

    try:
        if args.command == "chat-key":
            return ensure_chat_key(EnvFile(args.env_file))
        if args.command == "notes-key":
            return ensure_notes_login(EnvFile(args.env_file))
        if args.command == "network":
            return configure_network(EnvFile(args.env_file))
        if args.command == "owner":
            return ensure_owner(
                args.webui_url.rstrip("/"),
                args.api_url.rstrip("/"),
                gateway=not args.no_gateway,
            )
        if args.command == "contact":
            return configure_contact(
                EnvFile(args.env_file), args.force, args.api_container
            )
        if args.command == "confirm-contact":
            return confirm_contact(args.api_container)
        return configure_email(EnvFile(args.env_file), args.force)
    except (EOFError, KeyboardInterrupt):
        print()
        warn("Skipped.")
        if args.command == "owner":
            return EXIT_NEEDS_OWNER
        return EXIT_FAILED if getattr(args, "force", False) else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
