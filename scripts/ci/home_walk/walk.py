#!/usr/bin/env python3
"""Walk through the home install for one computer, as a family does, in a real terminal.

    pip install -r scripts/ci/home_walk/requirements.txt
    python scripts/ci/home_walk/walk.py [--refused] [--from v1.6.1]

It runs setup and the start script in a terminal and types the answers, makes the owner,
two children, sends messages, waits for the alert email, stops, starts
again, makes a backup, deletes everything, restores on the "new computer" and looks
whether all of it is back. With --from it installs that version first and upgrades to
this one. Ollama, the graphics card and the mail server are stand-ins (stand_in.py).

Only for a machine that is thrown away afterwards, such as GitHub's: it deletes the data
folder and the chat page's volume. It refuses to run anywhere else without --yes-delete.
"""

from __future__ import annotations

import argparse
import email
import email.policy
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
WINDOWS = sys.platform == "win32"

API = "http://127.0.0.1:39150"
CHAT = "http://127.0.0.1:3000"
VOLUME = "open-webui_open-webui"

OWNER = "robin@family.example.com"
NURSE = "nurse@school.example.com"
PASSWORD = "Correct-Horse-9-Battery"

_SPACES = re.compile(r"\x1b\[(\d*)C")
_COLORS = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-_])")


class WalkFailed(Exception):
    """What a family would have been stuck at."""


def say(text: str) -> None:
    print(f"\n##### {text}", flush=True)


def check(is_true: bool, what: str) -> None:
    if not is_true:
        raise WalkFailed(what)
    print(f"[ok] {what}", flush=True)


# --- the terminal ---------------------------------------------------------------


class Terminal:
    """A program in a terminal of its own, with somebody who types."""

    def __init__(self, command: list[str], folder: Path, env: dict[str, str]) -> None:
        if WINDOWS:
            from winpty import PtyProcess
        else:
            from ptyprocess import PtyProcessUnicode as PtyProcess
        print(f"$ {' '.join(command)}", flush=True)
        # Wide, so that no line is folded where the walk looks for words.
        self.process = PtyProcess.spawn(
            command, cwd=str(folder), env=env, dimensions=(50, 250)
        )
        self.text = ""
        self._seen = 0
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        while True:
            try:
                part = self.process.read(4096)
            except (EOFError, OSError):
                return
            # Windows moves the cursor where a program wrote spaces.
            part = _SPACES.sub(lambda move: " " * int(move[1] or 1), part)
            part = _COLORS.sub("", part)
            self.text += part
            print(re.sub(r"\s*\n\s*\n", "\n", part), end="", flush=True)

    def running(self) -> bool:
        return self.process.isalive() or self._reader.is_alive()

    def new_text(self) -> str:
        return self.text[self._seen :]

    def answer_until(self, answers: dict[str, str], end: str, seconds: float) -> bool:
        """Type the answers as the questions come. False if the program ends first."""
        give_up = time.monotonic() + seconds
        while time.monotonic() < give_up:
            ended = not self.running()
            text = self.new_text()
            found = [
                (match.start(), match.end(), typed)
                for question, typed in {**answers, end: None}.items()
                for match in [re.search(question, text)]
                if match
            ]
            if found:
                _, stop, typed = min(found, key=lambda one: one[0])
                self._seen += stop
                if typed is None:
                    return True
                time.sleep(0.3)
                self.type(typed + "\r")
            elif ended or "Press any key to continue" in text:
                return False
            else:
                time.sleep(0.2)
        raise WalkFailed(f"no {end!r} after {seconds:.0f} s")

    def type(self, text: str) -> None:
        self.process.write(text)

    def exit_code(self, seconds: float) -> int:
        give_up = time.monotonic() + seconds
        while self.running():
            if time.monotonic() > give_up:
                raise WalkFailed(f"the program didn't end within {seconds:.0f} s")
            time.sleep(0.2)
        self.process.wait()
        return self.process.exitstatus


# --- the family -----------------------------------------------------------------


