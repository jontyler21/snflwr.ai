"""Lets the voice server of docker-compose.tier1.yml read answers aloud.

Open WebUI reads the AUDIO_TTS_ settings at its very first start and then keeps its own
copy. deploy.sh makes that first start without the voice server, so its settings would never
count. Our lines take them over at each start while the voice server is part of the stack,
and take them back when it is gone. Any other choice of an administrator stays.

Run once, when the home stack's image is built (Dockerfile). It adds a few lines to the end
of Open WebUI's config.py, and does not add them a second time.
"""

import sys
from pathlib import Path

CONFIG = Path("/app/backend/open_webui/config.py")

OURS = """

# snflwr.ai: the voice server of docker-compose.tier1.yml reads aloud while it is there.
_VOICE_SERVER = 'http://snflwr-voice:8000/v1'
_VOICE_ADDRESS = 'audio.tts.openai.api_base_url'
_VOICE_SETTINGS = (
    _VOICE_ADDRESS,
    'audio.tts.openai.api_key',
    'audio.tts.engine',
    'audio.tts.model',
    'audio.tts.voice',
)
_seed_without_the_voice = seed_registered_defaults


async def seed_registered_defaults():
    await _seed_without_the_voice()
    if _VOICE_SERVER in (DEFAULT_CONFIG[_VOICE_ADDRESS], await Config.get(_VOICE_ADDRESS)):
        await Config.upsert({name: DEFAULT_CONFIG[name] for name in _VOICE_SETTINGS})
"""

NEEDS = (
    "\nasync def seed_registered_defaults():",
    "\nDEFAULT_CONFIG = {",
    "\n    'audio.tts.openai.api_base_url': ",
    "\n    'audio.tts.openai.api_key': ",
    "\n    'audio.tts.engine': ",
    "\n    'audio.tts.model': ",
    "\n    'audio.tts.voice': ",
    "import Config\n",
)


def with_the_voice(source: str) -> str:
    """config.py with our lines at its end."""
    if OURS in source:
        return source
    if not all(part in source for part in NEEDS):
        raise ValueError("Open WebUI has changed: read_aloud.py doesn't fit")
    return source.rstrip("\n") + "\n" + OURS


if __name__ == "__main__":
    try:
        CONFIG.write_text(
            with_the_voice(CONFIG.read_text(encoding="utf-8")), encoding="utf-8"
        )
    except (OSError, ValueError) as error:
        sys.exit(str(error))
