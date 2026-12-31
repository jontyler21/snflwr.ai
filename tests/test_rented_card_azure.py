"""scripts/rented_card_azure.py: the rented computers in a school's Azure account."""

import base64
import json
import re
import shutil
import stat
import subprocess
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
import yaml

from scripts import rented_card_azure as azure
from tests.azure_workflow import Run
from tests.test_rented_card_setup import SETTINGS

TEXAS = ZoneInfo("America/Chicago")
HOURS = "mon-fri 08:00-11:00; mon-thu 13:00-15:00"
WHERE = {
    "region": "centralus",
    "school_address": "93.184.215.14",
    "email": "it@school.example",
    "timezone": "America/Chicago",
}


def _plan(**changes):
    given = dict(hours=HOURS, days_off="2027-03-15/2027-03-19", budget=None, spot=True)
    return azure.Plan(**{**WHERE, **given, **changes})


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    folder = tmp_path_factory.mktemp("azure")
    azure.write(_plan(), SETTINGS, folder)
    return folder


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _resources(folder, kind):
    template = _json(folder / "azure/template.json")
    return [r for r in template["resources"] if r["type"] == kind]


# ---------------------------------------------------------------------------
# On and off
# ---------------------------------------------------------------------------


class Azure:
    """The two computers, as far as the workflow sees them."""

    def __init__(self, folder, created=datetime(2027, 1, 1, tzinfo=timezone.utc)):
        (workflow,) = _resources(folder, "Microsoft.Logic/workflows")
        self.definition = workflow["properties"]["definition"]
        self.parameters = workflow["properties"]["parameters"]
        self.power = {
            vm["name"]: "deallocated"
            for vm in _resources(folder, "Microsoft.Compute/virtualMachines")
        }
        self.created = created
        self.no_room, self.asked = set(), []

    def answer(self, method, uri):
        found = re.search(
            r"/virtualMachines/([\w-]+)(?:/(\w+))?\?(?:\$expand=(\w+)&)?api-version=",
            uri,
        )
        name, verb, expand = found.groups()
        if method == "GET":
            assert (verb, expand) == (None, "instanceView")
            codes = ["ProvisioningState/succeeded", f"PowerState/{self.power[name]}"]
            return {
                "properties": {
                    "timeCreated": self.created.isoformat(),
                    "instanceView": {"statuses": [{"code": code} for code in codes]},
                }
            }
        assert method == "POST"
        self.asked.append((name, verb))
        if verb == "start":
            if name in self.no_room:
                return None
            self.power[name] = "running"
        else:
            assert verb == "deallocate"  # powerOff goes on costing
            self.power[name] = "deallocated"
        return {}

    def tick(self, now):
        return Run(self.definition, _resolved(self.parameters), now, self.answer)

    def day(self, date, until="23:55"):
        """Run through a day. Returns when each computer was on, on the school's clock."""
        now = datetime.combine(date, datetime.min.time(), TEXAS)
        seen = {name: [] for name in self.power}
        while now.strftime("%H:%M") <= until and now.date() == date:
            self.tick(now)
            for name, power in self.power.items():
                if power == "running":
                    seen[name].append(now.strftime("%H:%M"))
            now += timedelta(minutes=5)
        return seen


def _resolved(parameters):
    """The template's own expressions are only the addresses of the computers."""
    return {
        name: {
            "value": (
                re.sub(
                    r"^\[resourceId\('Microsoft.Compute/virtualMachines', '([\w-]+)'\)\]$",
                    r"/subscriptions/x/resourceGroups/y/providers/Microsoft.Compute/"
                    r"virtualMachines/\1",
                    value["value"],
                )
                if isinstance(value["value"], str)
                else value["value"]
            )
        }
        for name, value in parameters.items()
    }


MONDAY = datetime(2027, 1, 11).date()


def test_the_cheap_card_is_on_for_lessons_and_warm_when_they_start(written):
    seen = Azure(written).day(MONDAY)
    on = seen[azure.SPOT]
    assert (on[0], on[-1]) == ("07:45", "14:55")
    assert "11:00" not in on and "12:40" not in on and "12:45" in on
    assert seen[azure.FULL_PRICE] == []


@pytest.mark.parametrize(
    "day, times",
    [
        ("2027-01-15", ("07:45", "10:55")),  # Friday
        ("2027-01-16", None),  # Saturday
        ("2027-03-15", None),  # the first day off
        ("2027-03-19", None),  # the last
        ("2027-03-22", ("07:45", "14:55")),  # after summer time began
    ],
)
def test_it_follows_the_timetable(written, day, times):
    on = Azure(written).day(datetime.fromisoformat(day).date())[azure.SPOT]
    assert (on and (on[0], on[-1]) or None) == times


