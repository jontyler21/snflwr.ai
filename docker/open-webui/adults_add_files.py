"""Only an administrator may add files and web pages to Open WebUI, or change them.

USER_PERMISSIONS_CHAT_FILE_UPLOAD and USER_PERMISSIONS_CHAT_WEB_UPLOAD take the buttons
away from children. Open WebUI's server does not look at them, so it has to be told.
Reading stays as it was: a drawing that the tutor's program made is a file of the child.
snflwr-api deletes a child's files as the administrator (core/chat_page_copy.py).

Run before Open WebUI starts, in every kind of install: docker/open-webui/Dockerfile,
docker/compose/docker-compose.yml, frontend/open-webui/docker-compose.yaml and
enterprise/k8s/open-webui-deployment.yaml, which holds a copy. It adds a few lines to the
end of two of Open WebUI's files, and does nothing the second time.
"""

import sys
from pathlib import Path

ROUTERS = Path("/app/backend/open_webui/routers")
FILES = ("files.py", "retrieval.py")

OURS = """

# snflwr.ai: only an administrator may add or change files and web pages.
for _route in router.routes:
    if not _route.methods <= {'GET', 'HEAD', 'OPTIONS'}:
        _route.dependencies.append(Depends(get_admin_user))
"""


def for_adults(source: str) -> str:
    """One of Open WebUI's files with our lines at its end."""
    if OURS in source:
        return source
    if "\nrouter = APIRouter()" not in source or "get_admin_user" not in source:
        raise ValueError("Open WebUI has changed: adults_add_files.py doesn't fit")
    return source.rstrip("\n") + "\n" + OURS


if __name__ == "__main__":
    try:
        for name in FILES:
            path = ROUTERS / name
            path.write_text(
                for_adults(path.read_text(encoding="utf-8")), encoding="utf-8"
            )
    except (OSError, ValueError) as error:
        sys.exit(str(error))
