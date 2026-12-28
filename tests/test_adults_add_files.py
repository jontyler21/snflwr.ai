"""Only an administrator adds files and web pages to the chat page.

The buttons were off for children, and Open WebUI's server took the requests all the same
(found on 2026-12-28). Tried against the real Open WebUI 0.14.3 and 0.11.3: a child gets
401, can still read what the tutor drew, and an administrator can do everything.
"""

import importlib.util
from pathlib import Path

import pytest
import yaml
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "docker/open-webui/adults_add_files.py"
_SPEC = importlib.util.spec_from_file_location("adults_add_files", SCRIPT)
adults_add_files = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(adults_add_files)

# Built like Open WebUI's own files.
SOURCE = """from auth import get_admin_user, get_verified_user

router = APIRouter()


@router.get('/{id}/content')
def read(id: str, user=Depends(get_verified_user)):
    return 'a drawing'


@router.post('/')
def upload(user=Depends(get_verified_user)):
    return 'uploaded'


@router.delete('/{id}')
def delete(id: str, user=Depends(get_verified_user)):
    return 'deleted'
"""


def _page(source):
    def get_verified_user(role: str = Header()):
        return role

    def get_admin_user(role: str = Header()):
        if role != "admin":
            raise HTTPException(401)
        return role

    names = {
        "APIRouter": APIRouter,
        "Depends": Depends,
        "get_admin_user": get_admin_user,
        "get_verified_user": get_verified_user,
    }
    exec(source.partition("\n")[2], names)  # nosec B102 - the text above
    app = FastAPI()
    app.include_router(names["router"], prefix="/api/v1/files")
    return TestClient(app)


def _asks(page, role):
    return [
        page.request(method, "/api/v1/files" + path, headers={"role": role}).status_code
        for method, path in (("GET", "/1/content"), ("POST", "/"), ("DELETE", "/1"))
    ]


def test_a_child_reads_and_an_administrator_also_writes():
    assert _asks(_page(SOURCE), "user") == [200, 200, 200]  # as Open WebUI has it
    page = _page(adults_add_files.for_adults(SOURCE))
    assert _asks(page, "user") == [200, 401, 401]
    assert _asks(page, "admin") == [200, 200, 200]


def test_a_second_start_changes_nothing():
    once = adults_add_files.for_adults(SOURCE)
    assert adults_add_files.for_adults(once) == once


@pytest.mark.parametrize("gone", ["router = APIRouter()", "get_admin_user, "])
def test_a_version_that_we_do_not_know_does_not_start(gone):
    with pytest.raises(ValueError, match="has changed"):
        adults_add_files.for_adults(SOURCE.replace(gone, ""))


@pytest.mark.parametrize(
    "stack",
    ["docker/compose/docker-compose.yml", "frontend/open-webui/docker-compose.yaml"],
)
def test_every_compose_install_runs_it_first(stack):
    services = yaml.safe_load((ROOT / stack).read_text(encoding="utf-8"))["services"]
    (page,) = [s for s in services.values() if "open-webui:" in s.get("image", "")]
    inside = "/snflwr/adults_add_files.py"
    (mount,) = [v for v in page["volumes"] if v.endswith(f":{inside}:ro")]
    assert ((ROOT / stack).parent / mount.split(":")[0]).resolve() == SCRIPT
    before, _, _after = page["command"][-1].partition("exec bash ")
    assert f"python {inside} && " in before


def test_the_home_image_has_it():
    dockerfile = (ROOT / "docker/open-webui/Dockerfile").read_text(encoding="utf-8")
    assert "RUN python /tmp/adults_add_files.py" in dockerfile


def test_kubernetes_runs_the_same_script():
    text = (ROOT / "enterprise/k8s/open-webui-deployment.yaml").read_text("utf-8")
    documents = {
        (d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(text)
    }
    scripts = documents["ConfigMap", "open-webui-scripts"]["data"]
    assert scripts["adults_add_files.py"] == SCRIPT.read_text(encoding="utf-8")
    pod = documents["Deployment", "open-webui"]["spec"]["template"]["spec"]
    page = next(c for c in pod["containers"] if c["name"] == "open-webui")
    assert page["command"][-1] == (
        "python /snflwr/adults_add_files.py && exec bash start.sh"
    )
    (mount,) = [m for m in page["volumeMounts"] if m["mountPath"] == "/snflwr"]
    (volume,) = [v for v in pod["volumes"] if v["name"] == mount["name"]]
    assert volume["configMap"]["name"] == "open-webui-scripts"
