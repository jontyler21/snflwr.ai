"""Reading answers aloud with the voice server of docker-compose.tier1.yml.

The server starts without a voice, and Open WebUI keeps the settings of its first start,
which is before the add-on. Tried with the real Open WebUI 0.14.3 and Speaches 0.8.3: added to an install that
was there before, used, and taken away again.
"""

import asyncio
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
VOICE = "speaches-ai/Kokoro-82M-v1.0-ONNX"
OURS = "http://snflwr-voice:8000/v1"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


read_aloud = _load("docker/open-webui/read_aloud.py", "read_aloud")

# Built like Open WebUI's own config.py.
SOURCE = """from fake_owui import Config


async def seed_registered_defaults():
    await Config.seed_defaults(DEFAULT_CONFIG)


DEFAULT_CONFIG = {
    'audio.tts.openai.api_base_url': ADDRESS,
    'audio.tts.openai.api_key': KEY,
    'audio.tts.engine': ENGINE,
    'audio.tts.model': MODEL,
    'audio.tts.voice': VOICE,
    'audio.tts.split_on': 'punctuation',
}
"""
WITHOUT = {
    "ADDRESS": "https://api.openai.com/v1",
    "KEY": "",
    "ENGINE": "",
    "MODEL": "tts-1",
    "VOICE": "alloy",
}
WITH = {
    "ADDRESS": OURS,
    "KEY": "local",
    "ENGINE": "openai",
    "MODEL": VOICE,
    "VOICE": "af_heart",
}


def _start(stored, settings):
    """One start of Open WebUI. ``stored`` is what its database keeps."""

    class Config:
        @staticmethod
        async def seed_defaults(defaults):
            for key, value in defaults.items():
                stored.setdefault(key, value)

        @staticmethod
        async def get(key):
            return stored.get(key)

        @staticmethod
        async def upsert(changes):
            stored.update(changes)

    source = read_aloud.with_the_voice(SOURCE).replace(
        "from fake_owui import Config\n", ""
    )
    names = {"Config": Config, **settings}
    exec(compile(source, "config.py", "exec"), names)  # nosec B102
    asyncio.run(names["seed_registered_defaults"]())
    return stored


def test_an_install_from_before_gets_the_voice_and_loses_it_with_the_add_on():
    stored = _start({}, WITHOUT)
    assert stored["audio.tts.engine"] == ""
    _start(stored, WITH)
    assert stored["audio.tts.engine"] == "openai"
    assert stored["audio.tts.openai.api_base_url"] == OURS
    assert stored["audio.tts.model"] == VOICE
    assert stored["audio.tts.voice"] == "af_heart"
    _start(stored, WITHOUT)
    assert stored["audio.tts.engine"] == ""
    assert "snflwr-voice" not in json.dumps(stored)


def test_another_voice_of_an_administrator_stays():
    stored = {"audio.tts.engine": "azure", "audio.tts.voice": "theirs"}
    _start(stored, WITHOUT)
    assert stored["audio.tts.engine"] == "azure"
    assert stored["audio.tts.voice"] == "theirs"


def test_the_lines_are_added_once_and_only_where_they_fit():
    once = read_aloud.with_the_voice(SOURCE)
    assert read_aloud.with_the_voice(once) == once
    with pytest.raises(ValueError):
        read_aloud.with_the_voice(SOURCE.replace("'audio.tts.voice'", "'audio.voice'"))


def test_the_add_on_and_the_image_agree():
    tier1 = yaml.safe_load(
        (ROOT / "docker/compose/docker-compose.tier1.yml").read_text(encoding="utf-8")
    )["services"]
    assert f"AUDIO_TTS_OPENAI_API_BASE_URL={OURS}" in tier1["open-webui"]["environment"]
    assert tier1["snflwr-voice"]["image"] == tier1["snflwr-voice-model"]["image"]
    home_image = (ROOT / "docker/open-webui/Dockerfile").read_text(encoding="utf-8")
    assert "RUN python /tmp/read_aloud.py" in home_image


@pytest.fixture
def voice_server(monkeypatch):
    """Answers like Speaches 0.8.3. ``state`` says what it has and what it is asked."""
    state = {"voices": [], "fetched": [], "keeps": True}

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, body):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            self._answer({"data": [{"id": name} for name in state["voices"]]})

        def do_POST(self):
            name = unquote(self.path.removeprefix("/v1/models/"))
            state["fetched"].append(name)
            if state["keeps"]:
                state["voices"].append(name)
            self._answer({})

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("VOICE_URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setenv("VOICE_TTS_MODEL", VOICE)
    yield state
    server.shutdown()
    server.server_close()


def test_the_voice_is_fetched_once(voice_server):
    fetch = _load("docker/speaches/fetch_model.py", "fetch_model")
    assert fetch.main() == 0
    assert fetch.main() == 0
    assert voice_server["fetched"] == [VOICE]


def test_a_failed_fetch_is_tried_again_by_docker(voice_server, monkeypatch):
    fetch = _load("docker/speaches/fetch_model.py", "fetch_model")
    voice_server["keeps"] = False
    assert fetch.main() == 1
    monkeypatch.setattr(fetch, "SERVER", "http://127.0.0.1:9")
    assert fetch.main() == 1
