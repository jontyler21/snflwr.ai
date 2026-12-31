"""scripts/remove_snflwr.py removes an install completely, and nothing else.

A stand-in for the ``docker`` program keeps containers, volumes, networks and images in
memory and refuses what the real one refuses. scripts/ci/removal_drill.py removes a home and a
school server on real containers (.github/workflows/dr-drill.yml).
"""

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker" / "compose"

_spec = importlib.util.spec_from_file_location(
    "remove_snflwr", ROOT / "scripts" / "remove_snflwr.py"
)
remove_snflwr = importlib.util.module_from_spec(_spec)
import sys  # noqa: E402

sys.modules["remove_snflwr"] = remove_snflwr
_spec.loader.exec_module(remove_snflwr)

INSTALLED = "2026-11-01T10:00:00Z"
MUCH_LATER = "2026-12-20T10:00:00Z"
LONG_BEFORE = "2025-03-01T10:00:00Z"

HOME = {
    "snflwr-api": ["snflwr-home-data", "snflwr-vault-data", "snflwr-home-logs"],
    "snflwr-frontend": ["open-webui-data"],
    "snflwr-chat-sessions": ["chat-sessions-data"],
    "snflwr-ollama": ["ollama-data"],
    "snflwr-gateway": ["snflwr-gateway-data"],
    "snflwr-backup-cron": ["snflwr-home-data", "open-webui-data"],
}
SCHOOL = {
    "snflwr-api": ["snflwr-data", "snflwr-vault-data", "snflwr-logs"],
    "snflwr-frontend": ["open-webui-data"],
    "snflwr-db": ["postgres-data", "postgres-tls"],
    "snflwr-redis": ["redis-data"],
    "snflwr-celery-worker": ["snflwr-data", "snflwr-backups"],
    "snflwr-ollama": ["ollama-data"],
    "snflwr-nginx": [],
}


class FakeDocker(remove_snflwr.Docker):
    def __init__(self):
        self.containers, self.volumes, self.networks = {}, {}, {}
        self.images = set()
        self.calls = []
        self.refuse = {}  # name: what docker says
        self.remote_files = []

    def install(self, services, project="compose", made=INSTALLED):
        for name, volumes in services.items():
            for key in volumes:
                self.volume(key, project, made)
            self.container(name, [f"{project}_{v}" for v in volumes], project)
        self.network("snflwr-frontend-net", project)
        self.images |= {"snflwr-api:latest", "snflwr-api:rollback-20261201-100000"}

    def volume(self, key, project="compose", made=INSTALLED, labels=None):
        self.volumes.setdefault(
            f"{project}_{key}",
            {
                "Name": f"{project}_{key}",
                "CreatedAt": made,
                "Labels": (
                    {remove_snflwr.PROJECT: project, remove_snflwr.VOLUME: key}
                    if labels is None
                    else labels
                ),
            },
        )

    def container(self, name, volumes=(), project="compose", running=True):
        labels = {remove_snflwr.PROJECT: project, remove_snflwr.SERVICE: name}
        self.containers[name] = {
            "Name": f"/{name}",
            "Config": {"Labels": labels if project else {}, "Image": "caddy:2"},
            "State": {"Running": running},
            "Mounts": [{"Type": "volume", "Name": v} for v in volumes],
        }

    def network(self, key, project="compose"):
        self.networks[f"{project}_{key}"] = {
            "Name": f"{project}_{key}",
            "Labels": {remove_snflwr.PROJECT: project, remove_snflwr.NETWORK: key},
        }

    def run(self, *args, timeout=None):
        self.calls.append(args)
        out, error = "", ""
        kinds = {
            "container": self.containers,
            "volume": self.volumes,
            "network": self.networks,
        }
        if args[0] == "ps":
            out = "\n".join(self.containers)
        elif args[1:3] in (("ls", "--quiet"),):
            out = "\n".join(kinds[args[0]])
        elif args[1] == "inspect":
            thing = kinds[args[0]].get(args[2])
            out, error = (json.dumps([thing]), "") if thing else ("", "No such thing")
        elif args[:2] == ("image", "ls"):
            out = "\n".join(self.images)
        elif args[0] == "stop":
            for name in args[1:]:
                self.containers[name]["State"]["Running"] = False
        elif args[0] == "exec":
            if "rclone" in args:
                if "delete" in args:
                    self.remote_files.clear()
                out = "\n".join(self.remote_files)
        elif args[:2] == ("rm", "-v"):
            error = self._drop(self.containers, args[2])
        elif args[:2] == ("volume", "rm"):
            in_use = [
                name
                for name, c in self.containers.items()
                if args[2] in [m["Name"] for m in c["Mounts"]]
            ]
            error = "volume is in use" if in_use else self._drop(self.volumes, args[2])
        elif args[:2] == ("network", "rm"):
            error = self._drop(self.networks, args[2])
        elif args[:2] == ("image", "rm"):
            self.images.discard(args[2])
        else:
            raise AssertionError(f"docker was asked for something new: {args}")
        return subprocess.CompletedProcess(args, 1 if error else 0, out, error)

    def _drop(self, things, name):
        if name in self.refuse:
            return self.refuse[name]
        return "" if things.pop(name, None) else f"No such thing: {name}"

    def changed_something(self):
        reads = {"ps", "inspect", "ls"}
        return [c for c in self.calls if not reads & set(c[:2])]


