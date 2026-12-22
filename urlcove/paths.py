"""Platform-specific paths for the cross-platform build."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DATA_NAME = "MityRamShortnerAI"


def package_dir() -> Path:
    """Directory containing the ``urlcove`` package (worker.py, ui/, js/)."""
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    """Persistent data directory (config.json, proxies.txt, history.json).

    Mirrors the original .NET ``AppServer`` which stored data in
    ``%LOCALAPPDATA%/MityRamShortnerAI``.  On macOS this becomes
    ``~/Library/Application Support/MityRamShortnerAI`` and on Linux
    ``$XDG_DATA_HOME/MityRamShortnerAI`` (or ``~/.local/share/...``).

    ``MITY_URLCOVE_DATA_DIR`` overrides the location (useful for tests and
    for keeping multiple profiles).
    """
    override = os.environ.get("MITY_URLCOVE_DATA_DIR", "").strip()
    if override:
        base = Path(override).expanduser()
    else:
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            base = Path(local_app_data).expanduser() / APP_DATA_NAME
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support" / APP_DATA_NAME
        else:
            xdg = os.environ.get("XDG_DATA_HOME", "").strip()
            root = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
            base = root / APP_DATA_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base
