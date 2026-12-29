"""What docker/open-webui/voice_input.py does inside the chat page.

Tried against the real Open WebUI 0.14.3 with a browser and real recordings. Here its two
routes and the model are stand-ins, so that the rules around them are checked everywhere:
nobody speaks without leave, nothing is kept, and no strange file is used as the model.
"""

import asyncio
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml
from fastapi import APIRouter, FastAPI
from fastapi.responses import FileResponse
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "docker/open-webui/voice_input.py"
_SPEC = importlib.util.spec_from_file_location("voice_input_script", SCRIPT)
voice = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(voice)

KEY = "k" * 40


# -- snflwr.ai, as the chat page asks it ------------------------------------------


@pytest.fixture
def snflwr(monkeypatch):
    """Answers at /api/chat-page/voice. ``allowed`` and ``wanted`` are what it says."""
    said = types.SimpleNamespace(allowed=set(), wanted=False, heard=[], asked=0)

    class Answers(BaseHTTPRequestHandler):
        def _reply(self, body):
            right = self.headers["Authorization"] == f"Bearer {KEY}"
            self.send_response(200 if right else 401)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            said.asked += 1
            self._reply({"allowed": self.path.rpartition("/")[2] in said.allowed})

        def do_POST(self):
            size = int(self.headers["Content-Length"])
            said.heard.append(json.loads(self.rfile.read(size))["model"])
            self._reply({"wanted": said.wanted})

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Answers)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OLLAMA_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("INTERNAL_API_KEY", KEY)
    said.stop = server.shutdown
    yield said
    server.shutdown()
    server.server_close()


# -- the button --------------------------------------------------------------------


def test_only_an_allowed_child_has_a_microphone(snflwr, monkeypatch):
    async def get_permissions(user_id, defaults):
        # As if somebody had switched it on for everybody in the settings.
        return {"chat": {"stt": True, "call": False}, "sharing": defaults}

    ours = voice.with_microphone(get_permissions)
    snflwr.allowed = {"mia"}
    assert asyncio.run(ours("mia", {})) == {
        "chat": {"stt": True, "call": False},
        "sharing": {},
    }
    assert asyncio.run(ours("leo", {}))["chat"] == {"stt": False, "call": False}

    asyncio.run(ours("leo", {}))
    assert snflwr.asked == 2  # it is remembered for a moment
    monkeypatch.setattr(voice, "_REMEMBER_SECONDS", -1)
    snflwr.allowed = set()
    assert asyncio.run(ours("mia", {}))["chat"]["stt"] is False
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9")
    assert asyncio.run(ours("mia", {}))["chat"]["stt"] is False


# -- a recording -------------------------------------------------------------------


@pytest.fixture
def page(monkeypatch, tmp_path):
    """Open WebUI's audio routes with ours in their place."""

    def get_verified_user(user: str, role: str = "user"):
        return types.SimpleNamespace(id=user, role=role)

    auth = types.ModuleType("open_webui.utils.auth")
    auth.get_verified_user = get_verified_user
    for name in ("open_webui", "open_webui.utils"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "open_webui.utils.auth", auth)
    monkeypatch.setattr(voice, "look_after", lambda model: None)

    router = APIRouter()

    @router.post("/transcriptions")
    def theirs():
        raise AssertionError("Not this one")

    @router.post("/speech")
    async def speech(text: str):
        sound = tmp_path / "abc.mp3"
        sound.write_bytes(b"sound of " + text.encode())
        sound.with_suffix(".json").write_text(text)
        return FileResponse(sound)

    model = types.SimpleNamespace(folder=tmp_path / "model", is_ready=lambda: True)
    monkeypatch.setattr(voice, "read_sound", lambda recording: recording)
    monkeypatch.setattr(voice, "Listener", _Listener)
    voice.take_over(router, model)
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    client.model = model
    return client


class _Listener:
    """Hears what is written in the recording, behind how sure it is."""

    def __init__(self, folder):
        pass

    def hear(self, sound):
        certainty, _, text = sound.decode().partition(" ")
        return voice.Heard(text, float(certainty))


def _speak(page, words=b"0.95 I like pears", **who):
    return page.post(
        "/transcriptions",
        params={"user": "mia", **who},
        files={"file": ("Recording.webm", words, "audio/webm")},
    )