class Family:
    """A person at the keyboard of a server."""

    def __init__(self, tmp_path, monkeypatch, capsys):
        self.docker = FakeDocker()
        self.root = tmp_path / "snflwr.ai"
        self.tmp = tmp_path / "tmp"
        self.root.mkdir()
        self.tmp.mkdir()
        self.capsys = capsys
        self.typed = []
        self.renewal = tmp_path / "certbot-renew"
        monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)

    def write(self, name, text="JWT_SECRET_KEY=x\n"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def remove(self, *typed, show=False, project=None):
        """The exit code and what was on the screen."""
        answers = iter(typed)

        def ask(_question):
            try:
                return next(answers)
            except StopIteration:
                raise EOFError from None

        removal = remove_snflwr.Removal(
            self.docker, self.root, self.tmp, ask, self.renewal
        )
        code = remove_snflwr.run(removal, project, show)
        return code, self.capsys.readouterr().out


@pytest.fixture
def family(tmp_path, monkeypatch, capsys):
    return Family(tmp_path, monkeypatch, capsys)


YES = remove_snflwr.CONFIRMATION


# --- everything goes ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "services, keys", [(HOME, ".env.home"), (SCHOOL, ".env.production")]
)
def test_everything_of_the_install_is_gone(family, services, keys):
    family.docker.install(services)
    family.write(keys)
    family.write("logs/gpu_watchdog.log")
    old_chats = family.tmp / "snflwr-owui-webui.db.pre-upgrade.20261101-1.bak"
    old_chats.write_text("chats", encoding="utf-8")

    code, screen = family.remove(YES)

    assert code == 0, screen
    docker = family.docker
    assert not (docker.containers or docker.volumes or docker.networks or docker.images)
    assert not (family.root / keys).exists()
    assert not (family.root / "logs").exists()
    assert not old_chats.exists()
    assert "snflwr.ai and its data are removed" in screen


def test_the_list_of_volumes_and_networks_is_that_of_the_compose_files():
    volumes, networks, containers = {"tutor-weights"}, set(), set()
    for path in COMPOSE.glob("*.yml"):
        if "sentinel-ci" in path.name:  # only for a test on GitHub
            continue
        text = (
            path.read_text(encoding="utf-8")
            .replace("!reset", "")
            .replace("!override", "")
        )
        stack = yaml.safe_load(text)
        volumes |= set(stack.get("volumes") or {})
        networks |= set(stack.get("networks") or {})
        containers |= {
            service["container_name"]
            for service in stack["services"].values()
            if "container_name" in service
        }
    assert set(remove_snflwr.VOLUMES) == volumes
    assert set(remove_snflwr.NETWORKS) == networks
    assert [c for c in containers if not remove_snflwr._CONTAINER.match(c)] == []


def test_every_image_that_is_built_here_is_on_the_list():
    built = set()
    for path in [
        *COMPOSE.glob("*.yml"),
        ROOT / "deploy.sh",
        ROOT / "enterprise/build.sh",
    ]:
        built |= set(
            re.findall(r"\b(snflwr-[a-z-]+):(?:latest|\$)", path.read_text("utf-8"))
        )
    assert built == set(remove_snflwr.IMAGES)


