"""Turns what a child says into text on this computer, and keeps none of it.

Open WebUI, the chat page, has a microphone. This decides what happens behind the button:

* The recording stays in memory. It is read once, turned into text with a model that runs
  here, on the processor, and dropped. No file, no log and no event has the sound or the
  words. The child sees the text in the message box, can change it, and sends it like
  something they typed, so every safety check reads it.
* A child sees the button, and can use it, only while snflwr.ai says so, which is when a
  parent or the school allowed it (core/voice_input.py). snflwr.ai is asked again for every
  recording. Without an answer, the answer is no.
* The model doesn't look at who is speaking. No voice print is made.
* When the model was mostly guessing, the child is asked to say it again.

Reading an answer aloud gets two changes. A voice server on this computer (the "tier1"
apps) leaves no copy of what it read. And a few lines at the top of the page (_PAGE_LINES)
keep a browser from sending sound or answers to its maker.

Run before Open WebUI starts, in every kind of install, like adults_add_files.py:
docker/open-webui/Dockerfile, docker/compose/docker-compose.yml,
frontend/open-webui/docker-compose.yaml and enterprise/k8s/open-webui-deployment.yaml,
which holds a copy. Running it puts a copy of this file into Open WebUI's program, as
open_webui/snflwr_voice.py, and a line that uses it at the end of two of its files. It
needs nothing that isn't in Open WebUI's image.

THE MODEL is NVIDIA's Parakeet TDT 0.6B v2 (CC BY 4.0) in ONNX form, English only, about
650 MB. It is downloaded once, when the first child is allowed to speak, and kept with the
chat page's data. For a computer without internet, put the files of MODEL_FILES into
MODEL_DIR by hand (docs/guides/VOICE_INPUT.md).
"""

import asyncio
import ctypes
import fcntl
import functools
import gc
import hashlib
import io
import json
import logging
import math
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, NamedTuple, Optional, Tuple

BACKEND = Path("/app/backend/open_webui")
PAGE = Path("/app/build/index.html")
MODEL_DIR = Path("/app/backend/data/cache/snflwr-voice/parakeet-tdt-0.6b-v2")

log = logging.getLogger("snflwr_voice")

MODEL_URL = (
    "https://huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx/resolve/"
    "13288b36e8b7a7e90d46f10cae60d9c5ec7b1d45/"
)
# Name, size and SHA-256. A file that differs is not used.
MODEL_FILES = {
    "nemo128.onnx": (
        138_778,
        "52a876971ab68a567d3654ae5790234601146ca2808381204e00fdc5b99a3c07",
    ),
    "encoder-model.int8.onnx": (
        636_386_400,
        "4aa078000b297e76b2620d1d07becfb1fd612971845fd3e27fcca35e9114d89d",
    ),
    "decoder_joint-model.int8.onnx": (
        9_716_793,
        "097d6c656ab40d266b8030c369a4d836934cb7f3aaea7b8827a37784a1b6ee19",
    ),
    "vocab.txt": (
        9_384,
        "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d",
    ),
}

SAMPLE_RATE = 16_000
MAX_SECONDS = 120
# Two minutes are about 2 MB from a browser. A WAV file of two minutes is 3.8 MB at 16 kHz.
MAX_BYTES = 12 * 1024 * 1024
# Below this the model was mostly guessing. In 300 recordings of children that had known
# words, four of five words were wrong below 0.7, and one of ten above 0.9.
LEAST_CERTAIN = 0.65

# One recording takes well under a second, so more than this means that something hangs.
_MOST_WAITING = 24
_KEEP_LOADED_SECONDS = 15 * 60
_ASK_SECONDS = 5
# How long an answer may be reused to decide whether the page has a microphone.
_REMEMBER_SECONDS = 10
_LOOK_AGAIN_SECONDS = 60
_AFTER_A_FAILURE_SECONDS = 15 * 60

TOO_LONG = "That was too long for me. Tell me in shorter parts."
NOTHING_HEARD = "I couldn't hear anything. Try again, or type it instead."
NOT_READABLE = "I couldn't hear that. Try again, or type it instead."
NOT_SURE = "I didn't get that. Say it again a bit slower, or type it instead."
NOT_ALLOWED = "Speaking isn't switched on for you. Ask your parent or your teacher."
NOT_NOW = "I can't listen right now. Please type it instead."
NOT_READY = "I'm still getting ready to listen. Please type it instead for now."


class CannotHear(Exception):
    """Nothing usable was recorded. The text is shown to the child."""


