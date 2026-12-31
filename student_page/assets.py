"""The files of the page. Nothing is loaded from anywhere else, and the program doesn't
start when one is missing."""

import hashlib
from pathlib import Path

from starlette.requests import Request
from starlette.responses import Response

_HERE = Path(__file__).resolve().parent
_PAGE = _HERE / "page"
_SHARED = _HERE.parent / "api" / "static"

_HTML = "text/html; charset=utf-8"
_CSS = "text/css; charset=utf-8"
_JS = "text/javascript; charset=utf-8"

# Every file that can be asked for. No other name reaches the disk.
_FILES = {
    "index.html": (_HTML, _PAGE / "index.html"),
    "page.css": (_CSS, _PAGE / "page.css"),
    "app.js": (_JS, _PAGE / "app.js"),
    "chat.js": (_JS, _PAGE / "chat.js"),
    "dialogs.js": (_JS, _PAGE / "dialogs.js"),
    "dom.js": (_JS, _PAGE / "dom.js"),
    "math.js": (_JS, _PAGE / "math.js"),
    "read-aloud.js": (_JS, _PAGE / "read-aloud.js"),
    "server.js": (_JS, _PAGE / "server.js"),
    "words.js": (_JS, _PAGE / "words.js"),
    "pictures.svg": ("image/svg+xml", _PAGE / "pictures.svg"),
    "sunflower.png": ("image/png", _SHARED / "dashboard" / "icon.png"),
    "math.woff2": ("font/woff2", _PAGE / "noto-sans-math.woff2"),
    "roboto.ttf": ("font/ttf", _SHARED / "fonts" / "Roboto-Variable.ttf"),
}


class Assets:
    def __init__(self) -> None:
        self._files = {
            name: (kind, path.read_bytes()) for name, (kind, path) in _FILES.items()
        }
        # Changes with every file, so a browser never mixes two versions of the page.
        everything = hashlib.sha256()
        for _, content in self._files.values():
            everything.update(content)
        self._version = f'"{everything.hexdigest()[:16]}"'

    async def page(self, request: Request) -> Response:
        return self._give("index.html", request)

    async def file(self, request: Request) -> Response:
        return self._give(request.path_params["file"], request)

    def _give(self, name: str, request: Request) -> Response:
        if name not in self._files:
            return Response(status_code=404)
        kept = {"ETag": self._version, "Cache-Control": "no-cache"}
        if request.headers.get("if-none-match") == self._version:
            return Response(status_code=304, headers=kept)
        kind, content = self._files[name]
        return Response(content, headers={**kept, "Content-Type": kind})
