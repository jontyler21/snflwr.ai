"""An upgrade of the chat page leaves no copy of the children's chats behind.

`scripts/guarded_upgrade.sh` used to keep a snapshot of webui.db in the /tmp of the
computer after every upgrade, for good. These tests run the real script. Docker is
replaced by a small program that keeps the container's files in folders.
"""

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# HOME_OF_FAKE/data is the volume, HOME_OF_FAKE/tmp is the container's /tmp.
_DOCKER = r"""#!{python}
import os, pathlib, re, shutil, subprocess, sys

home = pathlib.Path(os.environ["FAKE_HOME"])
args = sys.argv[1:]
with open(home / "calls", "a") as log:
    log.write(" ".join(args)[:600] + "\n")


def here(text):
    # The same text, with folders of the container replaced by ours.
    text = text.split("snflwr-frontend:")[-1]
    ours = {"/app/backend/data": str(home / "data"), "/tmp/": f"{home}/tmp/"}
    return re.sub("|".join(ours), lambda found: ours[found.group()], text)


def tag():
    env = (home / "repo/.env.home").read_text()
    return env.rpartition("OWU_IMAGE_TAG=")[2].splitlines()[0]


def change(statement):
    subprocess.run([sys.executable, "-c",
        "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
        "c.execute(sys.argv[2]); c.commit()",
        str(home / "data/webui.db"), statement], check=True)


def changed():
    return b"newer" in (home / "data/webui.db").read_bytes()


line = " ".join(args)
if args[0] == "inspect":
    cards = os.environ.get("GRAPHICS_CARDS", "0")
    print(cards if "DeviceRequests" in line else "healthy")
elif args[0] == "cp":
    if args[1].startswith("snflwr-frontend:"):
        shutil.copy(here(args[1]), args[2])
    elif args[2].startswith("snflwr-frontend:"):
        shutil.copy(args[1], here(args[2]))
elif args[0] == "compose":
    # The newer version changes the database as soon as it runs.
    if "up" in args and "--no-start" not in args and tag() == "v2" and not changed():
        change("ALTER TABLE chat ADD COLUMN newer")
    # An older version can't use the newer database, so the newer one changes it back.
    if "downgrade shape1" in line:
        if os.environ.get("CHANGING_BACK_FAILS"):
            sys.exit(1)
        change("ALTER TABLE chat DROP COLUMN newer")
elif args[0] == "run" and "alembic" in line:
    newer = "snflwr-open-webui:v2" in line
    if "history" in line:
        print("shape1 -> shape2 (head), add a column" if newer else "")
        print("<base> -> shape1" + ("" if newer else " (head)") + ", first")
    else:
        print("shape2 (head)" if newer else "shape1 (head)")
elif args[0] == "run":
    if os.environ.get("RESTORE_FAILS"):
        sys.exit(1)
    i = args.index("restore")
    done = subprocess.run([sys.executable, os.environ["SNAPSHOT_TOOL"], "restore",
                           here(args[i + 1]), here(args[i + 2])])
    sys.exit(done.returncode)
elif "OLLAMA_DEFAULT_MODEL" in line:
    print("" if os.environ.get("NO_MODEL") else "snflwr.ai-31b")
elif "ollama list" in line:
    print("NAME" if os.environ.get("NO_MODEL") else "NAME\nsnflwr.ai-31b:latest")
elif "get_plan" in line:
    sys.exit(0 if os.environ.get("TUTORING_OFF") else 1)
elif "/api/tags" in line and os.environ.get("NO_MODEL"):
    sys.exit(4)
elif "owui_db_snapshot.py" in line:
    i = args.index("python")
    done = subprocess.run([sys.executable, *map(here, args[i + 1:])])
    sys.exit(done.returncode)
elif "check_chat_page_access.py" in line:
    sys.exit(int(os.environ.get("ACCESS", "0")))
elif "snflwr_chat_db" in line:
    print("encrypted")
elif "python -c" in line:  # does the new version work?
    sys.exit(1 if tag() == "v2" and os.environ.get("NEW_VERSION_FAILS") else 0)
elif args[0] == "exec" and ("sh" in args or "rm" in args or "ls" in args):
    i = next(n for n, a in enumerate(args) if a in ("sh", "rm", "ls"))
    done = subprocess.run([here(a) for a in args[i:]])
    sys.exit(done.returncode)
"""