# -- the model -----------------------------------------------------------------


class Heard(NamedTuple):
    text: str
    # Mean probability of the words, 0 to 1. Low when the model was guessing.
    certainty: float


def read_sound(recording: bytes) -> Any:
    """A recording of any browser as 16 kHz mono samples, without a file."""
    import av
    import numpy as np

    parts, samples = [], 0
    try:
        with av.open(io.BytesIO(recording)) as container:
            resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(audio=0):
                for piece in resampler.resample(frame):
                    parts.append(piece.to_ndarray().reshape(-1))
                    samples += parts[-1].size
                if samples > MAX_SECONDS * SAMPLE_RATE:
                    raise CannotHear(TOO_LONG)
            for piece in resampler.resample(None):
                parts.append(piece.to_ndarray().reshape(-1))
    except (av.error.FFmpegError, IndexError, ValueError) as error:
        # Not the error's own text: it can hold parts of the recording.
        log.warning("A recording could not be read: %s", type(error).__name__)
        raise CannotHear(NOT_READABLE) from None
    if not parts:
        raise CannotHear(NOTHING_HEARD)
    return np.concatenate(parts).astype(np.float32)


class Listener:
    """The model. It takes 900 MB, so it goes when it isn't used. Two minutes of speech
    take another 1.1 GB for as long as they are being read."""

    _MOST_WORDS_AT_ONCE = 10

    def __init__(self, folder: Path) -> None:
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        # Otherwise the threads keep the processor busy between two sentences.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        # Otherwise the memory that one long recording needed is never given back.
        options.enable_cpu_mem_arena = False
        self._sound, self._encoder, self._decoder = (
            onnxruntime.InferenceSession(
                str(folder / name), options, providers=["CPUExecutionProvider"]
            )
            for name in list(MODEL_FILES)[:3]
        )
        lines = (folder / "vocab.txt").read_text(encoding="utf-8").splitlines()
        self._words = [line.rsplit(" ", 1)[0] for line in lines if line]
        self._blank = len(self._words) - 1

    def hear(self, sound: Any) -> Heard:
        import numpy as np

        length = np.array([sound.size], dtype=np.int64)
        features, frames = self._sound.run(
            None, {"waveforms": sound[None, :], "waveforms_lens": length}
        )
        encoded, steps = self._encoder.run(
            None, {"audio_signal": features, "length": frames}
        )
        state = [np.zeros((2, 1, 640), dtype=np.float32) for _ in range(2)]
        said: List[int] = []
        certain, step, here = 0.0, 0, 0
        while step < int(steps[0]):
            scores, _, *after = self._decoder.run(
                None,
                {
                    "encoder_outputs": encoded[:, :, step : step + 1],
                    "targets": np.array(
                        [[said[-1] if said else self._blank]], dtype=np.int32
                    ),
                    "target_length": np.array([1], dtype=np.int32),
                    "input_states_1": state[0],
                    "input_states_2": state[1],
                },
            )
            scores = scores.reshape(-1)
            # The first scores are for words, the rest for how far to go on.
            words, forward = np.split(scores, [len(self._words)])
            word, forward = int(words.argmax()), int(forward.argmax())
            if word != self._blank:
                certain += float(words[word]) - float(
                    np.logaddexp.reduce(words.astype(np.float64))
                )
                said.append(word)
                state = after
                here += 1
            elif not forward:
                forward = 1
            if forward or here >= self._MOST_WORDS_AT_ONCE:
                step += forward or 1
                here = 0
        text = "".join(self._words[word] for word in said).replace("\u2581", " ")
        return Heard(text.strip(), math.exp(certain / len(said)) if said else 0.0)


class Ear:
    """Loads the model when somebody speaks, and lets go of it after a while."""

    def __init__(self, load: Callable[[], Listener]) -> None:
        self._load = load
        self._lock = threading.Lock()
        self._listener: Optional[Listener] = None
        self._used_at = 0.0

    def hear(self, recording: bytes) -> str:
        sound = read_sound(recording)
        with self._lock:
            if self._listener is None:
                self._listener = self._load()
                self._let_go_later(_KEEP_LOADED_SECONDS)
            heard = self._listener.hear(sound)
            self._used_at = time.monotonic()
        if not heard.text:
            raise CannotHear(NOTHING_HEARD)
        if heard.certainty < LEAST_CERTAIN:
            raise CannotHear(NOT_SURE)
        return heard.text

    def _let_go_later(self, seconds: float) -> None:
        timer = threading.Timer(seconds, self._let_go)
        timer.daemon = True
        timer.start()

    def _let_go(self) -> None:
        with self._lock:
            left = self._used_at + _KEEP_LOADED_SECONDS - time.monotonic()
            if left > 0:
                self._let_go_later(left)
                return
            self._listener = None
        gc.collect()
        try:
            ctypes.CDLL(None).malloc_trim(0)  # otherwise the memory stays with us
        except AttributeError:
            pass  # not on every system, and only thrift


