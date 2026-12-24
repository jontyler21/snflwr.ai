"""Application & dependency updater for snflwr.ai.

Single source of truth powering:
- ``scripts/update_packages.py`` (CLI check / transactional apply + rollback)
- ``api/routes/admin/updates.py`` (Admin Dashboard "Updates" view & API)
- ``.github/workflows/dependency-updater.yml`` (scheduled automated PRs)

Safety principles:
- Offline-safe: network queries have short timeouts and fail gracefully without
  blocking the API or dashboards.
- Compatibility holds: packages with known breaking major lines (e.g.
  ``python-json-logger`` 2.x, ``langfuse`` 2.x, ``redis`` 6.x for Kombu 5.7)
  stay pinned within their safe major version unless explicitly overridden.
- Transactional apply: every modified manifest and lockfile is snapshotted in
  memory before writing and automatically restored if lock compilation or
  verification fails.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
from packaging.markers import InvalidMarker, Marker
from packaging.version import InvalidVersion, Version

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GITHUB_REPO = os.getenv("SNFLWR_GITHUB_REPO", "jontyler21/snflwr.ai")

PYTHON_MANIFESTS: Tuple[str, ...] = (
    "requirements.txt",
    "requirements-dev.txt",
    "requirements-usb.txt",
    "license-server/requirements.txt",
)

# Packages intentionally held at a specific major version by default to prevent
# silent breaking API or resolver incompatibilities.
PYTHON_MAJOR_HOLDS: Dict[str, Tuple[int, str]] = {
    "python-json-logger": (2, "3.x/4.x introduce breaking formatter API changes"),
    "langfuse": (2, "3.x+ replace the Langfuse 2.x tracing client API"),
    "celery": (5, "Stay on Celery 5.x for Kombu/Redis compatibility"),
    "kombu": (5, "Aligned with Celery 5.x transport line"),
    "redis": (6, "Kombu 5.7 requires redis>=6.4,<9; tested on 6.x"),
    "mypy": (1, "MyPy 2.x changes strictness defaults"),
    "pylint": (4, "Pylint 5.x may alter rule defaults and scoring"),
    "pytest-cov": (7, "Aligned with pytest 9 and CI coverage ratchet"),
    "customtkinter": (6, "7.x requires re-checking the desktop launcher and wizard"),
    "pillow": (13, "Stay on Pillow 13.x for desktop tooling stability"),
    "ipython": (8, "IPython 9.x drops Python 3.10 support"),
    # 3.x removes send_default_pii/include_local_variables/push_scope, which
    # utils/sentry_config.py relies on to keep child data out of error reports,
    # and collects request bodies and user info by default.
    "sentry-sdk": (2, "3.x removes the PII controls utils/sentry_config.py uses"),
}

NPM_MAJOR_HOLDS: Dict[str, Tuple[int, str]] = {
    "next": (16, "Stay on Next.js 16.x until explicit 17.x migration"),
    "framer-motion": (12, "Stay on Framer Motion 12.x until explicit major migration"),
    "typescript": (5, "Next.js support for the TypeScript 7 compiler is experimental"),
    "@types/node": (22, "Matches the Node.js 22 runtime that builds the website"),
}

_PIN_LINE_RE = re.compile(
    r"^(?P<prefix>\s*)(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)"
    r"(?P<extras>\[[^\]]*\])?"
    r"(?P<op>\s*==\s*)"
    r"(?P<version>[^\s;#\\]+)"
    r"(?P<suffix>.*)$"
)
# requirements.lock is compiled for the Docker image: Linux on x86-64.
_LOCK_SYSTEM = {
    "os_name": "posix",
    "sys_platform": "linux",
    "platform_system": "Linux",
    "platform_machine": "x86_64",
}
_NPM_VER_RE = re.compile(r"^(?P<prefix>[\^~]?)(?P<version>\d+\.\d+\.\d+.*)$")


def canon_name(name: str) -> str:
    """PEP 503 canonical package name (lowercase, runs of ``-_.`` collapsed)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _parse_version_safe(raw: str) -> Optional[Version]:
    try:
        return Version(raw.lstrip("vV"))
    except InvalidVersion:
        return None


def classify_bump(current: str, target: str) -> str:
    """Classify a version change as ``patch``, ``minor``, ``major``, or ``same``."""
    cur_v = _parse_version_safe(current)
    tgt_v = _parse_version_safe(target)
    if cur_v is None or tgt_v is None:
        return "same" if current == target else "minor"
    if tgt_v <= cur_v:
        return "same"
    if tgt_v.major != cur_v.major:
        return "major"
    if tgt_v.minor != cur_v.minor:
        return "minor"
    return "patch"


