"""Nobody can hand out a USB image that doesn't start.

The image never had the files, the encryption driver, the certified tutor or the
chat page that snflwr.ai needs. docs/deployment/USB_DEPLOYMENT_GUIDE.md says what
works instead.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDE = "docs/deployment/USB_DEPLOYMENT_GUIDE.md"


def test_the_builder_says_why_it_stops_and_builds_nothing(tmp_path):
    out = tmp_path / "stick"
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_usb_image.py"), str(out)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "doesn't work yet" in result.stderr
    assert GUIDE in result.stderr
    assert "Traceback" not in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_the_guide_says_so_before_anything_else():
    text = (ROOT / GUIDE).read_text(encoding="utf-8")
    first_section = text.split("\n## ")[0]
    assert "doesn't work yet" in first_section
    assert "run_snflwr" not in text