def test_a_volume_that_a_later_version_added_goes_too(family):
    """It is in use by one of our containers, so it is certain."""
    family.docker.install(HOME)
    family.docker.volumes["compose_chat-sessions-data"]["CreatedAt"] = MUCH_LATER
    code, _ = family.remove(YES)
    assert code == 0
    assert not family.docker.volumes


def test_a_stopped_server_can_be_removed(family):
    """./deploy.sh --stop takes the containers away. The volumes show who made them."""
    family.docker.install(HOME)
    family.docker.containers.clear()
    code, screen = family.remove(YES)
    assert code == 0
    assert not family.docker.volumes
    assert "snflwr.ai isn't running" in screen


# --- not by accident ---------------------------------------------------------------------


@pytest.mark.parametrize("typed", [(), ("",), ("yes",), ("y",), ("remove snflwr.ai",)])
def test_nothing_happens_without_the_whole_sentence(family, typed):
    family.docker.install(HOME)
    keys = family.write(".env.home")
    code, screen = family.remove(*typed)
    assert code == 1
    assert "Nothing was changed" in screen
    assert not family.docker.changed_something()
    assert keys.exists()


def test_nothing_happens_without_a_person(family, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    family.docker.install(HOME)
    with pytest.raises(remove_snflwr.CannotGoOn, match="terminal"):
        family.remove(YES)
    assert not family.docker.changed_something()


def test_there_is_no_option_that_skips_the_question():
    help_text = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "remove_snflwr.py"), "--help"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    options = set(re.findall(r"--[a-z-]+", help_text))
    assert options == {"--help", "--show", "--project"}


def test_show_only_shows(family):
    family.docker.install(HOME)
    family.write(".env.home")
    code, screen = family.remove(show=True)
    assert code == 0
    assert "compose_snflwr-home-data" in screen
    assert not family.docker.changed_something()


# --- only what is ours -------------------------------------------------------------------


def test_other_programs_are_not_touched(family):
    docker = family.docker
    docker.install(HOME)
    docker.volume("photos", "nextcloud", LONG_BEFORE)
    docker.container("nextcloud", ["nextcloud_photos"], "nextcloud")
    # A project that is called "compose" too, as in any folder of that name.
    docker.volume("music", "compose", LONG_BEFORE)
    docker.container("jellyfin", ["compose_music"], "compose")
    # Somebody's own container with a name like ours.
    docker.container("snflwr-experiment", [], project="")
    docker.networks["bridge"] = {"Name": "bridge", "Labels": {}}
    docker.images |= {"nextcloud:31", "my-snflwr-api:latest"}

    code, screen = family.remove(YES)

    assert code == 0, screen
    assert set(docker.containers) == {"nextcloud", "jellyfin", "snflwr-experiment"}
    assert set(docker.volumes) == {"nextcloud_photos", "compose_music"}
    assert set(docker.networks) == {"bridge"}
    assert docker.images == {"nextcloud:31", "my-snflwr-api:latest"}


def _their_grafana(docker, made, running):
    docker.volume("grafana-data", "compose", made)
    if running:
        docker.container("grafana", ["compose_grafana-data"], "compose")


@pytest.mark.parametrize(
    "made, running, why",
    [
        (MUCH_LATER, True, "another program uses it: grafana"),
        (INSTALLED, True, "another program uses it: grafana"),
        (MUCH_LATER, False, "may have made it"),
        (LONG_BEFORE, False, "older than snflwr.ai"),
    ],
)
def test_a_volume_with_a_common_name_stays_unless_it_is_certain(
    family, made, running, why
):
    family.docker.install(HOME)
    _their_grafana(family.docker, made, running)
    code, screen = family.remove(YES)
    assert set(family.docker.volumes) == {"compose_grafana-data"}
    assert why in screen
    assert "docker volume rm NAME" in screen
    assert code == 1  # not everything is known to be gone


def test_models_that_were_there_before_snflwr_stay(family):
    """Compose takes a volume that exists, so ours may use one that somebody else made."""
    family.docker.volume("ollama-data", "compose", LONG_BEFORE)
    family.docker.install(HOME)
    _code, screen = family.remove(YES)
    assert set(family.docker.volumes) == {"compose_ollama-data"}
    assert "older than snflwr.ai" in screen


