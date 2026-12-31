#!/usr/bin/env python3
"""Set up a school's rented graphics card in the school's own Microsoft Azure account.

    python3 scripts/rented_card_azure.py --school-address 198.51.100.7 \\
        --hours "mon-fri 08:00-11:00" --days-off "2027-03-15/2027-03-19" \\
        --email it@school.example

writes what scripts/rented_card.py writes, and with it azure/template.json and
azure/parameters.json for Azure's page "Deploy a custom template". This rents nothing by
itself. docs/deployment/RENTED_CARD.md has every step.

What it costs, and what stops the cost:

* The card is on for the lessons in --hours and 15 minutes before, to warm up.
* It is one that Azure has left over ("Spot"), for about a fifth of the usual price. Azure
  may take it back at any moment. Then a second computer at the usual price starts by
  itself. --full-price sets up only that one.
* A workflow in Azure looks every five minutes and releases what isn't needed. Should it
  fail, Azure's own daily shutdown releases both computers after the last lesson. Neither
  asks the school's server. Both release the computer ("deallocate"), because one that is
  only shut down from inside is billed on.
* Azure has no spending limit for a school's account. A budget sends an email instead.

The school's server does the safety checks whenever the card is off, so none of this can
cut one off.

This needs nothing but Python and openssl.
"""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import math
import re
import secrets
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import card_hours  # noqa: E402
from scripts import rented_card  # noqa: E402

# One whole RTX PRO 6000 with 96 GB. The tutor and both safety models need most of it.
SIZE = "Standard_NC144lds_xl_RTXPRO6000BSE_v6"


class Price(NamedTuple):
    """Dollars for an hour."""

    full: float
    spot: float


# Where Azure has this size in the USA, with its prices of 2026-12-30:
# https://prices.azure.com/api/retail/prices
REGIONS = {
    "centralus": Price(5.50, 1.0164),
    "eastus2": Price(5.50, 1.0164),
    "westus3": Price(5.50, 1.0164),
    "southcentralus": Price(6.60, 1.2197),  # Texas
}
# A disk of 128 GB (P10) and a fixed address, for a month. Both are paid while it is off.
_KEPT_FOR_A_MONTH = 17.92 + 3.65
_WEEKS_IN_A_MONTH = 52 / 12

SPOT, FULL_PRICE = "snflwr-card-spot", "snflwr-card-full"

# "Desktop Virtualization Power On Off Contributor": the smallest of Azure's roles that
# may start and release a computer.
POWER_ON_OFF = "40c5ff49-9181-41f8-ae61-143b0e78555e"

# Azure's names for the clocks of the USA.
_CLOCKS = {
    "America/New_York": "Eastern Standard Time",
    "America/Detroit": "Eastern Standard Time",
    "America/Indiana/Indianapolis": "US Eastern Standard Time",
    "America/Chicago": "Central Standard Time",
    "America/Denver": "Mountain Standard Time",
    "America/Boise": "Mountain Standard Time",
    "America/Phoenix": "US Mountain Standard Time",
    "America/Los_Angeles": "Pacific Standard Time",
    "America/Anchorage": "Alaskan Standard Time",
    "Pacific/Honolulu": "Hawaiian Standard Time",
}

# From the start of the computer until the models answer, in minutes.
WARM_UP = 15
# A shorter break isn't worth another warm-up.
_SHORT_BREAK = 30
# How long to look for a cheap card before each lesson. Later, the one at the usual price
# starts at once, because students are waiting.
_LOOK_FOR_SPOT = 20
# New computers download 50 GB before they can be switched off.
_FIRST_DOWNLOAD = 90
_AFTER_THE_LAST_LESSON = 10

_NVIDIA = "NVIDIA-Linux-x86_64-595.91.07-grid-azure.run"
# https://learn.microsoft.com/en-us/azure/virtual-machines/linux/n-series-driver-setup
_DRIVER = (
    "https://download.microsoft.com/download/a7cb6d36-3bbc-43d6-9e88-e0842e6f9ab9/"
    + _NVIDIA
)
_DRIVER_SHA256 = "72056e38ee17d86606ebdb97594d01cd1fe64b1fbd7e1a888634fa959529ca0a"
_TOOLKIT_KEY = "C95B321B61E88C1809C4F759DDCAE044F796ECB0"

