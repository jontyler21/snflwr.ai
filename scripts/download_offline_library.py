#!/usr/bin/env python3
"""Curated K-12 Offline Reference Library downloader for Kiwix-Serve (.zim).

Populates `./data/library` (mounted into `snflwr-library`) with vetted,
ad-free, zero-tracker K-12 educational archives from official Kiwix mirrors
(`https://download.kiwix.org/zim/`).

Usage:
    python3 scripts/download_offline_library.py --list
    python3 scripts/download_offline_library.py --status
    python3 scripts/download_offline_library.py --pack starter
    python3 scripts/download_offline_library.py --pack simple_wiki,phet_science --dest ./data/library
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

KIWIX_BASE_URL = "https://download.kiwix.org/zim"


@dataclass(frozen=True)
class ZimPack:
    key: str
    title: str
    grades: str
    subdir: str
    prefix: str
    approx_size: str
    description: str


# Curated K-12 educational archives hosted on official download.kiwix.org
CATALOG: Dict[str, ZimPack] = {
    "simple_wiki": ZimPack(
        key="simple_wiki",
        title="Simple English Wikipedia (Mini)",
        grades="K-8",
        subdir="wikipedia",
        prefix="wikipedia_en_simple_all_mini_",
        approx_size="~250 MB",
        description="Accessible plain-English encyclopedia articles ideal for elementary and middle school.",
    ),
    "phet_science": ZimPack(
        key="phet_science",
        title="PhET Interactive Science & Math Simulations",
        grades="3-12",
        subdir="phet",
        prefix="phet_en_all_",
        approx_size="~65 MB",
        description="University of Colorado Boulder interactive physics, chemistry, biology, and math labs.",
    ),
    "gutenberg_classics": ZimPack(
        key="gutenberg_classics",
        title="Project Gutenberg Top Classics (English)",
        grades="5-12",
        subdir="gutenberg",
        prefix="gutenberg_en_top100_",
        approx_size="~55 MB",
        description="Public-domain literature classics (Shakespeare, Dickens, Twain, Austen) with zero ads.",
    ),
    "wiktionary_simple": ZimPack(
        key="wiktionary_simple",
        title="Simple English Wiktionary",
        grades="K-8",
        subdir="wiktionary",
        prefix="wiktionary_en_simple_all_nopic_",
        approx_size="~25 MB",
        description="Student-friendly offline dictionary for reading and vocabulary building.",
    ),
    "wiki_schools": ZimPack(
        key="wiki_schools",
        title="Wikipedia for Schools (Curated K-12)",
        grades="3-12",
        subdir="wikipedia",
        prefix="wikipedia_en_simple_all_maxi_",
        approx_size="~1.5 GB",
        description="Full illustrated Simple English Wikipedia with images for offline school research.",
    ),
}

BUNDLES: Dict[str, tuple[str, ...]] = {
    "starter": (
        "simple_wiki",
        "phet_science",
        "gutenberg_classics",
        "wiktionary_simple",
    ),
    "full": tuple(CATALOG.keys()),
}

_HREF_RE = re.compile(r'href="([^"]+\.zim)"', re.IGNORECASE)


def resolve_latest_zim_url(pack: ZimPack, *, timeout: int = 30) -> str:
    """Query Kiwix's official directory index and return the latest .zim URL for `pack`."""
    index_url = f"{KIWIX_BASE_URL}/{pack.subdir}/"
    req = urllib.request.Request(
        index_url, headers={"User-Agent": "snflwr.ai-offline-library/1.0"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    matches = [
        href
        for href in _HREF_RE.findall(html)
        if Path(urllib.parse.urlparse(href).path).name.startswith(pack.prefix)
    ]
    if not matches:
        raise RuntimeError(
            f"No .zim archive matching prefix '{pack.prefix}' found at {index_url}"
        )
    latest = sorted(set(matches))[-1]
    return urllib.parse.urljoin(index_url, latest)


def list_installed_zims(dest: Path) -> List[Dict[str, object]]:
    """Return installed .zim archives inside `dest` with sizes in MB."""
    if not dest.exists():
        return []
    out: List[Dict[str, object]] = []
    for p in sorted(dest.glob("*.zim")):
        if p.is_file():
            size_mb = round(p.stat().st_size / (1024 * 1024), 1)
            out.append({"filename": p.name, "size_mb": size_mb})
    return out


def download_file(url: str, dest_dir: Path, *, timeout: int = 60) -> Path:
    """Stream-download a verified .zim URL atomically (.part -> .zim)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.netloc != "download.kiwix.org":
        raise ValueError(f"Refusing untrusted download host: {url}")
    filename = Path(parsed.path).name
    if not filename.endswith(".zim") or "/" in filename or ".." in filename:
        raise ValueError(f"Invalid .zim filename: {filename}")

    dest_dir.mkdir(parents=True, exist_ok=True)
    target = (dest_dir / filename).resolve()
    if not target.is_relative_to(dest_dir.resolve()):
        raise ValueError("Path traversal rejected")
    if target.exists() and target.stat().st_size > 0:
        print(
            f"  [skip] {filename} already exists ({target.stat().st_size // (1024*1024)} MB)"
        )
        return target

    part = target.with_suffix(".zim.part")
    req = urllib.request.Request(
        url, headers={"User-Agent": "snflwr.ai-offline-library/1.0"}
    )
    total_bytes = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, part.open("wb") as fh:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            fh.write(chunk)
            total_bytes += len(chunk)

    if total_bytes == 0:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"Downloaded empty archive from {url}")

    part.rename(target)
    print(f"  [ok]   {filename} ({round(total_bytes / (1024 * 1024), 1)} MB)")
    return target


def expand_pack_selection(raw: str) -> List[ZimPack]:
    keys: List[str] = []
    for item in (raw or "").split(","):
        tok = item.strip().lower()
        if not tok:
            continue
        if tok in BUNDLES:
            keys.extend(BUNDLES[tok])
        elif tok in CATALOG:
            keys.append(tok)
        else:
            valid = ", ".join(sorted(list(BUNDLES.keys()) + list(CATALOG.keys())))
            raise ValueError(f"Unknown pack '{tok}'. Valid options: {valid}")
    deduped = list(dict.fromkeys(keys))
    return [CATALOG[k] for k in deduped]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Download curated K-12 offline reference .zim packs for snflwr.ai (Kiwix-Serve)"
    )
    ap.add_argument(
        "--list", action="store_true", help="List available curated K-12 packs"
    )
    ap.add_argument(
        "--status", action="store_true", help="Show installed .zim archives"
    )
    ap.add_argument(
        "--pack",
        default=None,
        help="Pack or bundle to download (e.g. 'starter', 'simple_wiki,phet_science')",
    )
    ap.add_argument(
        "--dest",
        default="./data/library",
        help="Target directory for .zim files (default: ./data/library)",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve and print download URLs without writing files",
    )
    args = ap.parse_args(argv)
    dest = Path(args.dest)

    if args.list:
        print("Curated K-12 Offline Reference Packs (Kiwix .zim):\n")
        for p in CATALOG.values():
            print(f"  {p.key:20s} [{p.grades:4s}] {p.approx_size:8s} — {p.title}")
            print(f"      {p.description}")
        print("\nBundles:")
        for bname, items in BUNDLES.items():
            print(f"  {bname:20s} -> {', '.join(items)}")
        return 0

    if args.status:
        installed = list_installed_zims(dest)
        if not installed:
            print(f"No .zim archives installed in {dest}.")
            print("Run: python3 scripts/download_offline_library.py --pack starter")
            return 0
        print(f"Installed offline library archives in {dest}:")
        for item in installed:
            print(f"  - {item['filename']} ({item['size_mb']} MB)")
        return 0

    if not args.pack:
        ap.print_help()
        return 1

    packs = expand_pack_selection(args.pack)
    for pack in packs:
        print(f"Resolving {pack.title} ({pack.approx_size})...")
        url = resolve_latest_zim_url(pack)
        if args.dry_run:
            print(f"  [dry-run] {url}")
        else:
            download_file(url, dest)

    if not args.dry_run:
        print(
            "\nDone! Start Kiwix offline library with:\n"
            "  docker compose -f docker/compose/docker-compose.home.yml "
            "-f docker/compose/docker-compose.tier1.yml --profile library up -d"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