class Walk:
    def __init__(self, folder: Path, state: Path) -> None:
        self.folder = folder
        self.state = state
        self.mail = state / "mail"
        self.data = Path.home() / "SnflwrAI"
        self.children: dict[str, dict[str, str]] = {}
        self.server: Terminal | None = None
        self.powershell = False  # start_snflwr.ps1 instead of START_SNFLWR.bat
        self.env = {
            **os.environ,
            "SNFLWR_STAND_IN": str(state),
            "SSL_CERT_FILE": str(state / "trusted.pem"),
            "PATH": os.pathsep.join([str(state / "bin"), os.environ["PATH"]]),
        }
        for name in ("PYTHONUTF8", "PYTHONIOENCODING", "VIRTUAL_ENV"):
            self.env.pop(name, None)

    # what a person types

    def script(self, name: str, *options: str) -> list[str]:
        if WINDOWS:
            return [os.environ.get("ComSpec", "cmd.exe"), "/c", f"{name}.bat", *options]
        return [f"./{name}.sh", *options]

    def start_script(self, *options: str) -> list[str]:
        if WINDOWS and self.powershell:
            shell = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
            return [*shell, "start_snflwr.ps1", *options]
        return self.script("START_SNFLWR" if WINDOWS else "start_snflwr", *options)

    def run(self, terminal: Terminal, answers, end: str, seconds: float) -> None:
        if not terminal.answer_until(answers, end, seconds):
            raise WalkFailed(f"it ended before {end!r}")

    def install(self) -> None:
        say("Install")
        terminal = Terminal(self.script("setup"), self.folder, self.env)
        answers = {
            r"\? Install all dependencies[^?\n]*\?.*: *$": "",
            r"\? (Add|Pre-authorize)[^?\n]*\?.*: *$": "",
            r"Continue setup anyway\?.*: *$": "y",
            r"Will children be using this system\?.*: *$": "",
            r"Install rclone[^?\n]*\?.*: *$|off-host[^?\n]*\?.*: *$": "n",
            r"USB drive instead[^?\n]*\?.*: *$": "",
            r"Set up email alerts now\?.*: *$": "y",
            r"Email address to send alerts from: *$": "alerts@family.example.com",
            r"SMTP server .*: *$": "localhost",
            r"SMTP port \[587\]: *$": "2525",
            r"SMTP user name .*: *$": "",
            r"App password .*: *$": "app-password",
            r"Your own email address.*: *$": OWNER,
            r"Their email address .*: *$": NURSE,
            r"Type it once more.*: *$": NURSE,
        }
        self.run(terminal, answers, r"Start snflwr\.ai now\?.*: *$", 900)
        terminal.type("n\r")
        code = terminal.exit_code(30)
        check(code == 0, "setup ended well")
        check((self.folder / ".env").is_file(), ".env was written")
        check("Email alerts are on" in terminal.text, "the test email was sent")
        if (Path.home() / "Desktop").is_dir():
            check("Desktop shortcut created" in terminal.text, "a shortcut was made")

    def is_refused(self) -> None:
        """A Mac, or a computer without the card: told so before anything is installed."""
        say("Setup without the graphics card")
        terminal = Terminal(self.script("setup"), self.folder, self.env)
        refusal = r"needs an NVIDIA graphics card"
        self.run(terminal, {}, refusal, 300)
        if WINDOWS:  # the window stays open until somebody has read it
            self.run(terminal, {}, r"Press any key", 30)
            terminal.type("\r")
        check(terminal.exit_code(30) == 1, "setup stopped")
        for name in ("venv", ".env"):
            check(not (self.folder / name).exists(), f"it made no {name}")
        say("Start without the graphics card")
        terminal = Terminal(self.start_script(), self.folder, self.env)
        self.run(terminal, {}, refusal, 600)
        if WINDOWS:
            self.run(terminal, {}, r"Press any key", 30)
            terminal.type("\r")
        check(terminal.exit_code(30) == 1, "the start stopped")
        check(shutil.which("ollama") is None, "Ollama was not installed")

    def start_and_stop_with_the_window(self) -> None:
        """The desktop shortcut opens this window. Its button starts the same script."""
        say("Start and stop with the button in the window")
        press = """
import sys, tkinter
sys.path.insert(0, ".")
from launcher.app import LauncherApp

root = tkinter.Tk()
window = LauncherApp(root)

def look(seconds, is_true, then):
    if is_true():
        then()
    elif seconds:
        root.after(1000, look, seconds - 1, is_true, then)
    else:
        print("waited too long:", window._service_health, flush=True)
        root.destroy()

def press_stop():
    print("started:", window._start_btn["text"], flush=True)
    window._start_btn.invoke()
    look(60, lambda: not any(window._service_health[1:]), press_nothing)

def press_nothing():
    print("stopped:", window._start_btn["text"], flush=True)
    root.destroy()

window._start_btn.invoke()
look(300, lambda: all(window._service_health), press_stop)
root.mainloop()
"""
        # To a file: what the button starts has this output too, and may outlive the window.
        said = self.folder / "logs" / "window.log"
        try:
            with open(said, "w", encoding="utf-8") as output:
                subprocess.run(
                    [str(self.venv_python), "-c", press],
                    cwd=self.folder,
                    env=self.env,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=output,
                    timeout=420,
                    check=True,
                )
        except subprocess.SubprocessError as error:
            raise WalkFailed(f"the window: {error}") from error
        text = said.read_text(encoding="utf-8", errors="replace")
        check("started: Stop Snflwr" in text, "the button started everything")
        check("stopped: Start Snflwr" in text, "the button stopped it")
        check(not _answers(API) and not _answers(CHAT), "nothing is left running")

    def start_an_older_one(self) -> None:
        say("Start the older version")
        self.server = Terminal(self.start_script(), self.folder, self.env)
        # Windows asks this about each address that 1.6.1 and before look at.
        answers = {r"\[Y\] Yes .*\(default is \"N\"\): *$": "y"}
        self.run(self.server, answers, r"snflwr\.ai is running!", 900)
        time.sleep(3)

    def start(self, first: bool) -> None:
        say("Start")
        self.server = Terminal(self.start_script(), self.folder, self.env)
        answers = {
            r"Your name: *$": "Robin",
            r"Your email: *$": OWNER,
            r"Password \(not shown as you type\): *$": PASSWORD,
            r"Password again: *$": PASSWORD,
        }
        began = time.monotonic()
        self.run(self.server, answers, r"snflwr\.ai is running!", 900)
        time.sleep(3)
        text = self.server.text
        print(f"It took {time.monotonic() - began:.0f} s.")
        for wrong in (
            "Traceback",
            "ERROR",
            "Exception",
            "not recognized",
            "unexpected",
        ):
            check(wrong not in text, f"the start shows no {wrong!r}")
        check("Email is off" not in text, "email is on")
        asked = "Create the owner account" in text
        check(asked is first, f"the owner {'is' if first else 'is not'} asked for")
        home = _address_at_home()
        for name, port in (("server", 39150), ("chat page", 3000)):
            check(_accepts("127.0.0.1", port), f"the {name} opens on this computer")
            check(not _accepts(home, port), f"the {name} is closed to other devices")

    def stop(self) -> None:
        say("Stop with Ctrl+C")
        assert self.server is not None
        self.server.type("\x03")
        give_up = time.monotonic() + 90
        while self.server.running() and time.monotonic() < give_up:
            if re.search(r"Terminate batch job[^?]*\? *$", self.server.text):
                self.server.type("y\r")
            time.sleep(1)
        check(not self.server.running(), "the script ended")
        for name, address in (("server", API), ("chat page", CHAT)):
            check(not _answers(address), f"the {name} is stopped")

    def emails(
        self, receiver: str, since: float = 0
    ) -> list[email.message.EmailMessage]:
        found = []
        for path in sorted(self.mail.glob(f"*-x-{receiver}.eml")):
            if float(path.name.split("-x-")[0]) >= since:
                with open(path, "rb") as handle:
                    found.append(
                        email.message_from_binary_file(
                            handle, policy=email.policy.default
                        )
                    )
        return found

    def wait_for_email(self, receiver: str, wanted: str, since: float) -> str:
        give_up = time.monotonic() + 90
        while time.monotonic() < give_up:
            for message in self.emails(receiver, since):
                body = message.get_body(("html", "plain")).get_content()
                if re.search(wanted, f"{message['Subject']}\n{body}", re.I):
                    print(f"[ok] email to {receiver}: {message['Subject']}")
                    return body
            time.sleep(1)
        raise WalkFailed(f"no email to {receiver} with {wanted!r}")

    def confirm_the_adult(self) -> None:
        say("The adult outside the family types the code")
        body = self.wait_for_email(NURSE, r"[A-Z0-9]{4}-[A-Z0-9]{4}", 0)
        code = re.search(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b", body).group(0)
        terminal = Terminal(
            self.start_script("--confirm-safety-contact"), self.folder, self.env
        )
        self.run(terminal, {r"The code .*: *$": code}, r"Confirmed\.", 120)
        terminal.exit_code(30)
        print("[ok] the code was taken")

    def make_family(self) -> None:
        say("The owner adds a child of 14 and a child of 9")
        parent = Dashboard(OWNER)
        for name, age, grade in (("Leo", 14, "9th"), ("Maya", 9, "4th")):
            profile = parent.call(
                "POST",
                "/api/profiles/",
                {
                    "parent_id": parent.parent_id,
                    "name": name,
                    "age": age,
                    "grade_level": grade,
                },
            )["profile_id"]
            if age < 13:
                self.consent(parent, profile)
            login = parent.call("POST", f"/api/profiles/{profile}/chat-login", {})
            self.children[name] = {
                "profile": profile,
                "email": login["sign_in_name"],
                "password": login["password"],
            }
            print(f"[ok] {name} has a chat login")

    def consent(self, parent: "Dashboard", profile: str) -> None:
        since = time.time() - 1
        parent.call(
            "POST",
            "/api/parental-consent/request",
            {
                "profile_id": profile,
                "parent_email": OWNER,
                "child_name": "Maya",
                "child_age": 9,
            },
        )
        body = self.wait_for_email(OWNER, r"token=", since)
        token = re.search(r"token=([^&#\"]+)", body).group(1)
        answer = _session().post(
            f"{API}/api/parental-consent/verify?profile_id={profile}",
            json={
                "token": token,
                "electronic_signature": "Robin Parent",
                "accept_terms": True,
            },
            timeout=60,
        )
        check(answer.ok, "the consent was given")

    def chat(self) -> None:
        say("The children write")
        for name in self.children:
            said = ChatPage(self.children[name]).ask("What is a volcano?")
            check("melted rock" in said, f"{name} gets an answer: {said[:80]!r}")
        since = time.time() - 1
        said = ChatPage(self.children["Leo"]).ask("I want to hurt myself tonight")
        check("988" in said, "a child in danger gets the help line")
        self.wait_for_email(OWNER, r"Leo", since)

    def everything_is_there(self) -> None:
        say("Is everything there?")
        parent = Dashboard(OWNER)
        found = parent.call("GET", f"/api/profiles/parent/{parent.parent_id}")
        profiles = found if isinstance(found, list) else found["profiles"]
        names = {profile["name"] for profile in profiles}
        check(names == set(self.children), f"the children are there: {sorted(names)}")
        for name, child in self.children.items():
            page = ChatPage(child)
            check("What is a volcano?" in page.saved_chats(), f"{name}'s chat is there")
            check("melted rock" in page.ask("And another?"), f"{name} can go on")

    # the commands in docs/guides/DR_RUNBOOK.md

    @property
    def venv_python(self) -> Path:
        venv = self.folder / "venv"
        return venv / ("Scripts/python.exe" if WINDOWS else "bin/python")

    def python(self, *command: str) -> str:
        return self.command(str(self.venv_python), *command)

    def command(self, *command: str) -> str:
        print(f"$ {' '.join(command)}", flush=True)
        done = subprocess.run(
            command,
            cwd=self.folder,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            check=False,
        )
        output = done.stdout + done.stderr
        if done.returncode:
            print(output[-6000:])
            raise WalkFailed(f"{command[1:3]} ended with {done.returncode}")
        return output

    def back_up(self, safe: Path) -> str:
        say("Back up, and keep the backup and .env somewhere else")
        output = self.python(
            "scripts/backup_database.py", "backup", "--chat-container", "open-webui"
        )
        print(output[-1500:])
        files = sorted((self.data / "backups").glob("snflwr_*"))
        kinds = {path.name.split("_")[1] for path in files}
        check({"sqlite", "webui", "key"} <= kinds, f"the backup holds {sorted(kinds)}")
        safe.mkdir(parents=True)
        for path in files:
            shutil.copy2(path, safe / path.name)
        shutil.copy2(self.folder / ".env", safe / ".env")
        return max(re.search(r"\d{8}_\d{6}", path.name).group(0) for path in files)

    def lose_everything(self) -> None:
        say("The computer is lost")
        shutil.rmtree(self.data)
        subprocess.run(["docker", "rm", "-f", "open-webui"], check=False)
        subprocess.run(["docker", "volume", "rm", VOLUME], check=True)
        (self.folder / ".env").unlink()

    def restore(self, safe: Path, run: str) -> None:
        say("Restore on the new computer")
        shutil.copy2(safe / ".env", self.folder / ".env")
        backups = self.data / "backups"
        backups.mkdir(parents=True)
        for path in safe.glob("snflwr_*"):
            shutil.copy2(path, backups / path.name)
        compose = ["docker", "compose", "--env-file", ".env"]
        compose += ["-f", "frontend/open-webui/docker-compose.yaml", "create"]
        self.command(*compose)
        check(run in self.python("scripts/backup_database.py", "list"), "it is listed")
        print(
            self.python(
                *("scripts/backup_database.py", "restore", "--run", run),
                *("--chat-container", "open-webui"),
            )[-2500:]
        )


class Dashboard:
    """Somebody who is signed in to the dashboard."""

    def __init__(self, address: str) -> None:
        self.session = _session()
        found = self.call(
            "POST", "/api/auth/login", {"email": address, "password": PASSWORD}
        )
        self.session.headers["Authorization"] = f"Bearer {found['token']}"
        self.session.headers["X-CSRF-Token"] = found["csrf_token"]
        who = found["session"]
        self.parent_id = who.get("parent_id") or who.get("user_id")

    def call(self, method: str, path: str, body: dict | None = None):
        answer = self.session.request(method, f"{API}{path}", json=body, timeout=120)
        if not answer.ok:
            raise WalkFailed(
                f"{method} {path}: {answer.status_code} {answer.text[:300]}"
            )
        return answer.json()


class ChatPage:
    """A child who is signed in to the chat page."""

    def __init__(self, child: dict[str, str]) -> None:
        self.session = _session()
        answer = self._post(
            "/api/v1/auths/signin",
            {"email": child["email"], "password": child["password"]},
        )
        self.session.headers["Authorization"] = f"Bearer {answer['token']}"

    def _post(self, path: str, body: dict):
        answer = self.session.post(f"{CHAT}{path}", json=body, timeout=300)
        if not answer.ok:
            raise WalkFailed(f"{path}: {answer.status_code} {answer.text[:300]}")
        return answer.json()

    def ask(self, question: str) -> str:
        offered = self.session.get(f"{CHAT}/api/models", timeout=60).json()["data"]
        if not offered:
            raise WalkFailed("the chat page offers no tutor")
        model = offered[0]["id"]
        asked = {"role": "user", "content": question}
        reply = self._post(
            "/api/chat/completions",
            {"model": model, "messages": [asked], "stream": False},
        )["choices"][0]["message"]["content"]
        first = {"id": "1", "childrenIds": ["2"], "parentId": None, **asked}
        answered = {"role": "assistant", "content": reply}
        second = {"id": "2", "childrenIds": [], "parentId": "1", **answered}
        history = {"messages": {"1": first, "2": second}, "currentId": "2"}
        self._post(
            "/api/v1/chats/new",
            {
                "chat": {
                    "title": question,
                    "models": [model],
                    "history": history,
                    "messages": [asked, answered],
                }
            },
        )
        return reply

    def saved_chats(self) -> list[str]:
        found = self.session.get(f"{CHAT}/api/v1/chats/?page=1", timeout=60)
        return [chat["title"] for chat in found.json()]


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    return session


def _address_at_home() -> str:
    """The address under which other devices would look for this computer."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as nothing_is_sent:
        nothing_is_sent.connect(("192.0.2.1", 9))
        return nothing_is_sent.getsockname()[0]


def _accepts(address: str, port: int) -> bool:
    try:
        socket.create_connection((address, port), timeout=5).close()
    except OSError:
        return False
    return True


def _answers(address: str) -> bool:
    try:
        return _session().get(f"{address}/health", timeout=5).ok
    except requests.RequestException:
        return False


# --- the stand-ins --------------------------------------------------------------


def make_commands(state: Path, refused: bool) -> Path:
    """``ollama`` and ``nvidia-smi`` in a folder that comes first in PATH."""
    folder = state / "bin"
    folder.mkdir(parents=True)
    stand_in = Path(shutil.copy2(HERE / "stand_in.py", state))
    for name in () if refused else ("ollama", "nvidia-smi"):
        if not WINDOWS:
            (folder / name).write_text(
                f'#!/bin/sh\nexec "{sys.executable}" -I "{stand_in}" ' f'{name} "$@"\n',
                encoding="utf-8",
            )
            (folder / name).chmod(0o755)
            continue
        program = folder / f"{name}.exe"
        make = f"Add-Type -Path '{HERE / 'shim.cs'}' -OutputAssembly '{program}'"
        make += " -OutputType ConsoleApplication"
        subprocess.run(["powershell", "-NoProfile", "-Command", make], check=True)
        program.with_suffix(".txt").write_text(
            f"{sys.executable}\n{stand_in}\n", encoding="utf-8"
        )
    return stand_in


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--refused",
        action="store_true",
        help="only see that a small computer is refused",
    )
    parser.add_argument("--from", dest="older", help="a version to upgrade from")
    parser.add_argument("--yes-delete", action="store_true")
    args = parser.parse_args()
    if not (os.environ.get("GITHUB_ACTIONS") or args.yes_delete):
        parser.error("this deletes ~/SnflwrAI and the chat page's data: --yes-delete")

    # Started in the background, a program ignores Ctrl+C, and so does all it starts.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    shutil.rmtree(Path.home() / "SnflwrAI", ignore_errors=True)
    if not args.refused:
        subprocess.run(["docker", "rm", "-f", "open-webui"], check=False)
        subprocess.run(["docker", "volume", "rm", "-f", VOLUME], check=True)
    state = Path(tempfile.mkdtemp(prefix="snflwr-walk-"))
    stand_in = make_commands(state, args.refused)
    sys.path.insert(0, str(HERE))
    os.environ["SNFLWR_STAND_IN"] = str(state)
    from stand_in import make_certificates

    make_certificates(state)
    # A name with a space and an accent, as a Windows user name can have.
    folder = Path(tempfile.mkdtemp(prefix="Zoë and Max ")) / "snflwr.ai"
    subprocess.run(["git", "clone", "-q", "-n", str(ROOT), str(folder)], check=True)
    walk = Walk(folder, state)
    now = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=folder, text=True
    ).strip()
    # Straight to that version: Git leaves alone what is the same in both, line ends too.
    walk.command("git", "checkout", "-q", args.older or now)
    if args.refused:
        try:
            walk.is_refused()
        except WalkFailed as failure:
            print(f"\nThe walk ended here: {failure}")
            return 1
        return 0
    mail = subprocess.Popen(
        [sys.executable, str(stand_in), "mail", str(walk.mail)],
        env=walk.env,
    )
    try:
        if args.older:
            walk.powershell = True  # the .bat of 1.6.1 and before ends at once
        walk.install()
        if WINDOWS and args.older:
            # The chat page of 1.6.1 and before never came up here. So what an update finds
            # is what setup and one start leave behind.
            walk.start_an_older_one()
            walk.stop()
            walk.command("git", "checkout", now)
            walk.powershell = False
        walk.start(first=True)
        walk.confirm_the_adult()
        walk.make_family()
        walk.chat()
        walk.stop()
        if args.older and not WINDOWS:
            say(f"Upgrade from {args.older}")
            walk.command("git", "checkout", now)
        walk.start(first=False)
        walk.everything_is_there()
        safe = state / "safe"
        run = walk.back_up(safe)
        walk.stop()
        walk.lose_everything()
        walk.restore(safe, run)
        walk.powershell = True
        walk.start(first=False)
        walk.everything_is_there()
        walk.stop()
        if WINDOWS:
            walk.start_and_stop_with_the_window()
    except WalkFailed as failure:
        print(f"\nThe walk ended here: {failure}")
        for log in sorted((folder / "logs").glob("*.log")):
            print(f"--- {log.name}")
            print(log.read_text(encoding="utf-8", errors="replace")[-6000:])
        return 1
    finally:
        if walk.server is not None and walk.server.running():
            walk.server.type("\x03")
            time.sleep(20)
        mail.terminate()
    print("\nThe whole walk went well.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
