"""Tell whoever runs snflwr.ai that a newer version is out, and whether it is urgent.

Once a day a job (tasks/background_tasks.py) reads the public list of releases on GitHub.
A newer version shows on the dashboards of administrators and goes to ADMIN_EMAIL once.

* **Nothing about the family, the school or a child is sent**, and neither is the version
  that is installed. It is the same request for everybody. GitHub sees the internet address
  that it comes from, as with every page. No server of ours takes part.
* **It can be switched off**, on the Updates page or with UPDATE_CHECK_ENABLED=false. Without
  the internet it says nothing, and everything else works as before.
* **What GitHub answers is not trusted.** Only a version number is taken from it, and whether
  the notes have a part about security. The links are made here.

A release with a security fix needs a heading "Security" in its notes on GitHub. The heading
counts for everybody who has an older version, also when more releases came after it.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from packaging.version import InvalidVersion, Version

from config import system_config
from core import system_setting
from core.updater import DEFAULT_GITHUB_REPO, _default_http_get
from utils.logger import get_logger

logger = get_logger(__name__)

RELEASES_URL = (
    f"https://api.github.com/repos/{DEFAULT_GITHUB_REPO}/releases?per_page=50"
)
_NUMBER = re.compile(r"v?(\d{1,4}\.\d{1,4}\.\d{1,4})")
_SECURITY = re.compile(r"^ {0,3}#{1,6}[ \t]*security\b", re.IGNORECASE | re.MULTILINE)

_FOUND = "newer_releases"
_SWITCH = "update_check"
_TOLD = "newer_release_emailed"

HttpGet = Callable[[str, float], Tuple[int, Any]]


@dataclass(frozen=True)
class Notice:
    version: str
    installed: str
    security: bool

    @property
    def notes_url(self) -> str:
        return f"https://github.com/{DEFAULT_GITHUB_REPO}/releases/tag/v{self.version}"

    @property
    def guide_url(self) -> str:
        return (
            f"https://github.com/{DEFAULT_GITHUB_REPO}/blob/v{self.version}"
            "/docs/guides/UPGRADING.md"
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            **asdict(self),
            "notes_url": self.notes_url,
            "guide_url": self.guide_url,
        }


def installed_version() -> str:
    from api import __version__

    return __version__


# --- the switch --------------------------------------------------------------------------


def may_be_switched() -> bool:
    """False when the settings file has switched it off, which counts for everybody."""
    return system_config.UPDATE_CHECK_ENABLED


def is_on(db: Any) -> bool:
    return may_be_switched() and system_setting.read(db, _SWITCH) != "off"


def switch(db: Any, on: bool) -> None:
    system_setting.write(db, _SWITCH, "on" if on else "off")


# --- looking -----------------------------------------------------------------------------


def look(db: Any, http_get: HttpGet = _default_http_get) -> bool:
    """Read the list of releases. False when it is off, or could not be read.

    Being offline is no fault, so this neither raises nor warns.
    """
    if not is_on(db):
        return False
    try:
        status, answer = http_get(RELEASES_URL, 10.0)
    except Exception as exc:  # noqa: BLE001 - a home may be offline on purpose
        logger.info("Could not look for a newer version (%s)", type(exc).__name__)
        return False
    if status != 200 or not isinstance(answer, list):
        logger.info("Could not look for a newer version (HTTP %s)", status)
        return False
    found = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "releases": _releases(answer),
    }
    system_setting.write(db, _FOUND, json.dumps(found))
    return True


def _releases(answer: List[Any]) -> List[Dict[str, Any]]:
    """The version of each published release, and whether its notes speak of security."""
    releases = []
    for release in answer:
        if not isinstance(release, dict):
            continue
        if release.get("draft") or release.get("prerelease"):
            continue
        number = _NUMBER.fullmatch(str(release.get("tag_name") or ""))
        if number:
            security = bool(_SECURITY.search(str(release.get("body") or "")))
            releases.append({"version": number.group(1), "security": security})
    return releases


# --- telling -----------------------------------------------------------------------------


def current(db: Any) -> Optional[Notice]:
    """The newest version, when it is newer than this one. Asks nobody."""
    if not is_on(db):
        return None
    installed = installed_version()
    newer = []
    for release in _found(db).get("releases", []):
        try:
            if Version(release["version"]) > Version(installed):
                newer.append(release)
        except (InvalidVersion, KeyError, TypeError):
            continue
    if not newer:
        return None
    return Notice(
        version=max((r["version"] for r in newer), key=Version),
        installed=installed,
        security=any(r.get("security") is True for r in newer),
    )


def checked_at(db: Any) -> Optional[str]:
    return _found(db).get("checked_at")


def _found(db: Any) -> Dict[str, Any]:
    try:
        found = json.loads(system_setting.read(db, _FOUND) or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def email_once(db: Any) -> bool:
    """Email ADMIN_EMAIL about the newest version, once for each. True when one was sent."""
    from core.email_service import email_service

    notice = current(db)
    if notice is None or not (email_service.enabled and system_config.ADMIN_EMAIL):
        return False
    # A security fix that was found later is news, although the version isn't.
    news = f"{notice.version}{' security' if notice.security else ''}"
    if system_setting.read(db, _TOLD) == news:
        return False
    sent, error = email_service.send_release_notice(system_config.ADMIN_EMAIL, notice)
    if not sent:
        logger.warning("The email about a newer version was not sent: %s", error)
        return False
    system_setting.write(db, _TOLD, news)
    return True