def test_a_volume_without_the_labels_of_compose_stays(family):
    family.docker.volume("snflwr-vault-data", "compose", INSTALLED, labels={})
    family.docker.install(HOME)
    _code, screen = family.remove(YES)
    assert set(family.docker.volumes) == {"compose_snflwr-vault-data"}
    assert "not made by snflwr.ai's setup" in screen


def test_two_installs_are_never_mixed_up(family):
    family.docker.install(HOME)
    family.docker.volume("snflwr-data", "school", INSTALLED)
    with pytest.raises(remove_snflwr.CannotGoOn, match="compose, school"):
        family.remove(YES)
    code, _ = family.remove(YES, project="compose")
    assert code == 0
    assert set(family.docker.volumes) == {"school_snflwr-data"}


def test_an_unknown_project_is_refused(family):
    family.docker.install(HOME)
    with pytest.raises(remove_snflwr.CannotGoOn, match="nextcloud"):
        family.remove(YES, project="nextcloud")


def test_a_persons_own_files_stay(family):
    family.docker.install(HOME)
    family.write(".env.home")
    family.write(".env.home.bak")
    mine = [
        family.write(name)
        for name in (".env.home.original", ".env", "notes.txt", "logs/mine.log")
    ]
    example = family.write(".env.production.example")
    (family.root / "snflwr-backups").mkdir()
    code, screen = family.remove(YES)
    assert code == 0
    assert all(path.exists() for path in [*mine, example])
    assert (family.root / "snflwr-backups").exists()
    assert ".env.home.original" in screen and "snflwr-backups" in screen
    assert not (family.root / ".env.home").exists()
    assert not (family.root / ".env.home.bak").exists()


def test_nothing_is_removed_by_force(family):
    family.docker.install(HOME)
    family.remove(YES)
    assert not [c for c in family.docker.calls if {"-f", "--force", "prune"} & set(c)]


# --- when something goes wrong -----------------------------------------------------------


def test_the_keys_and_the_database_stay_until_the_rest_is_gone(family):
    docker = family.docker
    docker.install(HOME)
    keys = family.write(".env.home")
    docker.refuse["compose_open-webui-data"] = "Error: device or resource busy"

    code, screen = family.remove(YES)

    assert code == 1
    assert set(docker.volumes) == {
        "compose_open-webui-data",
        "compose_snflwr-home-data",
    }
    assert keys.exists()
    assert "NOT REMOVED" in screen and "resource busy" in screen
    assert "are removed" not in screen
    assert "rm -rf" not in screen

    # The second time it works, although the containers are gone.
    docker.refuse.clear()
    code, screen = family.remove(YES)
    assert code == 0, screen
    assert not docker.volumes
    assert not keys.exists()


def test_only_the_files_are_left(family):
    keys = family.write(".env.home")
    code, _ = family.remove(YES)
    assert code == 0
    assert not keys.exists()


def test_a_computer_without_snflwr(family):
    code, screen = family.remove(YES)
    assert code == 0
    assert "no home server or school server" in screen


# --- what waits is finished first, and nothing is said about it --------------------------


def test_alerts_get_time_after_the_chat_page_is_closed(family):
    family.docker.install(HOME)
    family.remove(YES)
    changes = family.docker.changed_something()
    finish = next(i for i, c in enumerate(changes) if "safety.finish_up" in c)
    before = [c for c in changes[:finish] if c[0] == "stop"]
    assert before == [("stop", "snflwr-gateway"), ("stop", "snflwr-frontend")]
    assert not [c for c in changes[:finish] if "rm" in c]


def test_the_screen_is_the_same_whether_that_worked_or_not(family, monkeypatch):
    screens = []
    for error in (None, subprocess.TimeoutExpired("docker", 1)):
        family.docker = FakeDocker()
        family.docker.install(HOME)
        real = family.docker.run

        def run(*args, timeout=None, real=real, error=error):
            if "safety.finish_up" in args:
                if error:
                    raise error
                return subprocess.CompletedProcess(
                    args, 0, "2 alerts", "1 for a contact"
                )
            return real(*args, timeout=timeout)

        family.docker.run = run
        screens.append(family.remove(YES))
    assert screens[0] == screens[1]
    assert "2 alerts" not in screens[0][1] and "for a contact" not in screens[0][1]


