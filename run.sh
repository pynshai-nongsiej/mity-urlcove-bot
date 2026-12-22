#!/usr/bin/env bash
# Launch the Mity & Ram Urlcove Bot cross-platform app.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ -x "$APP_DIR/.venv/bin/python" ]; then
  PY="$APP_DIR/.venv/bin/python"
elif [ -n "${PYTHON:-}" ]; then
  PY="$PYTHON"
else
  PY="python3"
fi

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "error: Python interpreter '$PY' not found. Run ./install.sh first." >&2
  exit 1
fi

# Fail early with a helpful message when Playwright is missing.
if ! "$PY" -c "import playwright" >/dev/null 2>&1; then
  echo "error: the 'playwright' Python package is not installed for $PY." >&2
  echo "       Run $APP_DIR/install.sh (or: $PY -m pip install -r $APP_DIR/requirements.txt)." >&2
  exit 1
fi

cd "$APP_DIR"
exec "$PY" -m urlcove "$@"