@dataclass
class PackageUpdate:
    """Represents a single dependency's current vs available version."""

    ecosystem: str  # "python" | "npm"
    manifest: str
    name: str
    current: str
    target: str  # recommended safe target (respecting holds unless include_major)
    latest: str  # absolute latest stable on registry
    bump: str  # "patch" | "minor" | "major" | "same"
    held_reason: Optional[str] = None

    @property
    def has_safe_update(self) -> bool:
        return self.target != self.current and self.bump != "same"


@dataclass
class ReleaseStatus:
    """Current running app version vs latest published GitHub release."""

    current_version: str
    latest_version: Optional[str] = None
    update_available: bool = False
    release_url: Optional[str] = None
    published_at: Optional[str] = None
    error: Optional[str] = None


@dataclass
class LockSyncStatus:
    """Result of verifying ``requirements.lock`` containment against ``requirements.txt``."""

    in_sync: bool
    pinned_count: int
    locked_count: int
    problems: List[str] = field(default_factory=list)


@dataclass
class UpdateReport:
    """Full dependency + application release status report."""

    checked_at: str
    release: ReleaseStatus
    lock_sync: LockSyncStatus
    packages: List[PackageUpdate] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    offline: bool = False

    def to_dict(self) -> Dict[str, Any]:
        outdated = [p for p in self.packages if p.has_safe_update]
        major_held = [
            p for p in self.packages if p.latest != p.target and p.held_reason
        ]
        return {
            "checked_at": self.checked_at,
            "offline": self.offline,
            "release": asdict(self.release),
            "lock_sync": asdict(self.lock_sync),
            "summary": {
                "total_checked": len(self.packages),
                "safe_updates_available": len(outdated),
                "major_updates_held": len(major_held),
            },
            "packages": [
                {**asdict(p), "has_safe_update": p.has_safe_update}
                for p in self.packages
            ],
            "errors": list(self.errors),
        }


def _is_for_the_lock(suffix: str) -> bool:
    """Whether the system that the lock is made for installs a pin with this suffix.

    An unreadable marker counts as yes: a false alarm is better than a package
    that is silently missing from the image.
    """
    before, separator, marker = suffix.split("#")[0].rstrip("\\ ").partition(";")
    if before.strip() or not separator:
        return True
    try:
        return Marker(marker.strip()).evaluate(dict(_LOCK_SYSTEM))
    except InvalidMarker:
        return True


def parse_python_pins(
    path: Path, *, for_the_lock: bool = False
) -> Dict[str, Tuple[str, str]]:
    """Return ``{canonical_name: (original_name, pinned_version)}`` from a requirements file.

    ``for_the_lock`` leaves out pins that ``requirements.lock`` can't hold because
    their marker is for another system.
    """
    pins: Dict[str, Tuple[str, str]] = {}
    if not path.exists():
        return pins
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("-"):
            continue
        m = _PIN_LINE_RE.match(line)
        if m and (not for_the_lock or _is_for_the_lock(m.group("suffix"))):
            orig = m.group("name")
            pins[canon_name(orig)] = (orig, m.group("version"))
    return pins


def check_lockfile_sync(repo_root: Path = REPO_ROOT) -> LockSyncStatus:
    """Verify every ``==`` pin in ``requirements.txt`` matches ``requirements.lock``."""
    req_path = repo_root / "requirements.txt"
    lock_path = repo_root / "requirements.lock"
    if not req_path.exists() or not lock_path.exists():
        return LockSyncStatus(
            in_sync=False,
            pinned_count=0,
            locked_count=0,
            problems=["requirements.txt or requirements.lock missing"],
        )

    reqs = {
        k: v for k, (_, v) in parse_python_pins(req_path, for_the_lock=True).items()
    }
    lock = {k: v for k, (_, v) in parse_python_pins(lock_path).items()}
    problems: List[str] = []
    for name, ver in sorted(reqs.items()):
        if name not in lock:
            problems.append(f"{name}=={ver} is missing from requirements.lock")
        elif lock[name] != ver:
            problems.append(
                f"{name} is pinned to {ver} but requirements.lock has {lock[name]}"
            )
    return LockSyncStatus(
        in_sync=(len(reqs) > 0 and not problems),
        pinned_count=len(reqs),
        locked_count=len(lock),
        problems=problems,
    )