_SET_UP = f"""\
#!/bin/bash
# Runs at every start of the rented computer. Only the first time takes long.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt_get() {{ apt-get -y -o DPkg::Lock::Timeout=900 "$@"; }}

if [ ! -e /opt/snflwr/installed ]; then
    apt_get update
    # With dkms, the driver is built again for every new kernel.
    apt_get install build-essential ca-certificates curl dkms docker-compose-v2 \\
        docker.io gnupg linux-headers-azure "linux-headers-$(uname -r)"

    curl -fsS --retry 5 -o /opt/snflwr/driver.run {_DRIVER}
    echo "{_DRIVER_SHA256}  /opt/snflwr/driver.run" | sha256sum -c -
    sh /opt/snflwr/driver.run --silent --dkms --kernel-module-type=open
    rm /opt/snflwr/driver.run

    keyring=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
    curl -fsSL --retry 5 https://nvidia.github.io/libnvidia-container/gpgkey |
        gpg --batch --yes --dearmor -o "$keyring"
    gpg --show-keys --with-colons "$keyring" | grep -q "^fpr:*{_TOOLKIT_KEY}:"
    echo "deb [signed-by=$keyring]" \\
        "https://nvidia.github.io/libnvidia-container/stable/deb/amd64 /" \\
        >/etc/apt/sources.list.d/nvidia-container-toolkit.list
    apt_get update
    apt_get install nvidia-container-toolkit
    nvidia-ctk runtime configure --runtime=docker
    systemctl restart docker
    touch /opt/snflwr/installed
fi

nvidia-smi
cd /opt/snflwr/card
docker compose up -d --remove-orphans
"""

_SERVICE = """\
[Unit]
Description=The models of snflwr.ai
Wants=network-online.target
After=network-online.target docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/opt/snflwr/set-up.sh
Restart=on-failure
RestartSec=30
TimeoutStartSec=infinity

[Install]
WantedBy=multi-user.target
"""

# What a program held in memory when it crashed could be a child's message.
_NO_CORE_DUMPS = "kernel.core_pattern=|/bin/false\nfs.suid_dumpable=0\n"


# ---------------------------------------------------------------------------
# The timetable and the cost
# ---------------------------------------------------------------------------


def _hhmm(minutes: int) -> int:
    """8:05 as 805, which is how the workflow compares times."""
    return minutes // 60 * 100 + minutes % 60


class Plan(NamedTuple):
    """What a school asks for."""

    region: str
    school_address: str
    email: str
    timezone: str
    hours: str
    days_off: str
    budget: Optional[int]
    spot: bool

    @property
    def computers(self) -> List[str]:
        return [SPOT, FULL_PRICE] if self.spot else [FULL_PRICE]

    def _on(self) -> Dict[int, List[Tuple[int, int]]]:
        """From when to when it runs on each day of the week, in minutes."""
        found: Dict[int, List[Tuple[int, int]]] = {}
        read = card_hours.read_hours(self.hours)
        for day in range(7):
            lessons = sorted(
                (
                    max(0, each.start.hour * 60 + each.start.minute - WARM_UP),
                    each.end.hour * 60 + each.end.minute,
                )
                for each in read
                if day in each.days
            )
            merged: List[Tuple[int, int]] = []
            for start, end in lessons:
                if merged and start - merged[-1][1] < _SHORT_BREAK:
                    merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                else:
                    merged.append((start, end))
            found[day] = merged
        return found

    def timetable(self) -> List[Dict[str, Any]]:
        """For the workflow. It counts the days of the week from Sunday, which is 0."""
        days: Dict[Tuple[int, int], List[int]] = {}
        for day, times in self._on().items():
            for each in times:
                days.setdefault(each, []).append((day + 1) % 7)
        return [
            {
                "days": sorted(on_these),
                "on": _hhmm(start),
                "lookForSpotUntil": _hhmm(min(start + _LOOK_FOR_SPOT, end)),
                "off": _hhmm(end),
            }
            for (start, end), on_these in sorted(days.items())
        ]

    def dates_off(self) -> List[Dict[str, int]]:
        return [
            {"first": int(f"{first:%Y%m%d}"), "last": int(f"{last:%Y%m%d}")}
            for first, last in card_hours.read_days_off(self.days_off)
        ]

    def last_shutdown(self) -> str:
        """When Azure's own daily shutdown comes, after the last lesson of any day."""
        end = max(end for times in self._on().values() for _start, end in times)
        return f"{_hhmm(min(end + _AFTER_THE_LAST_LESSON, 23 * 60 + 59)):04d}"

    def cost_of_a_month(self, all_at_full_price: bool = False) -> float:
        """Dollars for a month without days off."""
        price = REGIONS[self.region]
        minutes = sum(e - s for times in self._on().values() for s, e in times)
        hour = price.spot if self.spot and not all_at_full_price else price.full
        return (
            minutes / 60 * _WEEKS_IN_A_MONTH * hour
            + len(self.computers) * _KEPT_FOR_A_MONTH
        )

    def monthly_budget(self) -> int:
        """When the email comes: half more than a usual month, in tens of dollars."""
        return self.budget or math.ceil(self.cost_of_a_month() * 1.5 / 10) * 10


