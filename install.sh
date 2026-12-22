#!/usr/bin/env bash
# Install the Mity & Ram Urlcove Bot cross-platform app into a local .venv.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PYTHON:-python3}"
INSTALL_BROWSER=1
INSTALL_PIP=1

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Creates ./.venv, installs Python dependencies (Playwright) and downloads
Playwright's Chromium browser so the app works even without Google Chrome.

Options:
  --python PATH     Interpreter used to create the virtualenv (default: python3, or $PYTHON)
  --no-browser      Skip `playwright install chromium`
  --no-pip          Skip `pip install -r requirements.txt`
  -h, --help        Show this help

Google Chrome / Chromium is detected automatically at runtime; the Playwright
Chromium download is only a fallback for machines without a system browser.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --python)
      [ $# -ge 2 ] || { echo "error: --python requires a path" >&2; exit 2; }
      PYTHON_BIN="$2"
      shift 2
      ;;
    --no-browser)
      INSTALL_BROWSER=0
      shift
      ;;
    --no-pip)
      INSTALL_PIP=0
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown option '$1' (try --help)" >&2
      exit 2
      ;;
  esac
done

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "error: Python interpreter '$PYTHON_BIN' not found. Use --python PATH or set PYTHON." >&2
  exit 1
fi

"$PYTHON_BIN" - <<'PY'
import sys
if sys.version_info < (3, 9):
    raise SystemExit(
        f"error: Python 3.9+ is required (found {sys.version.split()[0]} at {sys.executable})"
    )
PY

VENV="$APP_DIR/.venv"
if [ ! -x "$VENV/bin/python" ]; then
  echo "==> Creating virtual environment at $VENV"
  "$PYTHON_BIN" -m venv "$VENV"
else
  echo "==> Reusing virtual environment at $VENV"
fi
VPY="$VENV/bin/python"

if [ "$INSTALL_PIP" -eq 1 ]; then
  echo "==> Installing Python dependencies"
  "$VPY" -m pip install --disable-pip-version-check -q -r "$APP_DIR/requirements.txt"
fi

if [ "$INSTALL_BROWSER" -eq 1 ]; then
  echo "==> Installing Playwright Chromium (fallback browser; skip with --no-browser)"
  if ! "$VPY" -m playwright install chromium; then
    echo "warning: 'playwright install chromium' failed. Install Google Chrome/Chromium" >&2
    echo "         or re-run with network access; the app will still work if a" >&2
    echo "         system Chrome/Chromium or existing Playwright browser is present." >&2
  fi
fi

echo
echo "Installed successfully."
echo "  Run the desktop app : $APP_DIR/run.sh"
echo "  Run server only     : $APP_DIR/run.sh --no-window --port 8765"
echo "  Run tests           : $VENV/bin/python -m pytest tests -q"