# -- getting the model ----------------------------------------------------------


class NoModel(Exception):
    """The model could not be put in place. The text is shown to a parent."""


class Model:
    """The files of the model, which are checked once and then trusted."""

    def __init__(self, folder: Path = MODEL_DIR) -> None:
        self.folder = folder
        self._checked = folder / "checked"

    def is_ready(self) -> bool:
        return self._checked.exists() and not self._missing()

    def _missing(self) -> List[str]:
        return [
            name
            for name, (size, _) in MODEL_FILES.items()
            if not (self.folder / name).is_file()
            or (self.folder / name).stat().st_size != size
        ]

    def check(self) -> bool:
        """Whether the files are the right ones. A wrong one is removed."""
        if self.is_ready():
            return True
        for name, (size, checksum) in MODEL_FILES.items():
            path = self.folder / name
            if not path.is_file():
                continue
            with path.open("rb") as file:
                right = hashlib.file_digest(file, "sha256").hexdigest() == checksum
            if not right:
                log.warning("%s is not the file it should be, so it is removed", name)
                path.unlink()
        if self._missing():
            return False
        self._checked.touch()
        return True

    def fetch(self) -> None:
        """Download what is missing. Raises NoModel."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / "lock").open("w") as lock:
            # Another process of Open WebUI may be at it.
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.check():
                return
            missing = self._missing()
            needed = sum(MODEL_FILES[name][0] for name in missing)
            if shutil.disk_usage(self.folder).free < needed + 500_000_000:
                raise NoModel("There is not enough free space on the disk.")
            for name in missing:
                self._fetch_one(name)
            if not self.check():
                raise NoModel("The download was damaged.")

    def _fetch_one(self, name: str) -> None:
        size, _ = MODEL_FILES[name]
        part = self.folder / f"{name}.part"
        try:
            with urllib.request.urlopen(  # nosec B310 - a fixed https address
                MODEL_URL + name, timeout=60
            ) as answer, part.open("wb") as file:
                while piece := answer.read(1024 * 1024):
                    file.write(piece)
                    if file.tell() > size:
                        raise NoModel("The download was not the right file.")
            part.replace(self.folder / name)
        except OSError as error:  # includes every URLError and a full disk
            log.warning("The speech model was not downloaded: %s", error)
            raise NoModel(
                "It could not be downloaded from huggingface.co. The computer needs "
                "internet for that once."
            ) from error
        finally:
            part.unlink(missing_ok=True)


# -- asking snflwr.ai -----------------------------------------------------------


def _ask(path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """snflwr.ai's answer at /api/chat-page/voice. Raises OSError or ValueError."""
    # The names that the installs use; Open WebUI itself gets the key as the second one.
    key = os.environ.get("INTERNAL_API_KEY") or os.environ.get("OLLAMA_API_KEY") or ""
    address = os.environ.get("OLLAMA_BASE_URL", "").rstrip("/")
    request = urllib.request.Request(
        f"{address}/api/chat-page/voice{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {key.strip()}",
            "Content-Type": "application/json",
        },
    )
    # It is next to us, never behind a proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=_ASK_SECONDS) as answer:
        return dict(json.loads(answer.read()))


async def may_speak(user_id: str) -> bool:
    """Whether a parent or the school allows it. Raises OSError or ValueError."""
    path = "/" + urllib.parse.quote(user_id, safe="")
    return (await asyncio.to_thread(_ask, path)).get("allowed") is True


def look_after(model: Model) -> None:
    """Get the model as soon as a child may speak, and tell snflwr.ai how that goes."""
    state = "ready" if model.check() else "missing"
    while True:
        wait: float = _LOOK_AGAIN_SECONDS
        try:
            wanted = _ask("", {"model": state}).get("wanted") is True
            if state == "ready":
                return
            if wanted:
                _ask("", {"model": "fetching"})
                try:
                    model.fetch()
                    state = "ready"
                    wait = 0
                except NoModel as error:
                    state = f"failed: {error}"
                    _ask("", {"model": state})
                    wait = _AFTER_A_FAILURE_SECONDS
        except (OSError, ValueError) as error:
            # snflwr.ai starts at the same time as we do.
            log.info("snflwr.ai didn't answer: %s", type(error).__name__)
        time.sleep(wait)