# ---------------------------------------------------------------------------
# On and off, without the school's server
# ---------------------------------------------------------------------------

_POWER = "@string(body('Look_at_{0}')?['properties']?['instanceView']?['statuses'])"
_RUNS = (
    "or(contains(outputs('Power_of_{0}'), 'PowerState/running'), "
    "contains(outputs('Power_of_{0}'), 'PowerState/starting'))"
)
# Everything else is billed, also a computer that was shut down from inside.
_RELEASED = (
    "or(contains(outputs('Power_of_{0}'), 'PowerState/deallocated'), "
    "contains(outputs('Power_of_{0}'), 'PowerState/deallocating'))"
)
_NEW = (
    "greater(ticks(body('Look_at_{0}')?['properties']?['timeCreated']), "
    f"ticks(addMinutes(utcNow(), -{_FIRST_DOWNLOAD})))"
)


def _ask(name: str, method: str, what: str) -> Dict[str, Any]:
    """Ask Azure for something about one of the computers."""
    return {
        "type": "Http",
        "inputs": {
            "method": method,
            "uri": (
                f"@concat('https://management.azure.com', parameters('{name}'), "
                f"'{what}api-version=2024-07-01')"
            ),
            "authentication": {
                "type": "ManagedServiceIdentity",
                "audience": "https://management.azure.com/",
            },
        },
    }


def _start(name: str, instead_of: Optional[str] = None) -> Dict[str, Any]:
    """Start a computer. The step takes until it runs, or until Azure has none free."""
    action = _ask(name, "POST", "/start?")
    action["inputs"]["retryPolicy"] = {"type": "none"}
    action["limit"] = {"timeout": "PT8M"}
    action["runAfter"] = {instead_of: ["Failed", "TimedOut"]} if instead_of else {}
    return action


def _release(name: str) -> Dict[str, Any]:
    return {**_ask(name, "POST", "/deallocate?"), "runAfter": {}}


