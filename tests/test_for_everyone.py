"""What docker/open-webui/for_everyone.py changes in the chat page, and that every install
runs it. tests/test_for_everyone_e2e.py tries its lines in a browser.
"""

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "docker/open-webui/for_everyone.py"
_SPEC = importlib.util.spec_from_file_location("for_everyone", SCRIPT)
for_everyone = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(for_everyone)

PAGE = "<!doctype html>\n<html><head><title>x</title></head><body></body></html>\n"
PROGRAM = "message-listitem response-content-container chat-user katex-html"


def test_our_lines_come_before_everything_that_the_page_draws():
    page = for_everyone.with_page_lines(PAGE)
    assert page.index("for_everyone.py") < page.index("<title>")
    assert page.replace(for_everyone._PAGE_LINES, "") == PAGE


def test_running_it_again_changes_nothing():
    page = for_everyone.with_page_lines(PAGE)
    assert for_everyone.with_page_lines(page) == page


def test_newer_lines_take_the_place_of_older_ones():
    """Two sets of lines would say every answer twice."""
    older = for_everyone.with_page_lines(PAGE).replace("LOOK_AGAIN_MS = 400", "X = 1")
    assert for_everyone.with_page_lines(older) == for_everyone.with_page_lines(PAGE)


@pytest.mark.parametrize("page", ["", "<head><head>", "<script></script><head>"])
def test_another_page_is_refused(page):
    with pytest.raises(ValueError):
        for_everyone.with_page_lines(page)


def _open_webui(tmp_path, program=PROGRAM):
    build = tmp_path / "build"
    (build / "_app/immutable").mkdir(parents=True)
    (build / "index.html").write_text(PAGE, "utf-8")
    first, _, rest = program.partition(" ")
    (build / "_app/immutable/one.js").write_text(first, "utf-8")
    (build / "_app/immutable/two.js").write_text(rest, "utf-8")
    return build


def test_the_page_is_changed(tmp_path):
    build = _open_webui(tmp_path)
    for_everyone.put_in_place(build)
    assert "snflwr-said" in (build / "index.html").read_text("utf-8")


@pytest.mark.parametrize("gone", PROGRAM.split())
def test_a_page_built_differently_stops_the_start(tmp_path, gone):
    """Better no chat page than answers that nobody hears. Nothing is half changed."""
    build = _open_webui(tmp_path, PROGRAM.replace(gone, "other"))
    with pytest.raises(ValueError, match=gone):
        for_everyone.put_in_place(build)
    assert (build / "index.html").read_text("utf-8") == PAGE


@pytest.mark.parametrize(
    "stack",
    ["docker/compose/docker-compose.yml", "frontend/open-webui/docker-compose.yaml"],
)
def test_every_compose_install_runs_it_first(stack):
    services = yaml.safe_load((ROOT / stack).read_text(encoding="utf-8"))["services"]
    (page,) = [s for s in services.values() if "open-webui:" in s.get("image", "")]
    inside = "/snflwr/for_everyone.py"
    (mount,) = [v for v in page["volumes"] if v.endswith(f":{inside}:ro")]
    assert ((ROOT / stack).parent / mount.split(":")[0]).resolve() == SCRIPT
    assert f"python {inside} && " in page["command"][-1].partition("exec bash ")[0]


def test_the_home_image_has_it():
    dockerfile = (ROOT / "docker/open-webui/Dockerfile").read_text(encoding="utf-8")
    assert "COPY for_everyone.py /snflwr/for_everyone.py" in dockerfile
    assert "RUN python /snflwr/for_everyone.py" in dockerfile


def test_kubernetes_has_the_same_script():
    text = (ROOT / "enterprise/k8s/open-webui-deployment.yaml").read_text("utf-8")
    (scripts,) = [
        d["data"]
        for d in yaml.safe_load_all(text)
        if d["kind"] == "ConfigMap" and "for_everyone.py" in d["data"]
    ]
    assert scripts["for_everyone.py"] == SCRIPT.read_text(encoding="utf-8")