def _default_http_get(url: str, timeout: float = 8.0) -> Tuple[int, Dict[str, Any]]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "snflwr.ai-updater/1.0",
    }
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url, headers=headers)
        data = resp.json() if resp.status_code == 200 else {}
        return resp.status_code, data


def _choose_target_version(
    current: str,
    stable_versions: List[Version],
    *,
    max_major: Optional[int],
    include_major: bool,
) -> Tuple[str, str]:
    """Select ``(recommended_target, absolute_latest)`` from stable registry versions."""
    cur_v = _parse_version_safe(current)
    if not stable_versions:
        return current, current

    latest_v = max(stable_versions)
    if cur_v is None:
        return str(latest_v), str(latest_v)

    if include_major:
        cap_major = max_major
    else:
        cap_major = (
            min(cur_v.major, max_major) if max_major is not None else cur_v.major
        )

    eligible = [v for v in stable_versions if cap_major is None or v.major <= cap_major]
    target_v = max(eligible, default=cur_v)
    if target_v < cur_v:
        target_v = cur_v
    return str(target_v), str(latest_v)


def query_pypi_versions(
    package_name: str,
    *,
    http_get: Callable[[str, float], Tuple[int, Dict[str, Any]]] = _default_http_get,
    timeout: float = 8.0,
) -> List[Version]:
    """Fetch non-yanked, stable release versions for a Python package from PyPI."""
    status, data = http_get(f"https://pypi.org/pypi/{package_name}/json", timeout)
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"PyPI returned HTTP {status} for {package_name}")

    releases = data.get("releases") or {}
    stable: List[Version] = []
    for raw_ver, files in releases.items():
        if not files or all(f.get("yanked") for f in files):
            continue
        pv = _parse_version_safe(raw_ver)
        if pv is not None and not pv.is_prerelease and not pv.is_devrelease:
            stable.append(pv)
    if not stable:
        info_ver = (data.get("info") or {}).get("version")
        pv = _parse_version_safe(str(info_ver or ""))
        if pv is not None:
            stable.append(pv)
    return stable


def query_npm_versions(
    package_name: str,
    *,
    http_get: Callable[[str, float], Tuple[int, Dict[str, Any]]] = _default_http_get,
    timeout: float = 8.0,
) -> List[Version]:
    """Fetch stable release versions for an npm package from the npm registry."""
    encoded = package_name.replace("/", "%2F")
    status, data = http_get(f"https://registry.npmjs.org/{encoded}", timeout)
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"npm registry returned HTTP {status} for {package_name}")

    versions_map = data.get("versions") or {}
    stable: List[Version] = []
    for raw_ver, meta in versions_map.items():
        if isinstance(meta, dict) and meta.get("deprecated"):
            continue
        pv = _parse_version_safe(raw_ver)
        if pv is not None and not pv.is_prerelease and not pv.is_devrelease:
            stable.append(pv)
    return stable


