#!/usr/bin/env python3
"""Regenerate assets/icon.png and assets/icon.icns from urlcove/ui/logo.png.

Requires Pillow (only needed when rebuilding icons).  On macOS the .icns is
produced with ``iconutil``; elsewhere the script writes only the PNG.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "urlcove" / "ui" / "logo.png"
OUT_DIR = ROOT / "assets"
BG = (10, 15, 12, 255)  # #0a0f0c, matches the app's dark background

ICNS_SIZES = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    logo = Image.open(SRC).convert("RGBA")
    side = max(logo.size)
    canvas = Image.new("RGBA", (side, side), BG)
    canvas.alpha_composite(logo, ((side - logo.width) // 2, (side - logo.height) // 2))
    icon = canvas.resize((1024, 1024), Image.LANCZOS)
    png_path = OUT_DIR / "icon.png"
    icon.save(png_path, "PNG")
    print(f"wrote {png_path.relative_to(ROOT)} ({icon.width}x{icon.height})")

    iconutil = shutil.which("iconutil")
    if iconutil and sys.platform == "darwin":
        with tempfile.TemporaryDirectory(prefix="urlcove-iconset-") as tmp:
            iconset = Path(tmp) / "icon.iconset"
            iconset.mkdir()
            for name, size in ICNS_SIZES:
                icon.resize((size, size), Image.LANCZOS).save(iconset / name, "PNG")
            icns_path = OUT_DIR / "icon.icns"
            subprocess.run(
                [iconutil, "-c", "icns", str(iconset), "-o", str(icns_path)], check=True
            )
            print(f"wrote {icns_path.relative_to(ROOT)}")
    else:
        print("iconutil not available; skipped .icns generation", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