def _if(
    condition: str,
    actions: Dict[str, Any],
    otherwise: Optional[Dict[str, Any]] = None,
    after: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return {
        "type": "If",
        "expression": f"@{condition}",
        "actions": actions,
        "else": {"actions": otherwise or {}},
        "runAfter": {name: ["Succeeded"] for name in after or []},
    }


def _workflow(plan: Plan) -> Dict[str, Any]:
    """What Azure does every five minutes."""
    shorts = {"spot": SPOT, "full": FULL_PRICE} if plan.spot else {"full": FULL_PRICE}
    now = "int(formatDateTime(outputs('Now'), 'HHmm'))"
    today = "int(formatDateTime(outputs('Now'), 'yyyyMMdd'))"
    actions: Dict[str, Any] = {
        "Now": {
            "type": "Compose",
            "inputs": (
                "@convertTimeZone(utcNow(), 'UTC', parameters('clock'), "
                "'yyyy-MM-ddTHH:mm:ss')"
            ),
            "runAfter": {},
        },
        "Lessons_now": {
            "type": "Query",
            "inputs": {
                "from": "@parameters('timetable')",
                "where": (
                    "@and(contains(item()?['days'], dayOfWeek(outputs('Now'))), "
                    f"lessOrEquals(item()?['on'], {now}), "
                    f"greater(item()?['off'], {now}))"
                ),
            },
            "runAfter": {"Now": ["Succeeded"]},
        },
        "Off_today": {
            "type": "Query",
            "inputs": {
                "from": "@parameters('daysOff')",
                "where": (
                    f"@and(lessOrEquals(item()?['first'], {today}), "
                    f"lessOrEquals({today}, item()?['last']))"
                ),
            },
            "runAfter": {"Now": ["Succeeded"]},
        },
    }
    for short in shorts:
        actions[f"Look_at_{short}"] = {
            **_ask(short, "GET", "?$expand=instanceView&"),
            "runAfter": {},
        }
        actions[f"Power_of_{short}"] = {
            "type": "Compose",
            "inputs": _POWER.format(short),
            "runAfter": {f"Look_at_{short}": ["Succeeded"]},
        }

    if plan.spot:
        spot_runs, full_runs = _RUNS.format("spot"), _RUNS.format("full")
        actions["Early"] = {
            "type": "Query",
            "inputs": {
                "from": "@body('Lessons_now')",
                "where": f"@less({now}, item()?['lookForSpotUntil'])",
            },
            "runAfter": {"Lessons_now": ["Succeeded"]},
        }
        lesson = {
            "Have_one": _if(
                f"or({spot_runs}, {full_runs})",
                {
                    "Have_only_one": _if(
                        f"and({spot_runs}, {full_runs}, not({_NEW.format('full')}))",
                        {"Release_the_second": _release("full")},
                    )
                },
                {
                    "Before_the_lesson": _if(
                        "greater(length(body('Early')), 0)",
                        {
                            "Start_spot": _start("spot"),
                            "Start_full": _start("full", instead_of="Start_spot"),
                        },
                        {
                            "Start_full_at_once": _start("full"),
                            "Start_spot_instead": _start(
                                "spot", instead_of="Start_full_at_once"
                            ),
                        },
                    )
                },
            )
        }
    else:
        lesson = {"Have_one": _if(_RUNS.format("full"), {}, {"Start": _start("full")})}

    actions["Is_there_a_lesson"] = _if(
        "and(greater(length(body('Lessons_now')), 0), "
        "equals(length(body('Off_today')), 0))",
        lesson,
        {
            f"Off_{short}": _if(
                f"not(or({_RELEASED.format(short)}, {_NEW.format(short)}))",
                {f"Release_{short}": _release(short)},
            )
            for short in shorts
        },
        after=[
            *("Off_today", "Early" if plan.spot else "Lessons_now"),
            *(f"Power_of_{short}" for short in shorts),
        ],
    )
    return {
        "type": "Microsoft.Logic/workflows",
        "apiVersion": "2019-05-01",
        "name": "snflwr-card-timetable",
        "location": "[parameters('location')]",
        "identity": {"type": "SystemAssigned"},
        "properties": {
            "state": "Enabled",
            "definition": {
                "$schema": (
                    "https://schema.management.azure.com/providers/Microsoft.Logic/"
                    "schemas/2016-06-01/workflowdefinition.json#"
                ),
                "contentVersion": "1.0.0.0",
                "parameters": {
                    "clock": {"type": "String"},
                    "timetable": {"type": "Array"},
                    "daysOff": {"type": "Array"},
                    **{short: {"type": "String"} for short in shorts},
                },
                "triggers": {
                    "Every_five_minutes": {
                        "type": "Recurrence",
                        "recurrence": {"frequency": "Minute", "interval": 5},
                        # A second run would start a second computer.
                        "runtimeConfiguration": {
                            "concurrency": {"runs": 1, "maximumWaitingRuns": 1}
                        },
                    }
                },
                "actions": actions,
            },
            "parameters": {
                "clock": {"value": _CLOCKS[plan.timezone]},
                "timetable": {"value": plan.timetable()},
                "daysOff": {"value": plan.dates_off()},
                **{
                    short: {
                        "value": "[resourceId('Microsoft.Compute/virtualMachines', "
                        f"'{name}')]"
                    }
                    for short, name in shorts.items()
                },
            },
        },
    }


# ---------------------------------------------------------------------------
# The rest of the template
# ---------------------------------------------------------------------------


def _id(kind: str, name: str) -> str:
    return f"[resourceId('{kind}', '{name}')]"


def _computer(plan: Plan, number: int, name: str) -> List[Dict[str, Any]]:
    """One rented computer, with its address, its shutdown and who may switch it."""
    location = "[parameters('location')]"
    machine = f"Microsoft.Compute/virtualMachines/{name}"
    spot = {
        "priority": "Spot",
        "evictionPolicy": "Deallocate",
        "billingProfile": {"maxPrice": -1},  # up to the usual price, never more
    }
    return [
        {
            "type": "Microsoft.Network/publicIPAddresses",
            "apiVersion": "2024-05-01",
            "name": name,
            "location": location,
            "sku": {"name": "Standard"},
            "properties": {
                "publicIPAllocationMethod": "Static",
                "dnsSettings": {
                    "domainNameLabel": f"[format('{{0}}-{number}', parameters('name'))]"
                },
            },
        },
        {
            "type": "Microsoft.Network/networkInterfaces",
            "apiVersion": "2024-05-01",
            "name": name,
            "location": location,
            "dependsOn": [
                _id("Microsoft.Network/publicIPAddresses", name),
                _id("Microsoft.Network/virtualNetworks", "snflwr-card"),
            ],
            "properties": {
                "ipConfigurations": [
                    {
                        "name": "only",
                        "properties": {
                            "subnet": {
                                "id": "[resourceId('Microsoft.Network/virtualNetworks/"
                                "subnets', 'snflwr-card', 'cards')]"
                            },
                            "publicIPAddress": {
                                "id": _id("Microsoft.Network/publicIPAddresses", name)
                            },
                        },
                    }
                ],
            },
        },
        {
            # Without a security profile, because the driver needs a computer whose
            # Secure Boot and vTPM are off.
            "type": "Microsoft.Compute/virtualMachines",
            "apiVersion": "2024-07-01",
            "name": name,
            "location": location,
            "dependsOn": [_id("Microsoft.Network/networkInterfaces", name)],
            "properties": {
                **(spot if name == SPOT else {"priority": "Regular"}),
                "hardwareProfile": {"vmSize": SIZE},
                "storageProfile": {
                    "imageReference": {
                        "publisher": "Canonical",
                        "offer": "ubuntu-24_04-lts",
                        "sku": "server",
                        "version": "latest",
                    },
                    "osDisk": {
                        "name": name,
                        "createOption": "FromImage",
                        "deleteOption": "Delete",
                        "diskSizeGB": 128,
                        "managedDisk": {"storageAccountType": "Premium_LRS"},
                    },
                },
                "osProfile": {
                    "computerName": name,
                    # Nobody signs in over the network. This is for Azure's own
                    # "Serial console", should the computer not start.
                    "adminUsername": "snflwr",
                    "adminPassword": "[parameters('password')]",
                    "customData": "[base64(parameters('setUp'))]",
                },
                "networkProfile": {
                    "networkInterfaces": [
                        {
                            "id": _id("Microsoft.Network/networkInterfaces", name),
                            "properties": {"deleteOption": "Delete"},
                        }
                    ]
                },
                "diagnosticsProfile": {"bootDiagnostics": {"enabled": True}},
            },
        },
        {
            "type": "Microsoft.DevTestLab/schedules",
            "apiVersion": "2018-09-15",
            "name": f"shutdown-computevm-{name}",
            "location": location,
            "dependsOn": [_id("Microsoft.Compute/virtualMachines", name)],
            "properties": {
                "status": "Enabled",
                "taskType": "ComputeVmShutdownTask",
                "dailyRecurrence": {"time": plan.last_shutdown()},
                "timeZoneId": _CLOCKS[plan.timezone],
                "notificationSettings": {"status": "Disabled", "timeInMinutes": 30},
                "targetResourceId": _id("Microsoft.Compute/virtualMachines", name),
            },
        },
        {
            "type": "Microsoft.Authorization/roleAssignments",
            "apiVersion": "2022-04-01",
            "name": f"[guid(resourceGroup().id, '{name}', '{POWER_ON_OFF}')]",
            "scope": machine,
            "dependsOn": [
                _id("Microsoft.Compute/virtualMachines", name),
                _id("Microsoft.Logic/workflows", "snflwr-card-timetable"),
            ],
            "properties": {
                "roleDefinitionId": "[subscriptionResourceId("
                f"'Microsoft.Authorization/roleDefinitions', '{POWER_ON_OFF}')]",
                "principalId": "[reference(resourceId('Microsoft.Logic/workflows', "
                "'snflwr-card-timetable'), '2019-05-01', 'full')"
                ".identity.principalId]",
                "principalType": "ServicePrincipal",
            },
        },
    ]


def _budget() -> Dict[str, Any]:
    def warning(kind: str, percent: int) -> Dict[str, Any]:
        return {
            "enabled": True,
            "operator": "GreaterThanOrEqualTo",
            "threshold": percent,
            "thresholdType": kind,
            "contactEmails": ["[parameters('email')]"],
        }

    return {
        "type": "Microsoft.Consumption/budgets",
        "apiVersion": "2023-11-01",
        "name": "snflwr-card",
        "properties": {
            "category": "Cost",
            "amount": "[parameters('budget')]",
            "timeGrain": "Monthly",
            "timePeriod": {"startDate": "[parameters('firstMonth')]"},
            "notifications": {
                "expected": warning("Forecasted", 100),
                "nearly": warning("Actual", 80),
                "reached": warning("Actual", 100),
            },
        },
    }


def template(plan: Plan) -> Dict[str, Any]:
    """What Azure builds. There is nothing secret in it."""
    location = "[parameters('location')]"
    door = {
        "name": "the-school",
        "properties": {
            "priority": 100,
            "direction": "Inbound",
            "access": "Allow",
            "protocol": "Tcp",
            "sourceAddressPrefix": "[parameters('schoolAddress')]",
            "sourcePortRange": "*",
            "destinationAddressPrefix": "*",
            "destinationPortRange": "443",
        },
    }
    resources: List[Dict[str, Any]] = [
        {
            # Azure refuses everybody whom no rule names.
            "type": "Microsoft.Network/networkSecurityGroups",
            "apiVersion": "2024-05-01",
            "name": "snflwr-card",
            "location": location,
            "properties": {"securityRules": [door]},
        },
        {
            "type": "Microsoft.Network/virtualNetworks",
            "apiVersion": "2024-05-01",
            "name": "snflwr-card",
            "location": location,
            "dependsOn": [
                _id("Microsoft.Network/networkSecurityGroups", "snflwr-card")
            ],
            "properties": {
                "addressSpace": {"addressPrefixes": ["10.86.0.0/24"]},
                "subnets": [
                    {
                        "name": "cards",
                        "properties": {
                            "addressPrefix": "10.86.0.0/28",
                            "networkSecurityGroup": {
                                "id": _id(
                                    "Microsoft.Network/networkSecurityGroups",
                                    "snflwr-card",
                                )
                            },
                        },
                    }
                ],
            },
        },
        _workflow(plan),
        _budget(),
    ]
    for number, name in enumerate(plan.computers, 1):
        resources += _computer(plan, number, name)
    return {
        "$schema": "https://schema.management.azure.com/schemas/2019-04-01/"
        "deploymentTemplate.json#",
        "contentVersion": "1.0.0.0",
        "metadata": {
            "description": "Written by scripts/rented_card_azure.py. Run it again to "
            "change something."
        },
        "parameters": {
            "location": {"type": "string"},
            "name": {"type": "string"},
            "schoolAddress": {"type": "string"},
            "email": {"type": "string"},
            "budget": {"type": "int"},
            "firstMonth": {
                "type": "string",
                "defaultValue": "[concat(utcNow('yyyy-MM'), '-01')]",
            },
            "password": {"type": "securestring"},
            "setUp": {"type": "securestring"},
        },
        "resources": resources,
    }


# ---------------------------------------------------------------------------
# What differs from school to school
# ---------------------------------------------------------------------------


def _set_up(at_the_card: Path) -> str:
    """What a new computer does by itself when it starts for the first time."""

    def file(path: str, content: bytes, mode: str) -> Dict[str, str]:
        return {
            "path": path,
            "permissions": mode,
            "encoding": "b64",
            "content": base64.b64encode(content).decode(),
        }

    bundle = sorted(path for path in at_the_card.rglob("*") if path.is_file())
    asked = {
        "write_files": [
            *(
                file(
                    f"/opt/snflwr/card/{path.relative_to(at_the_card)}",
                    path.read_bytes(),
                    "0600",
                )
                for path in bundle
            ),
            file("/opt/snflwr/set-up.sh", _SET_UP.encode(), "0700"),
            file("/etc/sysctl.d/60-snflwr.conf", _NO_CORE_DUMPS.encode(), "0644"),
            file(
                "/etc/systemd/system/snflwr-card.service", _SERVICE.encode(), "0644"
            ),
        ],
        # Azure gives a new computer up when these take over 40 minutes, so the long
        # part goes on by itself.
        "runcmd": [
            ["systemctl", "disable", "--now", "ssh.socket", "ssh.service"],
            ["sysctl", "--system"],
            ["systemctl", "daemon-reload"],
            ["systemctl", "enable", "--now", "--no-block", "snflwr-card.service"],
        ],
    }
    return "#cloud-config\n" + json.dumps(asked)


def _kept(path: Path) -> Dict[str, str]:
    """The name and the password, which stay when the script runs again."""
    try:
        given = json.loads(path.read_text(encoding="utf-8"))["parameters"]
        return {name: given[name]["value"] for name in ("name", "password")}
    except (OSError, ValueError, KeyError, TypeError):
        return {
            "name": f"snflwr-{secrets.token_hex(5)}",
            # Azure asks for three kinds of characters.
            "password": f"Aa1-{secrets.token_urlsafe(32)}",
        }


def write(
    plan: Plan,
    names: Dict[str, str],
    folder: Optional[Path] = None,
    new_keys: bool = False,
) -> List[Path]:
    """Write everything for the school's server and for Azure."""
    folder = folder or rented_card.FOLDER
    for_azure = folder / "azure"
    parameters = for_azure / "parameters.json"
    kept = _kept(parameters)
    written = rented_card.write(
        [
            (f"{kept['name']}-{number}.{plan.region}.cloudapp.azure.com", 443)
            for number in range(1, len(plan.computers) + 1)
        ],
        names,
        plan.hours,
        plan.days_off,
        folder,
        new_keys,
    )
    for_azure.mkdir(mode=0o700, exist_ok=True)
    values = {
        "location": plan.region,
        "schoolAddress": plan.school_address,
        "email": plan.email,
        "budget": plan.monthly_budget(),
        **kept,
        "setUp": _set_up(folder / "for-the-card"),
    }
    rented_card.write_private(
        parameters,
        json.dumps(
            {
                "$schema": "https://schema.management.azure.com/schemas/2019-04-01/"
                "deploymentParameters.json#",
                "contentVersion": "1.0.0.0",
                "parameters": {name: {"value": v} for name, v in values.items()},
            },
            indent=2,
        ),
    )
    (for_azure / "template.json").write_text(
        json.dumps(template(plan), indent=2) + "\n", encoding="utf-8"
    )
    return [*written, for_azure / "template.json", parameters]


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def _school_address(text: str) -> str:
    try:
        network = ipaddress.ip_network(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "write the address that the school's server has on the internet, such as "
            "198.51.100.7"
        ) from None
    if network.prefixlen == 0:
        raise argparse.ArgumentTypeError("this would let the whole internet knock")
    if not network.is_global:
        raise argparse.ArgumentTypeError(
            "this address only works inside the school. Give the one it has from outside"
        )
    return text


def _email(text: str) -> str:
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text):
        raise argparse.ArgumentTypeError("write an email address")
    return text