def check_app_release(
    current_version: str,
    *,
    repo: str = DEFAULT_GITHUB_REPO,
    http_get: Callable[[str, float], Tuple[int, Dict[str, Any]]] = _default_http_get,
    timeout: float = 6.0,
) -> ReleaseStatus:
    """Check GitHub Releases for a newer snflwr.ai release."""
    try:
        status, data = http_get(
            f"https://api.github.com/repos/{repo}/releases/latest", timeout
        )
        if status == 404:
            return ReleaseStatus(
                current_version=current_version,
                latest_version=current_version,
                update_available=False,
                release_url=f"https://github.com/{repo}/releases",
            )
        if status != 200 or not isinstance(data, dict):
            return ReleaseStatus(
                current_version=current_version,
                error=f"GitHub API returned HTTP {status}",
            )
        tag = str(data.get("tag_name") or "").lstrip("vV")
        cur_v = _parse_version_safe(current_version)
        lat_v = _parse_version_safe(tag)
        available = bool(cur_v and lat_v and lat_v > cur_v)
        return ReleaseStatus(
            current_version=current_version,
            latest_version=tag or current_version,
            update_available=available,
            release_url=data.get("html_url"),
            published_at=data.get("published_at"),
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        return ReleaseStatus(
            current_version=current_version,
            error=str(exc),
        )


def read_app_version(repo_root: Path = REPO_ROOT) -> str:
    """Read ``__version__`` from ``api/__init__.py`` without importing the app."""
    init_file = repo_root / "api" / "__init__.py"
    if init_file.exists():
        m = re.search(
            r'^__version__\s*=\s*["\']([^"\']+)["\']',
            init_file.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
        if m:
            return m.group(1)
    return "0.0.0"


def check_all_updates(
    repo_root: Path = REPO_ROOT,
    *,
    current_version: Optional[str] = None,
    include_major: bool = False,
    check_network: bool = True,
    http_get: Callable[[str, float], Tuple[int, Dict[str, Any]]] = _default_http_get,
) -> UpdateReport:
    """Audit all Python and website npm manifests plus app release & lock sync."""
    if current_version is None:
        current_version = read_app_version(repo_root)

    checked_at = datetime.now(timezone.utc).isoformat()
    lock_sync = check_lockfile_sync(repo_root)

    if not check_network:
        return UpdateReport(
            checked_at=checked_at,
            release=ReleaseStatus(current_version=current_version),
            lock_sync=lock_sync,
            offline=True,
        )

    errors: List[str] = []
    release = check_app_release(current_version, http_get=http_get)

    # Collect unique Python packages across all manifests.
    py_entries: List[Tuple[str, str, str]] = []
    unique_py: set[str] = set()
    for rel in PYTHON_MANIFESTS:
        pins = parse_python_pins(repo_root / rel)
        for cname, (orig, ver) in sorted(pins.items()):
            py_entries.append((rel, orig, ver))
            unique_py.add(cname)

    # Collect website npm direct dependencies.
    npm_entries: List[Tuple[str, str, str]] = []
    pkg_json = repo_root / "website" / "package.json"
    if pkg_json.exists():
        try:
            pkg_data = json.loads(pkg_json.read_text(encoding="utf-8"))
            for section in ("dependencies", "devDependencies"):
                for name, spec in sorted((pkg_data.get(section) or {}).items()):
                    m = _NPM_VER_RE.match(str(spec).strip())
                    if m:
                        npm_entries.append(
                            ("website/package.json", name, m.group("version"))
                        )
        except (OSError, ValueError) as exc:
            errors.append(f"Failed to parse website/package.json: {exc}")

    # Query PyPI and npm concurrently.
    py_cache: Dict[str, List[Version]] = {}
    npm_cache: Dict[str, List[Version]] = {}

    def _fetch_py(cname: str) -> Tuple[str, Optional[List[Version]], Optional[str]]:
        try:
            return cname, query_pypi_versions(cname, http_get=http_get), None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return cname, None, str(exc)

    def _fetch_npm(name: str) -> Tuple[str, Optional[List[Version]], Optional[str]]:
        try:
            return name, query_npm_versions(name, http_get=http_get), None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return name, None, str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        py_futs = [pool.submit(_fetch_py, c) for c in sorted(unique_py)]
        npm_futs = [
            pool.submit(_fetch_npm, n) for n in sorted({e[1] for e in npm_entries})
        ]
        for fut in py_futs:
            cname, vers, err = fut.result()
            if err:
                errors.append(f"PyPI lookup failed for {cname}: {err}")
            elif vers is not None:
                py_cache[cname] = vers
        for fut in npm_futs:
            name, vers, err = fut.result()
            if err:
                errors.append(f"npm lookup failed for {name}: {err}")
            elif vers is not None:
                npm_cache[name] = vers

    packages: List[PackageUpdate] = []
    for rel, orig, cur in py_entries:
        cname = canon_name(orig)
        vers = py_cache.get(cname)
        if not vers:
            continue
        hold = PYTHON_MAJOR_HOLDS.get(cname)
        max_maj = hold[0] if hold else None
        target, latest = _choose_target_version(
            cur, vers, max_major=max_maj, include_major=include_major
        )
        held_reason = hold[1] if (hold and latest != target) else None
        if not held_reason and latest != target and not include_major:
            held_reason = "Major version bump skipped (pass --include-major to opt in)"
        packages.append(
            PackageUpdate(
                ecosystem="python",
                manifest=rel,
                name=orig,
                current=cur,
                target=target,
                latest=latest,
                bump=classify_bump(cur, target),
                held_reason=held_reason,
            )
        )

    for rel, name, cur in npm_entries:
        vers = npm_cache.get(name)
        if not vers:
            continue
        hold = NPM_MAJOR_HOLDS.get(name)
        max_maj = hold[0] if hold else None
        target, latest = _choose_target_version(
            cur, vers, max_major=max_maj, include_major=include_major
        )
        held_reason = hold[1] if (hold and latest != target) else None
        if not held_reason and latest != target and not include_major:
            held_reason = "Major version bump skipped (pass --include-major to opt in)"
        packages.append(
            PackageUpdate(
                ecosystem="npm",
                manifest=rel,
                name=name,
                current=cur,
                target=target,
                latest=latest,
                bump=classify_bump(cur, target),
                held_reason=held_reason,
            )
        )

    offline = bool(errors) and not packages and bool(release.error)
    return UpdateReport(
        checked_at=checked_at,
        release=release,
        lock_sync=lock_sync,
        packages=packages,
        errors=errors,
        offline=offline,
    )


def rewrite_requirements_file(path: Path, updates: Dict[str, str]) -> List[str]:
    """Rewrite ``==`` version pins in ``path`` while preserving extras & comments.

    Args:
        path: Path to requirements file.
        updates: Mapping of ``canonical_name -> new_version``.

    Returns:
        List of human-readable change descriptions.
    """
    changes: List[str] = []
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    new_lines: List[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("-"):
            new_lines.append(line)
            continue
        m = _PIN_LINE_RE.match(line.rstrip("\r\n"))
        if m:
            cname = canon_name(m.group("name"))
            cur_ver = m.group("version")
            new_ver = updates.get(cname)
            if new_ver and new_ver != cur_ver:
                eol = (
                    "\r\n"
                    if line.endswith("\r\n")
                    else ("\n" if line.endswith("\n") else "")
                )
                rebuilt = (
                    f"{m.group('prefix')}{m.group('name')}{m.group('extras') or ''}"
                    f"{m.group('op')}{new_ver}{m.group('suffix')}{eol}"
                )
                new_lines.append(rebuilt)
                changes.append(f"{path.name}: {m.group('name')} {cur_ver} -> {new_ver}")
                continue
        new_lines.append(line)
    if changes:
        path.write_text("".join(new_lines), encoding="utf-8")
    return changes


def rewrite_package_json(path: Path, updates: Dict[str, str]) -> List[str]:
    """Update dependency version specifiers in ``website/package.json``."""
    data = json.loads(path.read_text(encoding="utf-8"))
    changes: List[str] = []
    for section in ("dependencies", "devDependencies"):
        block = data.get(section)
        if not isinstance(block, dict):
            continue
        for name, spec in list(block.items()):
            new_ver = updates.get(name)
            if not new_ver:
                continue
            m = _NPM_VER_RE.match(str(spec).strip())
            if m and m.group("version") != new_ver:
                prefix = m.group("prefix") or "^"
                block[name] = f"{prefix}{new_ver}"
                changes.append(f"{path.name}: {name} {m.group('version')} -> {new_ver}")
    if changes:
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return changes


def recompile_requirements_lock(
    repo_root: Path = REPO_ROOT,
    *,
    python_version: str = "3.12",
) -> Tuple[bool, str]:
    """Regenerate hash-locked ``requirements.lock`` via ``uv`` or ``pip-compile``."""
    uv_bin = shutil.which("uv")
    pip_compile_bin = shutil.which("pip-compile")

    if uv_bin:
        cmd = [
            uv_bin,
            "pip",
            "compile",
            "--generate-hashes",
            "--allow-unsafe",
            "--python-version",
            python_version,
            "--output-file",
            "requirements.lock",
            "requirements.txt",
        ]
    elif pip_compile_bin:
        cmd = [
            pip_compile_bin,
            "--allow-unsafe",
            "--generate-hashes",
            "--output-file=requirements.lock",
            "requirements.txt",
        ]
    else:
        return False, "Neither 'uv' nor 'pip-compile' is installed on PATH"

    proc = subprocess.run(
        cmd,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "lock compilation failed").strip()
    return True, f"Compiled requirements.lock using {Path(cmd[0]).name}"


def apply_updates(
    repo_root: Path = REPO_ROOT,
    *,
    include_major: bool = False,
    skip_npm: bool = False,
    verify: bool = False,
    only_manifests: Optional[List[str]] = None,
    http_get: Callable[[str, float], Tuple[int, Dict[str, Any]]] = _default_http_get,
) -> Dict[str, Any]:
    """Transactionally update manifests + lockfiles, rolling back on failure."""
    report = check_all_updates(
        repo_root, include_major=include_major, check_network=True, http_get=http_get
    )
    candidates = [p for p in report.packages if p.has_safe_update]
    if only_manifests:
        allowed = set(only_manifests)
        candidates = [p for p in candidates if p.manifest in allowed]
    if skip_npm:
        candidates = [p for p in candidates if p.ecosystem != "npm"]

    if not candidates:
        return {
            "success": True,
            "applied": [],
            "rolled_back": False,
            "message": "All dependencies are already up to date.",
        }

    # Snapshot every file we may touch so we can roll back atomically.
    tracked_paths = [
        repo_root / rel
        for rel in (
            *PYTHON_MANIFESTS,
            "requirements.lock",
            "website/package.json",
            "website/package-lock.json",
        )
        if (repo_root / rel).exists()
    ]
    snapshots: Dict[Path, bytes] = {p: p.read_bytes() for p in tracked_paths}

    def _rollback() -> None:
        for path, content in snapshots.items():
            path.write_bytes(content)

    applied: List[str] = []
    try:
        # 1. Rewrite Python manifests.
        by_manifest: Dict[str, Dict[str, str]] = {}
        for item in candidates:
            if item.ecosystem == "python":
                by_manifest.setdefault(item.manifest, {})[
                    canon_name(item.name)
                ] = item.target

        for rel, updates in by_manifest.items():
            applied.extend(rewrite_requirements_file(repo_root / rel, updates))

        # 2. Recompile hash-locked requirements.lock if requirements.txt changed.
        if "requirements.txt" in by_manifest:
            ok_lock, lock_msg = recompile_requirements_lock(repo_root)
            if not ok_lock:
                _rollback()
                return {
                    "success": False,
                    "applied": [],
                    "rolled_back": True,
                    "message": f"Lockfile compilation failed (rolled back): {lock_msg}",
                }
            sync = check_lockfile_sync(repo_root)
            if not sync.in_sync:
                _rollback()
                return {
                    "success": False,
                    "applied": [],
                    "rolled_back": True,
                    "message": f"Lockfile drift after compile (rolled back): {sync.problems}",
                }

        # 3. Update website/package.json + package-lock.json.
        npm_updates = {
            item.name: item.target for item in candidates if item.ecosystem == "npm"
        }
        if npm_updates and not skip_npm:
            pkg_json = repo_root / "website" / "package.json"
            applied.extend(rewrite_package_json(pkg_json, npm_updates))
            npm_bin = shutil.which("npm")
            if npm_bin:
                npm_cmd = [
                    npm_bin,
                    "--prefix",
                    "website",
                    "install",
                    "--package-lock-only",
                ]
                npm_proc = subprocess.run(
                    npm_cmd,
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if npm_proc.returncode != 0 and "EALLOWREMOTE" in (
                    npm_proc.stderr or ""
                ):
                    npm_proc = subprocess.run(
                        [*npm_cmd, "--allow-remote=all"],
                        cwd=str(repo_root),
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                if npm_proc.returncode != 0:
                    _rollback()
                    return {
                        "success": False,
                        "applied": [],
                        "rolled_back": True,
                        "message": f"npm lock update failed (rolled back): {npm_proc.stderr.strip()}",
                    }

        # 4. Optional post-update verification.
        if verify:
            sync_proc = subprocess.run(
                [sys.executable, "-B", "scripts/check_lock_sync.py"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            if sync_proc.returncode != 0:
                _rollback()
                return {
                    "success": False,
                    "applied": [],
                    "rolled_back": True,
                    "message": f"Verification failed (rolled back): {sync_proc.stderr.strip()}",
                }

        return {
            "success": True,
            "applied": applied,
            "rolled_back": False,
            "message": f"Applied {len(applied)} package update(s).",
        }
    except Exception as exc:  # pylint: disable=broad-exception-caught
        _rollback()
        return {
            "success": False,
            "applied": [],
            "rolled_back": True,
            "message": f"Unexpected update error (rolled back): {exc}",
        }


# Lightweight in-process cache so repeated Admin UI visits do not hammer PyPI/GitHub.
_REPORT_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_CACHE_TTL_SECONDS = 900.0


def get_cached_update_report(
    repo_root: Path = REPO_ROOT,
    *,
    force_refresh: bool = False,
    check_network: bool = True,
) -> Dict[str, Any]:
    """Return cached update report (refreshing every 15m or on explicit demand)."""
    now = time.monotonic()
    cached = _REPORT_CACHE.get("data")
    if (
        not force_refresh
        and cached is not None
        and (now - float(_REPORT_CACHE.get("ts", 0.0))) < _CACHE_TTL_SECONDS
    ):
        return dict(cached)

    report = check_all_updates(repo_root, check_network=check_network).to_dict()
    _REPORT_CACHE["ts"] = now
    _REPORT_CACHE["data"] = report
    return dict(report)