def test_the_card_at_full_price_starts_when_no_cheap_one_is_free(written):
    cloud = Azure(written)
    cloud.no_room.add(azure.SPOT)
    seen = cloud.day(MONDAY)
    assert seen[azure.SPOT] == []
    assert (seen[azure.FULL_PRICE][0], seen[azure.FULL_PRICE][-1]) == ("07:45", "14:55")


def test_the_card_at_full_price_takes_over_when_the_cheap_one_is_taken_back(written):
    cloud = Azure(written)
    cloud.day(MONDAY, until="09:00")
    cloud.power[azure.SPOT] = "deallocated"
    cloud.asked.clear()
    cloud.tick(datetime(2027, 1, 11, 9, 5, tzinfo=TEXAS))
    assert cloud.asked == [(azure.FULL_PRICE, "start")]
    # Going back would interrupt the lesson once more.
    cloud.tick(datetime(2027, 1, 11, 9, 10, tzinfo=TEXAS))
    assert cloud.asked == [(azure.FULL_PRICE, "start")]
    # After the break, the cheap one gets its turn again.
    cloud.tick(datetime(2027, 1, 11, 11, 0, tzinfo=TEXAS))
    assert set(cloud.power.values()) == {"deallocated"}
    cloud.tick(datetime(2027, 1, 11, 12, 45, tzinfo=TEXAS))
    assert cloud.power == {azure.SPOT: "running", azure.FULL_PRICE: "deallocated"}


def test_a_late_start_also_tries_the_cheap_one_when_nothing_else_is_free(written):
    cloud = Azure(written)
    cloud.no_room.add(azure.FULL_PRICE)
    cloud.tick(datetime(2027, 1, 11, 9, 0, tzinfo=TEXAS))
    assert cloud.power[azure.SPOT] == "running"


@pytest.mark.parametrize("power", ["running", "stopped", "starting", "unknown"])
def test_whatever_costs_money_outside_the_hours_is_released(written, power):
    """A computer that was only shut down from inside is billed on."""
    cloud = Azure(written)
    cloud.power = dict.fromkeys(cloud.power, power)
    cloud.tick(datetime(2027, 1, 11, 20, 0, tzinfo=TEXAS))
    assert set(cloud.power.values()) == {"deallocated"}
    cloud.asked.clear()
    cloud.tick(datetime(2027, 1, 11, 20, 5, tzinfo=TEXAS))
    assert cloud.asked == []


def test_only_one_card_is_paid_for(written):
    cloud = Azure(written)
    cloud.power = dict.fromkeys(cloud.power, "running")
    cloud.tick(datetime(2027, 1, 11, 9, 0, tzinfo=TEXAS))
    assert cloud.power == {azure.SPOT: "running", azure.FULL_PRICE: "deallocated"}


def test_new_computers_have_time_to_download_the_models(written):
    evening = datetime(2027, 1, 11, 20, 0, tzinfo=TEXAS)
    cloud = Azure(written, created=evening)
    cloud.power = dict.fromkeys(cloud.power, "running")
    cloud.tick(evening + timedelta(minutes=85))
    assert set(cloud.power.values()) == {"running"}
    cloud.tick(evening + timedelta(minutes=95))
    assert set(cloud.power.values()) == {"deallocated"}


def test_only_the_card_at_full_price(tmp_path):
    azure.write(_plan(spot=False), SETTINGS, tmp_path)
    cloud = Azure(tmp_path)
    assert list(cloud.power) == [azure.FULL_PRICE]
    on = cloud.day(MONDAY)[azure.FULL_PRICE]
    assert (on[0], on[-1]) == ("07:45", "14:55")
    haproxy = (tmp_path / "haproxy.cfg").read_text()
    assert "card-1 " in haproxy and "card-2 " not in haproxy


def test_azure_switches_each_computer_off_every_day_by_itself(written):
    """Also when the school's server is down and the workflow above is broken."""
    schedules = _resources(written, "Microsoft.DevTestLab/schedules")
    names = {
        vm["name"] for vm in _resources(written, "Microsoft.Compute/virtualMachines")
    }
    assert {s["name"] for s in schedules} == {f"shutdown-computevm-{n}" for n in names}
    for schedule in schedules:
        properties = schedule["properties"]
        assert properties["taskType"] == "ComputeVmShutdownTask"
        assert properties["status"] == "Enabled"
        assert properties["dailyRecurrence"] == {
            "time": "1510"
        }  # after the last lesson
        assert properties["timeZoneId"] == "Central Standard Time"