def test_an_allowed_child_gets_the_text(page, snflwr):
    snflwr.allowed = {"mia"}
    reply = _speak(page)
    assert (reply.status_code, reply.json()["text"]) == (200, "I like pears")


def test_nobody_else_is_heard(page, snflwr, monkeypatch):
    assert _speak(page).status_code == 403
    assert _speak(page, role="admin").status_code == 200
    snflwr.allowed = {"mia"}
    assert _speak(page).status_code == 200
    snflwr.allowed = set()
    assert _speak(page).status_code == 403  # at once, without a new sign-in
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9")
    reply = _speak(page)
    assert (reply.status_code, reply.json()["detail"]) == (503, voice.NOT_NOW)


@pytest.mark.parametrize(
    "recording, status, answer",
    [
        (b"0.3 my dad fixed me", 422, voice.NOT_SURE),
        (b"0 ", 422, voice.NOTHING_HEARD),
        (b"0.9 " + b"x" * voice.MAX_BYTES, 413, voice.TOO_LONG),
    ],
)
def test_what_a_child_reads_instead(page, snflwr, recording, status, answer):
    snflwr.allowed = {"mia"}
    reply = _speak(page, recording)
    assert (reply.status_code, reply.json()["detail"]) == (status, answer)


def test_an_error_is_not_logged_with_the_words(page, snflwr, monkeypatch, caplog):
    snflwr.allowed = {"mia"}

    def fail(self, sound):
        raise RuntimeError(f"could not read {sound!r}")

    monkeypatch.setattr(_Listener, "hear", fail)
    reply = _speak(page)
    assert (reply.status_code, reply.json()["detail"]) == (503, voice.NOT_NOW)
    assert "RuntimeError" in caplog.text and "pears" not in caplog.text


def test_a_recording_never_becomes_a_file(page, snflwr, monkeypatch):
    """Uploads over 1 MB otherwise go to a temporary file."""
    import tempfile

    snflwr.allowed = {"mia"}
    rolled = []
    monkeypatch.setattr(
        tempfile.SpooledTemporaryFile, "rollover", lambda self: rolled.append(self)
    )
    reply = _speak(page, b"0.9 " + b"la " * 1_000_000)
    assert reply.status_code == 200 and rolled == []


def test_without_the_model_the_child_is_told_to_type(page, snflwr):
    snflwr.allowed = {"mia"}
    page.model.is_ready = lambda: False
    reply = _speak(page)
    assert (reply.status_code, reply.json()["detail"]) == (503, voice.NOT_READY)


def test_a_form_without_sound(page, snflwr):
    snflwr.allowed = {"mia"}
    for sent in ({"json": {"a": 1}}, {"files": {"other": ("a", b"b")}}):
        reply = page.post("/transcriptions", params={"user": "mia"}, **sent)
        assert (reply.status_code, reply.json()["detail"]) == (400, voice.NOT_READABLE)


def test_no_copy_of_what_was_read_aloud(page, tmp_path):
    reply = page.post("/speech", params={"text": "secret"})
    assert reply.content == b"sound of secret"
    assert list(tmp_path.iterdir()) == []


def test_the_model_goes_when_nobody_speaks(monkeypatch):
    monkeypatch.setattr(voice, "read_sound", lambda recording: recording)
    loaded = []
    ear = voice.Ear(lambda: loaded.append(1) or _Listener(None))
    monkeypatch.setattr(ear, "_let_go_later", lambda seconds: None)
    ear.hear(b"0.9 one")
    ear._let_go()
    ear.hear(b"0.9 two")
    assert len(loaded) == 1  # it was just used
    ear._used_at -= voice._KEEP_LOADED_SECONDS
    ear._let_go()
    ear.hear(b"0.9 three")
    assert len(loaded) == 2


# -- the model ---------------------------------------------------------------------


@pytest.fixture
def model(monkeypatch, tmp_path):
    """Two small files in the place of the model, and an address to get them from."""
    files = {"a.onnx": b"the first file", "vocab.txt": b"the words"}
    source = tmp_path / "source"
    source.mkdir()
    for name, content in files.items():
        (source / name).write_bytes(content)
    monkeypatch.setattr(voice, "MODEL_URL", source.as_uri() + "/")
    monkeypatch.setattr(
        voice,
        "MODEL_FILES",
        {n: (len(c), hashlib.sha256(c).hexdigest()) for n, c in files.items()},
    )
    model = voice.Model(tmp_path / "model")
    model.source = source
    return model