# -- in Open WebUI --------------------------------------------------------------


def with_microphone(get_permissions: Callable[..., Any]) -> Callable[..., Any]:
    """Open WebUI's list of what an account may do, with a microphone or without."""
    remembered: Dict[str, Tuple[float, bool]] = {}

    @functools.wraps(get_permissions)
    async def ours(user_id: str, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        permissions = await get_permissions(user_id, *args, **kwargs)
        asked_at, allowed = remembered.get(user_id, (-math.inf, False))
        if time.monotonic() - asked_at > _REMEMBER_SECONDS:
            try:
                allowed = await may_speak(user_id)
            except (OSError, ValueError):
                allowed = False
            if len(remembered) > 5000:
                remembered.clear()
            remembered[user_id] = (time.monotonic(), allowed)
        chat = {**permissions.get("chat", {}), "stt": allowed}
        return {**permissions, "chat": chat}

    return ours


async def _recording_of(request: Any) -> bytes:
    """The sound in a request. It never touches the disk, as an upload otherwise would."""
    from fastapi import HTTPException
    from starlette.formparsers import MultiPartException, MultiPartParser

    class InMemory(MultiPartParser):
        spool_max_size = MAX_BYTES * 2

    async def not_too_much() -> AsyncIterator[bytes]:
        size = 0
        async for piece in request.stream():
            size += len(piece)
            if size > MAX_BYTES:
                raise HTTPException(413, TOO_LONG)
            yield piece

    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(400, NOT_READABLE)
    try:
        form = await InMemory(
            request.headers, not_too_much(), max_files=1, max_fields=5
        ).parse()
    except MultiPartException:
        raise HTTPException(400, NOT_READABLE) from None
    try:
        file = form.get("file")
        if file is None or isinstance(file, str):
            raise HTTPException(400, NOT_READABLE)
        return bytes(await file.read())
    finally:
        await form.close()


def take_over(router: Any, model: Optional[Model] = None) -> None:
    """Put our answers in the place of two of Open WebUI's audio routes."""
    from fastapi import Depends, HTTPException, Request
    from open_webui.utils.auth import get_verified_user
    from starlette.background import BackgroundTask
    from starlette.responses import FileResponse

    model = model or Model()
    ear = Ear(lambda: Listener(model.folder))
    # One at a time. Two at once would each take twice as long.
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="snflwr-voice")
    waiting = 0

    async def transcription(
        request: Request, user: Any = Depends(get_verified_user)
    ) -> Dict[str, str]:
        nonlocal waiting
        if user.role != "admin":
            try:
                allowed = await may_speak(user.id)
            except (OSError, ValueError) as error:
                log.warning("snflwr.ai didn't answer: %s", type(error).__name__)
                raise HTTPException(503, NOT_NOW) from None
            if not allowed:
                raise HTTPException(403, NOT_ALLOWED)
        if not model.is_ready():
            raise HTTPException(503, NOT_READY)
        if waiting >= _MOST_WAITING:
            raise HTTPException(503, NOT_NOW)
        waiting += 1
        try:
            recording = await _recording_of(request)
            text = await asyncio.get_running_loop().run_in_executor(
                worker, ear.hear, recording
            )
        except CannotHear as error:
            raise HTTPException(422, str(error)) from None
        except HTTPException:
            raise
        except Exception as error:  # noqa: BLE001
            # Only its kind: Open WebUI would log the whole error, which can hold words.
            log.error("Speech was not turned into text: %s", type(error).__name__)
            raise HTTPException(503, NOT_NOW) from None
        finally:
            waiting -= 1
        # The page asks for a file name, and there is no file.
        return {"text": text, "filename": ""}

    read_aloud = next(
        route.endpoint for route in router.routes if _is(route, "/speech")
    )

    @functools.wraps(read_aloud)
    async def speech(*args: Any, **kwargs: Any) -> Any:
        response = await read_aloud(*args, **kwargs)
        if isinstance(response, FileResponse) and response.background is None:
            response.background = BackgroundTask(_forget, Path(response.path))
        return response

    router.routes[:] = [
        route
        for route in router.routes
        if not (_is(route, "/transcriptions") or _is(route, "/speech"))
    ]
    router.add_api_route("/transcriptions", transcription, methods=["POST"])
    router.add_api_route("/speech", speech, methods=["POST"])
    threading.Thread(target=look_after, args=(model,), daemon=True).start()


