"""Only an administrator may add files and web pages to Open WebUI, or change them.

USER_PERMISSIONS_CHAT_FILE_UPLOAD and USER_PERMISSIONS_CHAT_WEB_UPLOAD take the buttons
away from children. Open WebUI's server does not look at them, so it has to be told.
Reading stays as it was: a drawing that the tutor's program made is a file of the child.
snflwr-api deletes a child's files as the administrator (core/chat_page_copy.py).

Open WebUI reads the USER_PERMISSIONS_ settings at its very first start and then keeps its
own copy. Our lines turn off at each start what they turn off, so that an upgrade gets it
too. What an administrator turned off there stays off.

It also empties the folder where Open WebUI puts sound files, which nothing needs later.

Run before Open WebUI starts, in every kind of install: docker/open-webui/Dockerfile,
docker/compose/docker-compose.yml, frontend/open-webui/docker-compose.yaml and
enterprise/k8s/open-webui-deployment.yaml, which holds a copy. It adds a few lines to the
end of three of Open WebUI's files, and does not add them a second time.
"""

import shutil
import sys
from pathlib import Path

ROUTERS = Path("/app/backend/open_webui/routers")
FILES = ("files.py", "retrieval.py")
CONFIG = Path("/app/backend/open_webui/config.py")
SOUND_FILES = Path("/app/backend/data/cache/audio")

OURS = """

# snflwr.ai: only an administrator may add or change files and web pages.
for _route in router.routes:
    if not _route.methods <= {'GET', 'HEAD', 'OPTIONS'}:
        _route.dependencies.append(Depends(get_admin_user))
"""


TURNED_OFF = """

# snflwr.ai: what the installation turns off for children is off, whatever was stored.
def _without_what_is_off(stored, shipped):
    if not isinstance(shipped, dict):
        return stored if shipped else False
    stored = stored if isinstance(stored, dict) else {}
    return {
        **stored,
        **{
            name: _without_what_is_off(stored.get(name, value), value)
            for name, value in shipped.items()
        },
    }


_seed_as_open_webui_does = seed_registered_defaults


async def seed_registered_defaults():
    await _seed_as_open_webui_does()
    stored = await Config.get('user.permissions')
    await Config.upsert(
        {'user.permissions': _without_what_is_off(stored, DEFAULT_USER_PERMISSIONS)}
    )
"""


def _with(ours: str, source: str, *needs: str) -> str:
    """One of Open WebUI's files with our lines at its end."""
    if ours in source:
        return source
    if not all(part in source for part in needs):
        raise ValueError("Open WebUI has changed: adults_add_files.py doesn't fit")
    return source.rstrip("\n") + "\n" + ours


def for_adults(source: str) -> str:
    """files.py or retrieval.py, writing for administrators only."""
    return _with(OURS, source, "\nrouter = APIRouter()", "get_admin_user")


def turned_off(source: str) -> str:
    """config.py, which turns off at each start what the settings turn off."""
    return _with(
        TURNED_OFF,
        source,
        "\nasync def seed_registered_defaults():",
        "\nDEFAULT_USER_PERMISSIONS = {",
        "\n    'user.permissions': ",
        "import Config\n",
    )


if __name__ == "__main__":
    try:
        for name in FILES:
            path = ROUTERS / name
            path.write_text(
                for_adults(path.read_text(encoding="utf-8")), encoding="utf-8"
            )
        CONFIG.write_text(
            turned_off(CONFIG.read_text(encoding="utf-8")), encoding="utf-8"
        )
        if SOUND_FILES.exists():
            shutil.rmtree(SOUND_FILES)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