def test_the_model_is_fetched_and_checked(model):
    assert not model.check()
    model.fetch()
    assert model.is_ready()
    (model.folder / "vocab.txt").unlink()
    assert not model.is_ready()
    model.fetch()
    assert model.is_ready()


@pytest.mark.parametrize(
    "damage", [b"the wrong file", b"much longer than it should be"]
)
def test_another_file_is_never_used(model, damage):
    (model.source / "a.onnx").write_bytes(damage)
    with pytest.raises(voice.NoModel):
        model.fetch()
    assert not model.is_ready()
    assert not list(model.folder.glob("a.onnx*"))


def test_files_that_were_copied_by_hand_are_checked_too(model):
    shutil.copytree(model.source, model.folder)
    assert model.check() and model.is_ready()
    (model.folder / "checked").unlink()
    (model.folder / "a.onnx").write_bytes(b"the forst file")
    assert not model.check()


def test_without_room_or_internet_a_parent_reads_why(model, monkeypatch):
    with monkeypatch.context() as full:
        full.setattr(
            voice.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=1000)
        )
        with pytest.raises(voice.NoModel, match="not enough free space"):
            model.fetch()
    shutil.rmtree(model.source)
    with pytest.raises(voice.NoModel, match="needs internet for that once"):
        model.fetch()


def test_the_model_is_fetched_only_once_a_child_may_speak(model, snflwr, monkeypatch):
    waits = []

    def wait(seconds):
        waits.append(seconds)
        assert len(waits) < 5
        snflwr.wanted = len(waits) >= 2
        if len(waits) == 3:  # after a failure
            (model.source / "a.onnx").write_bytes(b"the first file")

    (model.source / "a.onnx").write_bytes(b"xxxxxxxxxxxxxx")
    monkeypatch.setattr(voice.time, "sleep", wait)
    voice.look_after(model)
    assert model.is_ready()
    assert snflwr.heard == [
        "missing",
        "missing",
        "missing",
        "fetching",
        "failed: The download was damaged.",
        "failed: The download was damaged.",
        "fetching",
        "ready",
    ]


# -- in the page -------------------------------------------------------------------

PAGE = "<!doctype html>\n<html>\n<head>\n<script>theirs()</script></head></html>"


