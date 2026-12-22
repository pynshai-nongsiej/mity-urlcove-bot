"""Desktop window hosting for macOS / Linux.

The original app showed the UI in an embedded WebView2 control inside a
1380x840 WinForms window.  For the cross-platform build we prefer a native
Chromium ``--app`` window (Google Chrome / Chromium / Edge / Brave) so the UI
looks and behaves like a standalone desktop app.  Optional fallbacks:
  * pywebview (if the user installed it)
  * the system default browser
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any

APP_TITLE = "Mity & Ram Urlcove Bot"
DEFAULT_WIDTH = 1380
DEFAULT_HEIGHT = 840


def find_chrome_binary() -> str | None:
    env_path = os.environ.get("MITY_APP_CHROME", "").strip()
    candidates: list[str | None] = [env_path] if env_path else []
    if sys.platform == "darwin":
        home = str(Path.home())
        candidates += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            f"{home}/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Opera.app/Contents/MacOS/Opera",
        ]
    else:
        for name in (
            "google-chrome",
            "google-chrome-stable",
            "chromium",
            "chromium-browser",
            "microsoft-edge",
            "microsoft-edge-stable",
            "brave-browser",
        ):
            candidates.append(shutil.which(name))
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    # Last resort: a Chromium/Chrome-for-Testing binary downloaded into
    # Playwright's browser cache (e.g. Linux without a system browser).
    try:
        from .worker import _find_playwright_browser

        cached = _find_playwright_browser(headless=False)
        if cached and Path(cached).is_file() and os.access(cached, os.X_OK):
            return cached
    except Exception:
        pass
    return None


def launch_app_window(
    url: str,
    data_dir: Path,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    mode: str = "auto",
) -> Any:
    """Open the app window.

    Returns a ``subprocess.Popen`` when a Chromium ``--app`` window was
    launched (caller should ``wait()`` for it to close), ``"webview"`` when
    pywebview ran and returned, or ``None`` when the default browser was used.
    """
    if mode in ("auto", "chrome"):
        chrome = find_chrome_binary()
        if chrome:
            profile_dir = Path(data_dir) / "AppWindow"
            profile_dir.mkdir(parents=True, exist_ok=True)
            args = [
                chrome,
                f"--app={url}",
                f"--user-data-dir={profile_dir}",
                f"--window-size={width},{height}",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            try:
                return subprocess.Popen(
                    args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            except Exception:
                pass

    if mode in ("auto", "webview"):
        try:
            import webview  # type: ignore

            webview.create_window(
                APP_TITLE, url, width=width, height=height, min_size=(1120, 700)
            )
            webview.start()
            return "webview"
        except Exception:
            pass

    try:
        webbrowser.open(url)
    except Exception:
        pass
    return None
