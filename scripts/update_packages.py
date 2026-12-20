#!/usr/bin/env python3
"""snflwr.ai dependency & release updater CLI.

Checks PyPI, npm (``website/``), ``requirements.lock`` sync, and GitHub Releases,
and optionally applies safe updates transactionally with automatic rollback.

Examples::

    python scripts/update_packages.py --check
    python scripts/update_packages.py --check --json
    python scripts/update_packages.py --apply --verify
    python scripts/update_packages.py --apply --include-major
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, List, Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_updater_module() -> Any:
    """Load core/updater.py without triggering core/__init__.py database init."""
    mod_name = "snflwr_updater_core"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(
        mod_name, _REPO_ROOT / "core" / "updater.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


_updater = _load_updater_module()
REPO_ROOT = _updater.REPO_ROOT
apply_updates = _updater.apply_updates
check_all_updates = _updater.check_all_updates


def build_parser() -> argparse.ArgumentParser:
    """Create CLI parser for the snflwr.ai package updater."""
    parser = argparse.ArgumentParser(
        description="Audit and safely update snflwr.ai Python and website dependencies"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        default=True,
        help="Check for available updates without modifying files (default)",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Apply safe updates, recompile requirements.lock, and update website lockfile",
    )
    parser.add_argument(
        "--include-major",
        action="store_true",
        help="Include major version bumps (still respects explicit compatibility holds)",
    )
    parser.add_argument(
        "--skip-npm",
        action="store_true",
        help="Skip website/package.json npm updates",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run post-update lockfile verification (rolls back automatically on failure)",
    )
    parser.add_argument(
        "--manifest",
        action="append",
        dest="manifests",
        default=None,
        help="Restrict --apply to specific manifest(s), e.g. --manifest requirements.txt",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit machine-readable JSON output",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Execute updater check or apply mode."""
    args = build_parser().parse_args(argv)

    if args.apply:
        result = apply_updates(
            REPO_ROOT,
            include_major=args.include_major,
            skip_npm=args.skip_npm,
            verify=args.verify,
            only_manifests=args.manifests,
        )
        if args.json_output:
            print(json.dumps(result, indent=2))
        else:
            status = "OK" if result["success"] else "FAILED"
            print(f"[{status}] {result['message']}")
            for item in result.get("applied", []):
                print(f"  - {item}")
        return 0 if result["success"] else 1

    report = check_all_updates(REPO_ROOT, include_major=args.include_major)
    data = report.to_dict()
    if args.json_output:
        print(json.dumps(data, indent=2))
        return 0

    rel = report.release
    print(f"snflwr.ai version: {rel.current_version}", end="")
    if rel.update_available and rel.latest_version:
        print(f"  (update available: {rel.latest_version} -> {rel.release_url})")
    elif rel.error:
        print(f"  (release check unavailable: {rel.error})")
    else:
        print("  (up to date)")

    ls = report.lock_sync
    lock_state = "IN SYNC" if ls.in_sync else "DRIFTED"
    print(
        f"requirements.lock: {lock_state} "
        f"({ls.pinned_count} pins checked against {ls.locked_count} locked)"
    )

    outdated = [p for p in report.packages if p.has_safe_update]
    held = [p for p in report.packages if p.latest != p.target and p.held_reason]
    print(
        f"Packages checked: {len(report.packages)} | "
        f"Safe updates available: {len(outdated)} | Major updates held: {len(held)}"
    )
    if outdated:
        print("\nSafe updates available:")
        for p in outdated:
            print(
                f"  [{p.bump:5}] {p.manifest:<32} {p.name:<22} "
                f"{p.current} -> {p.target}"
            )
    if held:
        print("\nHeld major updates:")
        for p in held:
            print(
                f"  [held ] {p.manifest:<32} {p.name:<22} "
                f"{p.target} (latest {p.latest}: {p.held_reason})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