@pytest.fixture
def upgrade(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    for name in ("guarded_upgrade.sh", "owui_db_snapshot.py"):
        shutil.copy(ROOT / "scripts" / name, repo / "scripts" / name)
    (repo / "scripts/home_setup.py").write_text("")
    (repo / ".env.home").write_text("OWU_IMAGE_TAG=v1\n")
    for folder in ("data", "tmp", "host-tmp", "bin"):
        (tmp_path / folder).mkdir()
    docker = tmp_path / "bin/docker"
    docker.write_text(_DOCKER.replace("{python}", sys.executable))
    (tmp_path / "bin/curl").write_text("#!/bin/sh\nexit 0\n")
    for program in (tmp_path / "bin").iterdir():
        program.chmod(0o755)
    chats = sqlite3.connect(tmp_path / "data/webui.db")
    chats.execute("CREATE TABLE chat (said TEXT)")
    chats.execute("INSERT INTO chat VALUES ('I like volcanoes')")
    chats.commit()
    chats.close()

    def run(target="v2", **settings):
        return subprocess.run(
            ["bash", str(repo / "scripts/guarded_upgrade.sh"), "owui", target],
            env={
                "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                "FAKE_HOME": str(tmp_path),
                "TMPDIR": str(tmp_path / "host-tmp"),
                "SNAPSHOT_TOOL": str(repo / "scripts/owui_db_snapshot.py"),
                **settings,
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60,
            check=False,
        )

    run.folder = tmp_path
    return run


def _copies(folder):
    """Every file that holds the chats, except the database itself."""
    return [
        str(path.relative_to(folder))
        for path in folder.rglob("*")
        if path.is_file()
        and b"volcanoes" in path.read_bytes()
        and path != folder / "data/webui.db"
    ]


def _chat(folder):
    chats = sqlite3.connect(folder / "data/webui.db")
    try:
        columns = [c[1] for c in chats.execute("PRAGMA table_info(chat)")]
        return columns, chats.execute("SELECT said FROM chat").fetchall()
    finally:
        chats.close()


def test_nothing_is_left_after_a_good_upgrade(upgrade):
    result = upgrade()
    assert result.returncode == 0, result.stdout
    assert _chat(upgrade.folder) == (["said", "newer"], [("I like volcanoes",)])
    assert _copies(upgrade.folder) == []


def test_nothing_is_left_after_going_back(upgrade):
    result = upgrade(NEW_VERSION_FAILS="1")
    assert result.returncode == 1
    assert "service restored" in result.stdout, result.stdout
    assert _chat(upgrade.folder) == (["said"], [("I like volcanoes",)])
    assert _copies(upgrade.folder) == []


def test_a_copy_that_is_still_needed_is_kept_and_named(upgrade):
    result = upgrade(NEW_VERSION_FAILS="1", RESTORE_FAILS="1")
    assert result.returncode == 1
    [copy] = _copies(upgrade.folder)
    assert copy.startswith("data/")  # beside the database, never on the computer
    assert f"/app/backend/{copy}" in result.stdout


def test_a_copy_kept_by_an_earlier_upgrade_is_named_and_not_deleted(upgrade):
    # Also when both upgrades start in the same second.
    clock = upgrade.folder / "bin/date"
    clock.write_text("#!/bin/sh\necho 20261224-155143\n")
    clock.chmod(0o755)
    upgrade(NEW_VERSION_FAILS="1", RESTORE_FAILS="1")
    kept = _copies(upgrade.folder)
    result = upgrade()
    assert result.returncode == 0, result.stdout
    assert _copies(upgrade.folder) == kept
    assert kept[0] in result.stdout


def _version(folder):
    return (folder / "repo/.env.home").read_text().strip()


def test_going_back_to_an_older_version_keeps_the_chats_written_since(upgrade):
    upgrade()
    chats = sqlite3.connect(upgrade.folder / "data/webui.db")
    chats.execute("INSERT INTO chat (said) VALUES ('written since')")
    chats.commit()
    chats.close()
    result = upgrade("v1")
    assert result.returncode == 0, result.stdout
    assert _version(upgrade.folder) == "OWU_IMAGE_TAG=v1"
    assert _chat(upgrade.folder) == (
        ["said"],
        [("I like volcanoes",), ("written since",)],
    )
    assert _copies(upgrade.folder) == []


def test_the_newer_version_stays_when_going_back_does_not_work(upgrade):
    upgrade()
    (upgrade.folder / "calls").unlink()
    result = upgrade("v1", CHANGING_BACK_FAILS="1")
    assert result.returncode == 1
    assert "service restored" in result.stdout, result.stdout
    assert _version(upgrade.folder) == "OWU_IMAGE_TAG=v2"
    # The older version was never started on a database that it can't read.
    calls = (upgrade.folder / "calls").read_text()
    assert calls.index("downgrade shape1") < calls.index(" up ")
    assert _copies(upgrade.folder) == []


@pytest.mark.parametrize("access,kept", [("0", "v2"), ("3", "v2"), ("1", "v1")])
def test_a_version_that_snflwr_cannot_sign_in_to_is_not_kept(upgrade, access, kept):
    """Nothing could delete a child's chats there. 3: no administrator yet."""
    upgrade(ACCESS=access)
    assert _version(upgrade.folder) == f"OWU_IMAGE_TAG={kept}"


def test_a_computer_that_cannot_run_the_tutor_gets_the_new_chat_page(upgrade):
    result = upgrade(NO_MODEL="1", TUTORING_OFF="1")
    assert result.returncode == 0, result.stdout
    assert _version(upgrade.folder) == "OWU_IMAGE_TAG=v2"


def test_no_model_is_a_fault_where_the_tutor_is_on(upgrade):
    result = upgrade(NO_MODEL="1")
    assert "returned no models" in result.stdout
    assert _version(upgrade.folder) == "OWU_IMAGE_TAG=v1"


@pytest.mark.parametrize("cards,asked_for", [("0", False), ("1", True)])
def test_a_graphics_card_is_asked_for_only_where_ollama_has_one(
    upgrade, cards, asked_for
):
    """Docker can't start Ollama with a card that isn't there, and then no chat page."""
    result = upgrade(GRAPHICS_CARDS=cards)
    assert result.returncode == 0, result.stdout
    calls = (upgrade.folder / "calls").read_text().splitlines()
    started = [call for call in calls if call.startswith("compose") and " up " in call]
    assert started
    assert all(("gpu.yml" in call) is asked_for for call in started)


def test_deploy_names_every_old_copy_in_tmp(tmp_path):
    """Version 1.2.0 left encrypted ones, and older versions readable ones."""
    script = (ROOT / "deploy.sh").read_text()
    start = script.index("# Upgrades by earlier releases left copies")
    block = script[start : script.index("# --- Owner account ---", start)]
    names = [f"snflwr-owui-webui.db.pre-upgrade.{n}.bak" for n in (1, 2)]
    (tmp_path / names[0]).write_text("SQLite format 3")
    (tmp_path / names[1]).write_text("encrypted")

    def run():
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", 'warn() { echo "$*"; }\n' + block],
            env={"PATH": os.environ["PATH"], "TMPDIR": str(tmp_path)},
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    assert all(name in run() for name in names)
    for name in names:
        (tmp_path / name).unlink()
    assert run() == ""