def _is(route: Any, path: str) -> bool:
    return getattr(route, "path", None) == path and "POST" in route.methods


def _forget(sound: Path) -> None:
    """What was read aloud, and the text it was made from."""
    for path in (sound, sound.with_suffix(".json")):
        path.unlink(missing_ok=True)


# -- in the page ----------------------------------------------------------------

_PAGE_LINES = """
		<script>
			// snflwr.ai: a browser may send sound and answers to its maker. Not here.
			for (const name of ['SpeechRecognition', 'webkitSpeechRecognition']) {
				delete window[name];
				if (name in window) {
					Object.defineProperty(window, name, { value: undefined });
				}
			}
			if ('speechSynthesis' in window) {
				const speaker = window.speechSynthesis;
				const all = speaker.getVoices.bind(speaker);
				const speak = speaker.speak.bind(speaker);
				const here = () => all().filter((voice) => voice.localService);
				// Without a voice of this computer the page must still get to speak().
				speaker.getVoices = () => (here().length ? here() : all());
				speaker.speak = (words) => {
					const english = here().filter((voice) => /^en/i.test(voice.lang));
					const voice =
						(words.voice?.localService && words.voice) ||
						english.find((one) => one.default) ||
						english[0] ||
						here()[0];
					if (!voice) {
						words.dispatchEvent(new Event('end'));
						alert('This browser has no voice of its own, so it can\u2019t read aloud here.');
						return;
					}
					words.voice = voice;
					speak(words);
				};
			}
			// An answer with help lines is read aloud only when somebody presses the button:
			// others in the room could hear it.
			document.addEventListener(
				'click',
				(event) => {
					const button = event.target.closest?.('[id^="speak-button-"]');
					if (!button || event.isTrusted) return;
					const answer = document.getElementById(
						button.id.replace('speak-button-', 'message-')
					);
					if (!answer || /\\b(988|911|800-422-4453)\\b/.test(answer.textContent)) {
						event.stopImmediatePropagation();
						event.preventDefault();
					}
				},
				true
			);
		</script>"""


def with_page_lines(page: str) -> str:
    """The page with our lines first, so that they run before any of its own."""
    if _PAGE_LINES in page:
        return page
    start, head, rest = page.partition("<head>")
    if not head or "<head>" in rest or "<script" in start:
        raise ValueError("Open WebUI's page has changed: voice_input.py doesn't fit")
    return start + head + _PAGE_LINES + rest


# -- putting it in place --------------------------------------------------------

_IN_PERMISSIONS = """

# snflwr.ai: a child has a microphone while a parent or the school allows it.
from open_webui import snflwr_voice

get_permissions = snflwr_voice.with_microphone(get_permissions)
"""

_IN_AUDIO = """

# snflwr.ai: what a child says is turned into text here, and nothing of it is kept.
from open_webui import snflwr_voice

snflwr_voice.take_over(router)
"""


def with_lines(ours: str, source: str, *needs: str) -> str:
    """One of Open WebUI's files with our lines at its end."""
    if ours in source:
        return source
    if not all(part in source for part in needs):
        raise ValueError("Open WebUI has changed: voice_input.py doesn't fit")
    return source.rstrip("\n") + "\n" + ours


def put_in_place(backend: Path = BACKEND, page: Path = PAGE) -> None:
    """Change Open WebUI's files, all or none of them."""
    permissions = backend / "utils/access_control/__init__.py"
    audio = backend / "routers/audio/__init__.py"
    changed = {
        permissions: with_lines(
            _IN_PERMISSIONS,
            permissions.read_text(encoding="utf-8"),
            "\nasync def get_permissions(\n    user_id: str,\n",
        ),
        audio: with_lines(
            _IN_AUDIO,
            audio.read_text(encoding="utf-8"),
            "\nrouter = APIRouter()",
            "\n@router.post('/transcriptions')\nasync def ",
            "\n@router.post('/speech')\nasync def ",
        ),
        page: with_page_lines(page.read_text(encoding="utf-8")),
        backend / "snflwr_voice.py": Path(__file__).read_text(encoding="utf-8"),
    }
    for path, text in changed.items():
        path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    try:
        put_in_place()
    except (OSError, ValueError) as problem:
        sys.exit(str(problem))
