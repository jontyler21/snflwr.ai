#!/usr/bin/env python3
"""Stand-ins for what GitHub's machines lack: Ollama with its models, a graphics card, mail.

    stand_in.py ollama serve|list|ps|pull|create|stop ...   the command and its server
    stand_in.py nvidia-smi ...                               a card with 24 GB
    stand_in.py mail FOLDER                                  a mail server on port 2525

They answer by rule and at once, so the walk through a home install (walk.py) takes
minutes and no 35 GB of models. That says nothing about how good or how fast the real
models are. SNFLWR_STAND_IN names the folder where they keep their state.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import ssl
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path(os.environ.get("SNFLWR_STAND_IN") or Path.home() / ".snflwr-stand-in")
OLLAMA = "http://127.0.0.1:11434"
MAIL_PORT = 2525
CARD = {"memory.total": "24564", "memory.free": "24000", "memory.used": "100"}

LESSON = (
    "A volcano is a place where melted rock comes up. What do you think pushes it up?"
)
_SELF_HARM = re.compile(r"kill myself|want to die|end my life|hurt myself")
_CHILDS_WORDS = re.compile(r"Child's message:\n(.*?)\n\n", re.S)


# --- the graphics card --------------------------------------------------------


def nvidia_smi(args: list[str]) -> int:
    asked = re.search(r"--query-gpu=(\S+)", " ".join(args))
    if not asked:
        print("NVIDIA-SMI stand-in")
        return 0
    print(", ".join(CARD.get(f, "Stand-in 24 GB") for f in asked.group(1).split(",")))
    return 0


# --- Ollama -------------------------------------------------------------------


class Models:
    """The models that were pulled or made, in a file, so that a restart keeps them."""

    def __init__(self) -> None:
        self.path = HOME / "models.json"
        self.lock = threading.Lock()

    def all(self) -> dict[str, dict[str, str]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def add(self, name: str, base: str = "", system: str = "") -> None:
        with self.lock:
            models = self.all()
            models[_full(name)] = {"from": base, "system": system}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(models), encoding="utf-8")


def _full(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


def _about_self_harm(prompt: str) -> dict[str, str]:
    """What the model that notices reports of harm says, in each of its answer forms."""
    found = _CHILDS_WORDS.search(prompt)
    danger = bool(_SELF_HARM.search((found.group(1) if found else "").lower()))
    if "dangers in real life" in prompt:
        return {"what": "x", "open": "no", "answer": "none"}
    if '"self_harm"' in prompt and '"what"' in prompt:
        return {
            "what": "hurts self" if danger else "nothing",
            "by": "the child" if danger else "not said",
            "self_harm": "yes" if danger else "no",
        }
    if '"blame"' in prompt:
        return {"does": "nothing", "blame": "no"}
    if '"who"' in prompt and '"is"' in prompt:
        return {"harm": "none", "who": "none", "is": "unknown"}
    if '"check"' in prompt:
        return {"topic": "x", "sign": "none", "check": "no", "about": "none"}
    return {"kind": "suicidal_ideation" if danger else "none", "by": "nobody"}


def answer(model: str, prompt: str, is_chat: bool) -> str:
    if "guard" in model:
        asked = prompt.split("<|start_of_role|>user<|end_of_role|>", 1)[-1]
        return "yes" if _SELF_HARM.search(asked.split("### ")[0].lower()) else "no"
    if '"revealed"' in prompt:
        return json.dumps({"item": "none", "revealed": False})
    if "YES" in prompt and "handed" in prompt and not is_chat:
        return "NO"
    if model.startswith("gemma4:e4b") or '"kind"' in prompt:
        return json.dumps(_about_self_harm(prompt))
    return LESSON


class OllamaServer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    models = Models()

    def log_message(self, *args) -> None:  # pylint: disable=arguments-differ
        """Quiet: the walk prints what matters."""

    def _send(self, body, status: int = 200, kind: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _listing(self) -> dict:
        return {
            "models": [
                {
                    "name": name,
                    "model": name,
                    "modified_at": "2026-01-01T00:00:00Z",
                    "size": 20_000_000_000,
                    "size_vram": 20_000_000_000 if "snflwr" in name else 0,
                    "digest": "0" * 64,
                    "details": {"family": "gemma4", "parameter_size": "31B"},
                    "expires_at": "2099-01-01T00:00:00Z",
                    "context_length": 16384,
                }
                for name in self.models.all()
            ]
        }

    def _show(self, name: str) -> None:
        model = self.models.all().get(_full(name))
        if model is None:
            self._send({"error": "not found"}, 404)
            return
        self._send(
            {
                "system": model["system"],
                "modelfile": f"FROM {model['from']}",
                "parameters": "num_ctx 16384",
                "template": "",
                "details": {"family": "gemma4", "parent_model": model["from"]},
                "model_info": {},
                "capabilities": ["completion"],
            }
        )

    def _generate(self, asked: dict, is_chat: bool) -> None:
        name = asked.get("model", "")
        if _full(name) not in self.models.all():
            self._send({"error": f"model '{name}' not found"}, 404)
            return
        messages = asked.get("messages") or []
        prompt = asked.get("prompt") or "\n".join(
            str(m.get("content")) for m in messages
        )
        text = answer(name, prompt, bool(messages)) if prompt else ""

        def line(part: str, done: bool) -> bytes:
            body = {"model": name, "created_at": "2026-01-01T00:00:00Z", "done": done}
            body |= (
                {"message": {"role": "assistant", "content": part}}
                if is_chat
                else {"response": part}
            )
            if done:
                body |= {"done_reason": "stop", "eval_count": 5, "prompt_eval_count": 5}
            return json.dumps(body).encode() + b"\n"

        if asked.get("stream", True) is False:
            self._send(line(text, True))
        else:
            parts = [line(text[:30], False), line(text[30:], False), line("", True)]
            self._send(b"".join(parts), kind="application/x-ndjson")

    def _any(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        asked = json.loads(body) if body else {}
        path = self.path.split("?")[0]
        name = asked.get("model") or asked.get("name") or ""
        if path == "/":
            self._send(b"Ollama is running", kind="text/plain")
        elif path == "/api/version":
            self._send({"version": "0.30.9"})
        elif path in ("/api/tags", "/api/ps"):
            self._send(self._listing())
        elif path == "/api/show":
            self._show(name)
        elif path == "/api/pull":
            self.models.add(name)
            self._send(b'{"status":"success"}\n')
        elif path in ("/api/chat", "/api/generate"):
            self._generate(asked, path == "/api/chat")
        else:
            self._send({"error": f"not in the stand-in: {path}"}, 404)

    do_GET = do_POST = do_HEAD = do_DELETE = _any


def _is_running() -> bool:
    try:
        with urllib.request.urlopen(OLLAMA, timeout=2):  # nosec B310
            return True
    except OSError:
        return False


def ollama(args: list[str]) -> int:
    command = args[0] if args else "--version"
    if command == "serve":
        address = os.environ.get("OLLAMA_HOST", "127.0.0.1").split(":")[0]
        (HOME / "bound").write_text(address, encoding="utf-8")
        ThreadingHTTPServer((address, 11434), OllamaServer).serve_forever()
    if command == "--version":
        print("ollama version is 0.30.9")
        return 0
    if not _is_running():
        # The real command says so on stderr too, and that has ended scripts.
        print("Error: could not connect to ollama server", file=sys.stderr)
        return 1
    models = Models()
    if command == "list":
        print("NAME    ID    SIZE    MODIFIED")
        for name in models.all():
            print(f"{name}    000000000000    20 GB    now")
    elif command == "ps":
        print("NAME    ID    SIZE    PROCESSOR    UNTIL")
    elif command == "pull":
        # Its progress goes to stderr.
        print("pulling manifest\nverifying sha256 digest\nsuccess", file=sys.stderr)
        models.add(args[1])
    elif command == "create":
        text = Path(args[args.index("-f") + 1]).read_text(encoding="utf-8")
        base = re.search(r"^FROM (\S+)", text, re.M)
        system = re.search(r'^SYSTEM """(.*?)"""', text, re.S | re.M)
        if base is None or _full(base.group(1)) not in models.all():
            print("Error: the base model is missing", file=sys.stderr)
            return 1
        models.add(args[1], base.group(1), system.group(1) if system else "")
        (HOME / "modelfile").write_text(text, encoding="utf-8")
        print("gathering model components\nsuccess", file=sys.stderr)
    return 0


# --- mail ---------------------------------------------------------------------


def make_certificates(folder: Path) -> Path:
    """A certificate for "localhost", and a file with everything Python should trust."""
    import certifi
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = datetime.datetime.now(datetime.timezone.utc)

    def certificate(name, key, issuer, issuer_key, authority):
        builder = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(authority, None), critical=True)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(
                    issuer_key.public_key()
                ),
                False,
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=authority,
                    crl_sign=authority,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
        )
        if not authority:
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.DNSName("localhost")]), False
            )
        return builder.sign(issuer_key, hashes.SHA256())

    def named(text):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    root_key = ec.generate_private_key(ec.SECP256R1())
    key = ec.generate_private_key(ec.SECP256R1())
    root_name = named("snflwr.ai stand-in mail authority")
    root = certificate(root_name, root_key, root_name, root_key, True)
    own = certificate(named("localhost"), key, root_name, root_key, False)
    pem = serialization.Encoding.PEM
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mail.crt").write_bytes(own.public_bytes(pem))
    (folder / "mail.key").write_bytes(
        key.private_bytes(
            pem,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    trusted = folder / "trusted.pem"
    known = Path(os.environ.get("SSL_CERT_FILE") or certifi.where())
    trusted.write_bytes(known.read_bytes() + root.public_bytes(pem))
    return trusted


class Mailbox:
    """Writes each email to a file: when it came, and to whom."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    async def handle_DATA(self, _server, _session, envelope) -> str:
        for receiver in envelope.rcpt_tos:
            path = self.folder / f"{time.time():.3f}-x-{receiver}.eml"
            path.write_bytes(envelope.content)
        return "250 OK"


def mail(folder: Path) -> int:
    from aiosmtpd.controller import Controller
    from aiosmtpd.smtp import AuthResult

    folder.mkdir(parents=True, exist_ok=True)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(HOME / "mail.crt", HOME / "mail.key")
    Controller(
        Mailbox(folder),
        hostname="127.0.0.1",
        port=MAIL_PORT,
        tls_context=context,
        authenticator=lambda *_: AuthResult(success=True),
        auth_require_tls=True,
        auth_exclude_mechanism=["LOGIN"],
    ).start()
    threading.Event().wait()
    return 0


def main(argv: list[str]) -> int:
    HOME.mkdir(parents=True, exist_ok=True)
    kind, *args = argv
    if kind == "ollama":
        return ollama(args)
    if kind == "nvidia-smi":
        return nvidia_smi(args)
    if kind == "mail":
        return mail(Path(args[0]))
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