def test_our_lines_come_before_any_other_script():
    page = voice.with_page_lines(PAGE)
    assert page.index("webkitSpeechRecognition") < page.index("theirs()")
    assert voice.with_page_lines(page) == page
    for changed in (PAGE.replace("<head>", "<header>"), "<script></script>" + PAGE):
        with pytest.raises(ValueError, match="has changed"):
            voice.with_page_lines(changed)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_what_the_lines_do_in_a_browser():
    ours = voice._PAGE_LINES.partition("<script>")[2].rpartition("</script>")[0]
    program = (
        """
const spoken = [], alerts = [], clicks = [];
let voices = [], answer = '', listener;
globalThis.window = globalThis;
globalThis.webkitSpeechRecognition = class {};
globalThis.alert = (text) => alerts.push(text);
globalThis.speechSynthesis = {
  getVoices: () => voices, speak: (words) => spoken.push(words.voice.name) };
globalThis.document = {
  addEventListener: (kind, act) => { listener = act; },
  getElementById: (id) => (id === 'message-1' ? { textContent: answer } : null) };
"""
        + ours
        + """
const say = (name) => {
  const words = new EventTarget();
  words.voice = voices.find((voice) => voice.name === name);
  words.addEventListener('end', () => spoken.push('nothing'));
  speechSynthesis.speak(words);
};
const click = (isTrusted, id = 'speak-button-1') => {
  let stopped = false;
  listener({ isTrusted, target: { closest: () => ({ id }) },
    stopImmediatePropagation: () => { stopped = true; }, preventDefault() {} });
  clicks.push(stopped);
};
const cloud = { name: 'cloud', lang: 'en-US', localService: false };
const hans = { name: 'hans', lang: 'de-DE', localService: true, default: true };
const ava = { name: 'ava', lang: 'en-GB', localService: true };
voices = [cloud, hans, ava];
say('hans'); say('cloud'); say();
const offered = speechSynthesis.getVoices().map((voice) => voice.name);
voices = [cloud]; say('cloud');
answer = 'Four times nine is 36.'; click(false); click(true);
answer = 'Call or text 988.'; click(false); click(true);
click(false, 'speak-button-2');
console.log(JSON.stringify({ spoken, offered, alerts: alerts.length, clicks,
  listens: typeof webkitSpeechRecognition }));
"""
    )
    done = subprocess.run(
        ["node", "-"], input=program, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {
        # Never the voice that sends the words away.
        "spoken": ["hans", "ava", "ava", "nothing"],
        "offered": ["hans", "ava"],
        "alerts": 1,
        # Stopped: help lines that start by themselves, or an answer that isn't there.
        "clicks": [False, False, True, False, True],
        "listens": "undefined",
    }


# -- in every install --------------------------------------------------------------


def _open_webui(folder):
    """The parts of Open WebUI's files that the script looks for."""
    page = folder / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(PAGE, encoding="utf-8")
    permissions = folder / "utils/access_control/__init__.py"
    audio = folder / "routers/audio/__init__.py"
    for path in (permissions, audio):
        path.parent.mkdir(parents=True)
    permissions.write_text("\nasync def get_permissions(\n    user_id: str,\n): ...\n")
    audio.write_text(
        "\nrouter = APIRouter()\n"
        "\n@router.post('/transcriptions')\nasync def transcription(): ...\n"
        "\n@router.post('/speech')\nasync def speech(): ...\n"
    )
    return page, permissions, audio


def test_it_goes_into_open_webui_once(tmp_path):
    page, permissions, audio = _open_webui(tmp_path)
    voice.put_in_place(tmp_path, page)
    texts = [path.read_text() for path in (page, permissions, audio)]
    assert "with_microphone(get_permissions)" in texts[1]
    assert "take_over(router)" in texts[2]
    assert (tmp_path / "snflwr_voice.py").read_text() == SCRIPT.read_text()
    voice.put_in_place(tmp_path, page)
    assert [path.read_text() for path in (page, permissions, audio)] == texts


@pytest.mark.parametrize("which", [0, 1, 2])
def test_an_open_webui_that_we_do_not_know_stays_as_it_is(tmp_path, which):
    paths = _open_webui(tmp_path)
    paths[which].write_text("something new")
    before = [path.read_text() for path in paths]
    with pytest.raises(ValueError, match="has changed"):
        voice.put_in_place(tmp_path, paths[0])
    assert [path.read_text() for path in paths] == before
    assert not (tmp_path / "snflwr_voice.py").exists()


@pytest.mark.parametrize(
    "stack",
    ["docker/compose/docker-compose.yml", "frontend/open-webui/docker-compose.yaml"],
)
def test_every_compose_install_runs_it_first(stack):
    services = yaml.safe_load((ROOT / stack).read_text(encoding="utf-8"))["services"]
    (page,) = [s for s in services.values() if "open-webui:" in s.get("image", "")]
    inside = "/snflwr/voice_input.py"
    (mount,) = [v for v in page["volumes"] if v.endswith(f":{inside}:ro")]
    assert ((ROOT / stack).parent / mount.split(":")[0]).resolve() == SCRIPT
    assert f"python {inside} && " in page["command"][-1].partition("exec bash ")[0]


def test_the_home_image_has_it():
    dockerfile = (ROOT / "docker/open-webui/Dockerfile").read_text(encoding="utf-8")
    assert "COPY voice_input.py /snflwr/voice_input.py" in dockerfile
    assert "RUN python /snflwr/voice_input.py" in dockerfile


def test_kubernetes_has_the_same_script():
    text = (ROOT / "enterprise/k8s/open-webui-deployment.yaml").read_text("utf-8")
    (scripts,) = [
        d["data"]
        for d in yaml.safe_load_all(text)
        if d["kind"] == "ConfigMap" and "voice_input.py" in d["data"]
    ]
    assert scripts["voice_input.py"] == SCRIPT.read_text(encoding="utf-8")


def test_the_gateway_lets_the_page_use_the_microphone():
    """Browsers obey this header before they ask anybody."""
    for gateway in ("enterprise/nginx/nginx.conf",):
        text = (ROOT / gateway).read_text(encoding="utf-8")
        assert "microphone=()" not in text and "microphone=(self)" in text