# --- copies of the backups in another place ----------------------------------------------

OFFHOST = "OFFHOST_BACKUP_ENABLED=true\nRCLONE_REMOTE=drive:family/backups\n"


@pytest.mark.parametrize("answer, left", [("yes", 0), ("no", 1), ("", 1)])
def test_copies_in_another_place_go_only_on_a_yes(family, answer, left):
    family.docker.install(HOME)
    family.docker.remote_files = ["snflwr_sqlite_20261220T030000Z.db.gz"]
    family.write(".env.home", OFFHOST)
    code, screen = family.remove(YES, answer)
    assert code == 0
    assert len(family.docker.remote_files) == left
    assert ("rclone delete drive:family/backups" in screen) == bool(left)
    for call in family.docker.calls:
        if "rclone" in call:
            assert call[call.index("--include") + 1] == "snflwr_*"


def test_a_strange_remote_is_never_used(family):
    family.docker.install(HOME)
    family.write(
        ".env.home", "OFFHOST_BACKUP_ENABLED=true\nRCLONE_REMOTE=drive:$(reboot)\n"
    )
    family.remove(YES, "yes")
    assert not [c for c in family.docker.calls if "rclone" in c]


# --- what is said at the end -------------------------------------------------------------


def test_what_stays_elsewhere_is_said(family):
    family.docker.install(HOME)
    _code, screen = family.remove(YES)
    for word in ("Emails that were sent", "USB stick", "snflwr.ai Home", "rm -rf"):
        assert word in screen


def test_the_school_hears_about_its_certificate(family):
    family.docker.install(SCHOOL)
    family.write(".env.production")
    family.renewal.write_text(
        f"docker compose -f {family.root}/docker/compose/docker-compose.yml stop nginx\n"
        "install /etc/letsencrypt/live/tutor.school.org/fullchain.pem\n",
        encoding="utf-8",
    )
    _code, screen = family.remove(YES)
    assert "certbot delete --cert-name tutor.school.org" in screen
    assert family.renewal.exists()  # it belongs to root


def test_another_programs_renewal_is_not_mentioned(family):
    family.docker.install(SCHOOL)
    family.renewal.write_text("certbot renew\n", encoding="utf-8")
    _code, screen = family.remove(YES)
    assert "certbot" not in screen


# --- the guide ---------------------------------------------------------------------------


def test_the_guide_names_things_as_the_software_does():
    guide = (ROOT / "docs" / "guides" / "REMOVING.md").read_text(encoding="utf-8")
    firewall = (ROOT / "installer" / "firewall.py").read_text(encoding="utf-8")
    ports = re.findall(r"^    \((\d+), ", firewall, re.M)
    assert ports and 'f"snflwr.ai - port {port}"' in firewall
    for port in ports:
        assert f'name="snflwr.ai - port {port}"' in guide
    chat_page = yaml.safe_load(
        (ROOT / "frontend" / "open-webui" / "docker-compose.yaml").read_text(
            encoding="utf-8"
        )
    )
    (volume,) = chat_page["volumes"]
    assert f"docker volume rm open-webui_{volume}\n" in guide
    (service,) = chat_page["services"].values()
    assert f"docker rm -f {service['container_name']}\n" in guide
    ca = (ROOT / "scripts" / "home_gateway_ca.py").read_text(encoding="utf-8")
    name = re.search(r'^COMMON_NAME = "(.+)"', ca, re.M).group(1)
    assert f"**{name}**" in guide


def test_only_the_guides_and_deploy_sh_lead_to_the_removal():
    """Nothing that runs by itself may name it."""
    named = subprocess.run(
        ["git", "grep", "-l", "remove_snflwr"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.split()
    allowed = {
        "deploy.sh",
        "enterprise/README.md",
        "docs/guides/REMOVING.md",
        "safety/finish_up.py",
        "scripts/remove_snflwr.py",
        "scripts/ci/removal_drill.py",
        "tests/test_remove_snflwr.py",
        "tests/test_finish_up.py",
    }
    assert set(named) <= allowed
