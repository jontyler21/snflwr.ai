"""The whiteboard talks to nobody but this server (docker/whiteboard).

Excalidraw's program is made for its maker's public website, which has services of its own.
prepare.sh and nginx.conf leave a page that needs none of them. Tried in a real browser: no
request leaves, and a drawing survives a reload.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

FOLDER = Path(__file__).resolve().parents[1] / "docker/whiteboard"

# The places in Excalidraw's program that prepare.sh changes, as they are there.
PROGRAM = (
    'const a=function(t){return"/"+t};const u=`v`;'
    'if("serviceWorker"in navigator)go();'
    'f("ASSETS_FALLBACK_URL",`https://esm.sh/${u}`);'
)
PAGE = """<script src="https://counter.example/visits.js"></script>
<script type="module" crossorigin src="/assets/index-Ab_1-x.js"></script>
<link rel="stylesheet" crossorigin href="/assets/index-Cd2.css">
"""


def _policy() -> dict:
    text = (FOLDER / "nginx.conf").read_text(encoding="utf-8")
    header = re.search(r'Content-Security-Policy "([^"]+)" always;', text)
    assert header
    rules = (rule.split() for rule in header[1].split(";") if rule.strip())
    return {name: sources for name, *sources in rules}


def test_the_browser_refuses_every_other_server():
    policy = _policy()
    assert policy["default-src"] == ["'none'"]
    assert policy["form-action"] == ["'none'"]
    own = {"'self'", "'none'", "data:", "blob:", "'wasm-unsafe-eval'"}
    for name, sources in policy.items():
        allowed = own | ({"'unsafe-inline'"} if name == "style-src" else set())
        assert set(sources) <= allowed, name


def test_the_policy_is_on_every_answer():
    """nginx drops the headers of a server when a location sets one of its own."""
    text = (FOLDER / "nginx.conf").read_text(encoding="utf-8")
    assert "add_header" not in text[text.index("    location /") :]


def test_the_page_loads_nothing_from_elsewhere():
    page = (FOLDER / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"""(src|href)=["'](https?:)?//""", page)
    # Relative, so that it also opens under /whiteboard at the home address.
    assert not re.search(r"""(src|href)=["']/""", page)


def test_the_version_is_fixed():
    text = (FOLDER / "Dockerfile").read_text(encoding="utf-8")
    images = re.findall(r"^FROM (\S+)", text, re.MULTILINE)
    assert re.fullmatch(r"excalidraw/excalidraw@sha256:[0-9a-f]{64}", images[0])
    assert re.fullmatch(r"nginx:\d+\.\d+\.\d+-alpine", images[1])


def _prepare(tmp_path, program=PROGRAM):
    app = tmp_path / "app"
    (app / "assets").mkdir(parents=True)
    (app / "index.html").write_text(PAGE, encoding="utf-8")
    (app / "assets/index-Ab_1-x.js").write_text(program, encoding="utf-8")
    (app / "assets/index-Cd2.css").write_text(
        "@font-face{src:url(https://excalidraw.nyc3.cdn.digitaloceanspaces.com/oss/fonts/a.woff2)}",
        encoding="utf-8",
    )
    done = subprocess.run(
        ["sh", str(FOLDER / "prepare.sh"), str(app), str(FOLDER)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return app, done


needs_sh = pytest.mark.skipif(
    shutil.which("sh") is None or shutil.which("sed") is None, reason="needs a shell"
)


@needs_sh
def test_the_build_takes_out_what_calls_outside(tmp_path):
    app, done = _prepare(tmp_path)
    assert done.returncode == 0, done.stderr
    page = (app / "index.html").read_text(encoding="utf-8")
    assert "counter.example" not in page
    assert "assets/index-Ab_1-x.js" in page and "assets/index-Cd2.css" in page
    assert "@SCRIPT@" not in page and "@STYLE@" not in page
    program = (app / "assets/index-Ab_1-x.js").read_text(encoding="utf-8")
    assert "import.meta.url" in program
    assert '"serviceWorker"in navigator' not in program
    assert "window.EXCALIDRAW_ASSET_PATH||" in program
    style = (app / "assets/index-Cd2.css").read_text(encoding="utf-8")
    assert "url(../fonts/a.woff2)" in style


@needs_sh
@pytest.mark.parametrize("part", ['"/"+t', '"serviceWorker"', "https://esm.sh/"])
def test_the_build_stops_when_the_program_has_changed(tmp_path, part):
    _, done = _prepare(tmp_path, PROGRAM.replace(part, "other"))
    assert done.returncode != 0
    assert "prepare.sh: expected in one file" in done.stderr
