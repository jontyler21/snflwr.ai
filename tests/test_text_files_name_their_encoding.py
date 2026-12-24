"""Windows reads and writes text in its own encoding unless told otherwise.

The tutor's instructions, the pages and .env are UTF-8. Read without saying so, the
Modelfile raised UnicodeDecodeError on Windows, so no home there could have had a
tutor, and the same mistake never shows on Linux, where all other tests run.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = (
    "api",
    "core",
    "database",
    "installer",
    "launcher",
    "safety",
    "storage",
    "tasks",
    "utils",
)


def _sources():
    yield from ROOT.glob("*.py")
    for folder in SHIPPED:
        yield from (ROOT / folder).rglob("*.py")


def _mode(call: ast.Call, position: int) -> str:
    given = next((k.value for k in call.keywords if k.arg == "mode"), None)
    if given is None and len(call.args) > position:
        given = call.args[position]
    if given is None:
        return "r"
    return given.value if isinstance(given, ast.Constant) else ""


def _forgets_the_encoding(call: ast.Call) -> bool:
    if any(k.arg in ("encoding", None) for k in call.keywords):
        return False
    name = call.func
    if _shows_what_ollama_wrote(call):
        return True
    if isinstance(name, ast.Name) and name.id == "open":
        return "b" not in _mode(call, 1)
    if not isinstance(name, ast.Attribute):
        return False
    if name.attr == "read_text":
        return not call.args
    if name.attr == "write_text":
        return len(call.args) < 2
    if name.attr == "fdopen":
        return "b" not in _mode(call, 1)
    if name.attr == "NamedTemporaryFile":
        given = any(k.arg == "mode" for k in call.keywords) or bool(call.args)
        return given and "b" not in _mode(call, 0)
    return False


def _shows_what_ollama_wrote(call: ast.Call) -> bool:
    """Its progress marks are UTF-8, and some can't be read in Windows' encoding."""
    if not call.args or not isinstance(call.args[0], ast.List):
        return False
    program = call.args[0].elts[:1]
    as_text = any(k.arg == "text" for k in call.keywords)
    return as_text and [getattr(p, "value", None) for p in program] == ["ollama"]


def _calls(source: str):
    return (node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call))


@pytest.mark.parametrize(
    "source, forgets",
    [
        ("open(p)", True),
        ("open(p, 'w')", True),
        ("open(p, mode='a')", True),
        ("os.fdopen(fd, 'w')", True),
        ("p.read_text()", True),
        ("p.write_text(t)", True),
        ("open(p, 'rb')", False),
        ("open(p, 'w', encoding='utf-8')", False),
        ("os.fdopen(fd, 'wb')", False),
        ("p.read_text('utf-8')", False),
        ("p.write_text(t, encoding='utf-8')", False),
        ("os.open(p, flags)", False),
        ("tempfile.NamedTemporaryFile(mode='w')", True),
        ("tempfile.NamedTemporaryFile(suffix='.db')", False),
        ("subprocess.run(['ollama', 'list'], text=True)", True),
        ("subprocess.run(['ollama', 'list'], text=True, encoding='utf-8')", False),
        ("subprocess.run(['ollama', 'pull', m], check=True)", False),
    ],
)
def test_the_check_itself(source, forgets):
    assert any(map(_forgets_the_encoding, _calls(source))) is forgets


def test_every_text_file_names_its_encoding():
    found = [
        f"{path.relative_to(ROOT)}:{call.lineno}"
        for path in _sources()
        for call in _calls(path.read_text(encoding="utf-8"))
        if _forgets_the_encoding(call)
    ]
    assert not found, "say encoding='utf-8' here:\n" + "\n".join(found)


@pytest.mark.parametrize(
    "script", [p.name for p in ROOT.iterdir() if p.suffix in (".bat", ".ps1")]
)
def test_windows_scripts_are_plain_ascii(script):
    """Windows PowerShell 5.1 reads a long dash as a closing quote, and stops."""
    text = (ROOT / script).read_text(encoding="utf-8")
    odd = [n for n, line in enumerate(text.splitlines(), 1) if not line.isascii()]
    assert not odd, f"{script}, lines {odd}"


def test_windows_scripts_read_the_settings_as_utf8():
    """.env holds the data folder, and a Windows user name can have an accent."""
    batch = (ROOT / "START_SNFLWR.bat").read_text(encoding="utf-8")
    first_use = batch.index("python -c")
    assert batch.index("chcp 65001") < first_use
    assert batch.index('set "PYTHONUTF8=1"') < first_use

    shell = (ROOT / "start_snflwr.ps1").read_text(encoding="utf-8")
    first_use = shell.index("python -c")
    assert shell.index("[Console]::OutputEncoding") < first_use
    assert shell.index('$env:PYTHONUTF8 = "1"') < first_use
    assert 'Get-Content ".env" -Encoding UTF8' in shell


def test_batch_files_get_windows_line_ends():
    """cmd can miss a label that goto looks for in a file with Unix line ends."""
    rules = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "*.bat text eol=crlf" in rules