def test_the_workflow_may_switch_these_computers_and_nothing_else(written):
    roles = _resources(written, "Microsoft.Authorization/roleAssignments")
    assert {r["scope"] for r in roles} == {
        f"Microsoft.Compute/virtualMachines/{name}"
        for name in (azure.SPOT, azure.FULL_PRICE)
    }
    for role in roles:
        assert azure.POWER_ON_OFF in role["properties"]["roleDefinitionId"]


# ---------------------------------------------------------------------------
# The computers
# ---------------------------------------------------------------------------


def _user_data(folder):
    given = _json(folder / "azure/parameters.json")["parameters"]
    text = given["setUp"]["value"]
    assert text.startswith("#cloud-config\n")
    return yaml.safe_load(text)


def test_each_computer_gets_what_belongs_at_the_card(written):
    files = {
        file["path"]: base64.b64decode(file["content"])
        for file in _user_data(written)["write_files"]
    }
    source = written / "for-the-card"
    for path in filter(lambda p: p.is_file(), source.rglob("*")):
        assert (
            files[f"/opt/snflwr/card/{path.relative_to(source)}"] == path.read_bytes()
        )


def test_the_schools_key_is_not_among_them(written):
    given = (written / "azure/parameters.json").read_text()
    text = json.loads(given)["parameters"]["setUp"]["value"]
    key = (written / "keys/school.pem").read_bytes()
    assert base64.b64encode(key).decode() not in text
    assert key.splitlines()[1].decode() not in text


def test_what_is_secret_is_kept_out_of_azures_records(written):
    template = _json(written / "azure/template.json")
    for name in ("setUp", "password"):
        assert template["parameters"][name] == {"type": "securestring"}
    assert "PRIVATE KEY" not in (written / "azure/template.json").read_text()
    mode = (written / "azure/parameters.json").stat().st_mode
    assert stat.S_IMODE(mode) == 0o600


def test_azure_accepts_the_size_of_it(written):
    text = _json(written / "azure/parameters.json")["parameters"]["setUp"]["value"]
    assert len(base64.b64encode(text.encode())) < 64 * 1024


def test_the_script_at_the_card_is_valid(written, tmp_path):
    files = {f["path"]: f for f in _user_data(written)["write_files"]}
    script = tmp_path / "set-up.sh"
    script.write_bytes(base64.b64decode(files["/opt/snflwr/set-up.sh"]["content"]))
    subprocess.run(["bash", "-n", str(script)], check=True)
    if shutil.which("shellcheck"):
        subprocess.run(["shellcheck", str(script)], check=True)


def test_only_the_school_comes_in_and_only_at_the_gateway(written):
    (group,) = _resources(written, "Microsoft.Network/networkSecurityGroups")
    (rule,) = group["properties"]["securityRules"]
    rule = rule["properties"]
    assert (rule["direction"], rule["access"]) == ("Inbound", "Allow")
    assert rule["sourceAddressPrefix"] == "[parameters('schoolAddress')]"
    assert (rule["protocol"], rule["destinationPortRange"]) == ("Tcp", "443")
    given = _json(written / "azure/parameters.json")["parameters"]
    assert given["schoolAddress"]["value"] == "93.184.215.14"


def test_a_card_that_is_taken_back_is_released_and_never_costs_more(written):
    for vm in _resources(written, "Microsoft.Compute/virtualMachines"):
        properties = vm["properties"]
        assert properties["hardwareProfile"]["vmSize"] == azure.SIZE
        if vm["name"] == azure.SPOT:
            assert properties["priority"] == "Spot"
            assert properties["evictionPolicy"] == "Deallocate"
            assert properties["billingProfile"] == {"maxPrice": -1}
        else:
            assert properties["priority"] == "Regular"


def test_the_school_finds_the_cards_under_the_names_they_get(written):
    given = _json(written / "azure/parameters.json")["parameters"]
    haproxy = (written / "haproxy.cfg").read_text()
    names = [
        address["properties"]["dnsSettings"]["domainNameLabel"]
        for address in _resources(written, "Microsoft.Network/publicIPAddresses")
    ]
    for number, name in enumerate(names, 1):
        label = f"{given['name']['value']}-{number}"
        assert name == f"[format('{{0}}-{number}', parameters('name'))]"
        address = f"{label}.centralus.cloudapp.azure.com:443"
        assert f"server card-{number} {address} " in haproxy


def test_running_it_again_keeps_the_names_and_the_password(tmp_path):
    azure.write(_plan(), SETTINGS, tmp_path)
    before = _json(tmp_path / "azure/parameters.json")["parameters"]
    azure.write(_plan(hours="mon-fri 08:00-10:00"), SETTINGS, tmp_path)
    after = _json(tmp_path / "azure/parameters.json")["parameters"]
    for name in ("name", "password", "setUp"):
        assert after[name] == before[name]