def _timezone(env_file: Path) -> str:
    for line in env_file.read_text(encoding="utf-8").splitlines():
        name, _, value = line.strip().partition("=")
        if name == "SNFLWR_TIMEZONE":
            return re.sub(r"\s+#.*$", "", value).strip().strip("\"'")
    return ""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Set up a school's rented graphics card in its own Azure account."
    )
    parser.add_argument(
        "--school-address",
        type=_school_address,
        required=True,
        help="the address that this server has on the internet, such as 198.51.100.7",
    )
    parser.add_argument(
        "--hours",
        required=True,
        help='when students use the tutor, such as "mon-fri 08:00-11:00"',
    )
    parser.add_argument(
        "--days-off",
        default="",
        help='when it stays off, such as "2027-03-15/2027-03-19, 2027-05-31"',
    )
    parser.add_argument(
        "--email",
        type=_email,
        required=True,
        help="who hears from Azure when a month costs more than expected",
    )
    parser.add_argument(
        "--budget",
        type=int,
        help="dollars a month for that email (default: half more than a usual month)",
    )
    parser.add_argument(
        "--region",
        choices=sorted(REGIONS),
        default="centralus",
        help="where the card stands (default: centralus). Texas, southcentralus, costs "
        "a fifth more",
    )
    parser.add_argument(
        "--full-price",
        action="store_true",
        help="only a card that Azure can't take back, for five times as much an hour",
    )
    parser.add_argument(
        "--new-keys",
        action="store_true",
        help="replace the keys on both sides, before they end or when one got out",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=ROOT / ".env.production",
        help="this server's settings (default: .env.production)",
    )
    asked = parser.parse_args(argv)
    try:
        if not card_hours.read_hours(asked.hours):
            raise ValueError("--hours names no lesson")
        card_hours.read_days_off(asked.days_off)
    except ValueError as exc:
        parser.error(str(exc))
    if asked.budget is not None and asked.budget < 1:
        parser.error("--budget is a number of dollars")
    if shutil.which("openssl") is None:
        print("This needs openssl, to make the keys.", file=sys.stderr)
        return 1
    here = asked.env_file.is_file()
    names = rented_card.models(asked.env_file) if here else {}
    if not names.get("OLLAMA_DEFAULT_MODEL"):
        print(rented_card.not_set_up_yet(asked.env_file), file=sys.stderr)
        return 1
    timezone = _timezone(asked.env_file)
    if timezone not in _CLOCKS:
        print(
            f"SNFLWR_TIMEZONE in {asked.env_file} says when the lessons begin. Set it to "
            f"one of these: {', '.join(sorted(_CLOCKS))}.",
            file=sys.stderr,
        )
        return 1
    plan = Plan(
        region=asked.region,
        school_address=asked.school_address,
        email=asked.email,
        timezone=timezone,
        hours=asked.hours,
        days_off=asked.days_off,
        budget=asked.budget,
        spot=not asked.full_price,
    )
    for path in write(plan, names, new_keys=asked.new_keys):
        print(f"Wrote {path}")
    usual, dearest = plan.cost_of_a_month(), plan.cost_of_a_month(True)
    print(f"\nThis card costs about ${usual:,.0f} a month without days off", end="")
    print(
        f", and ${dearest:,.0f}\nif Azure never has a cheap one free."
        if plan.spot
        else "."
    )
    print(
        "Prices of 2026-12-30; Azure shows today's before you rent it. An email comes at "
        f"${plan.monthly_budget():,}.\n\n"
        "Nothing is rented yet. docs/deployment/RENTED_CARD.md has the next steps."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