# ---------------------------------------------------------------------------
# The money
# ---------------------------------------------------------------------------


def test_the_school_hears_about_the_money_by_email(written):
    (budget,) = _resources(written, "Microsoft.Consumption/budgets")
    properties = budget["properties"]
    assert properties["timeGrain"] == "Monthly"
    assert properties["amount"] == "[parameters('budget')]"
    assert properties["notifications"]
    for warning in properties["notifications"].values():
        assert warning["enabled"] is True
        assert warning["contactEmails"] == ["[parameters('email')]"]


def test_the_cost_of_a_month(capsys):
    """2 h on five days and 1 h on none: worked out by hand."""
    plan = _plan(hours="mon-fri 08:00-10:00")
    # 21.67 school days of 2.25 h, a disk and an address for each computer
    assert plan.cost_of_a_month() == pytest.approx(
        21.67 * 2.25 * 1.0164 + 43.14, abs=0.2
    )
    assert plan.cost_of_a_month(all_at_full_price=True) == pytest.approx(
        21.67 * 2.25 * 5.50 + 43.14, abs=0.5
    )
    alone = _plan(hours="mon-fri 08:00-10:00", spot=False)
    assert alone.cost_of_a_month() == pytest.approx(21.67 * 2.25 * 5.5 + 21.57, abs=0.5)


def test_the_warning_comes_after_a_usual_month_and_long_before_a_forgotten_card():
    plan = _plan()
    assert plan.cost_of_a_month() < plan.monthly_budget() < 5.5 * 24 * 30 / 5
    assert _plan(budget=75).monthly_budget() == 75


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

ARGUMENTS = [
    *("--school-address", "93.184.215.14", "--email", "it@school.example"),
    *("--hours", HOURS),
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(azure.rented_card, "FOLDER", tmp_path / "out")
    file = tmp_path / "env"
    file.write_text(
        "OLLAMA_DEFAULT_MODEL=snflwr.ai-31b\nSNFLWR_TIMEZONE=America/Chicago\n"
    )
    return file


def test_the_command_writes_everything_and_names_the_cost(env, tmp_path, capsys):
    assert azure.main([*ARGUMENTS, "--env-file", str(env)]) == 0
    said = capsys.readouterr().out
    assert "a month" in said and "$" in said
    assert (tmp_path / "out/azure/template.json").exists()
    assert (tmp_path / "out/docker-compose.rented-card.yml").exists()


@pytest.mark.parametrize(
    "more, message",
    [
        (["--school-address", "0.0.0.0/0"], "whole internet"),
        (["--school-address", "10.0.0.5"], "from outside"),
        (["--school-address", "school"], "address"),
        (["--region", "mars"], "invalid choice"),
        (["--hours", "always"], "no timetable"),
        (["--email", "it"], "email"),
    ],
)
def test_a_mistake_is_explained(env, tmp_path, capsys, more, message):
    with pytest.raises(SystemExit):
        azure.main([*ARGUMENTS, *more, "--env-file", str(env)])
    assert message in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_the_timetable_needs_a_clock(env, capsys):
    """Without a time zone, the card would be on at the wrong hours."""
    env.write_text("OLLAMA_DEFAULT_MODEL=snflwr.ai-31b\n")
    assert azure.main([*ARGUMENTS, "--env-file", str(env)]) == 1
    assert "SNFLWR_TIMEZONE" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# The guide
# ---------------------------------------------------------------------------

GUIDE = (azure.ROOT / "docs/deployment/RENTED_CARD.md").read_text()


@pytest.mark.parametrize(
    "row, hours",
    [
        ("8:00 to 11:00", "mon-fri 08:00-11:00"),
        ("8:00 to 16:00", "mon-fri 08:00-16:00"),
    ],
)
def test_the_guide_says_what_the_script_says_it_costs(row, hours):
    spot = _plan(hours=hours, spot=True)
    full = _plan(hours=hours, spot=False)
    costs = (spot.cost_of_a_month(), spot.cost_of_a_month(True), full.cost_of_a_month())
    usual, dearest, only_full = (f"${cost:,.0f}" for cost in costs)
    assert f"| {row} | **{usual} a month** | {dearest} | {only_full} |" in GUIDE


def test_the_guide_names_what_is_there():
    template = json.dumps(azure.template(_plan()))
    assert "`snflwr-card-timetable`" in GUIDE and '"snflwr-card-timetable"' in template
    assert f"`{azure.SIZE}`" in GUIDE
    script = (azure.ROOT / "scripts/rented_card_azure.py").read_text()
    for option in re.findall(r"(?:^  |`)(--[a-z-]+)", GUIDE, re.M):
        if option not in ("--template-file", "--parameters", "--help"):
            assert f'"{option}"' in script, option
