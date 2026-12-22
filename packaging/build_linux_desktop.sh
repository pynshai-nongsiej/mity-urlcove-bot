#!/usr/bin/env bash
# Install the app as a Linux desktop application (XDG layout).
#
# Defaults (override with flags or environment variables):
#   DEST      ~/.local/share/mity-urlcove          application files
#   BIN_DIR   ~/.local/bin                          `mity-urlcove` launcher
#   APPS_DIR  ~/.local/share/applications           mity-urlcove.desktop
#
# Run ./install.sh first so .venv exists; it is copied into DEST (unless
# --no-venv) and the launcher uses it when present.  Without .venv the app
# runs with `python3` from PATH, which then needs the `playwright` package
# and Google Chrome / Chromium (or a Playwright browser).
set -euo pipefail

APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${DEST:-$HOME/.local/share/mity-urlcove}"
BIN_DIR="${BIN_DIR:-$HOME/.local/bin}"
APPS_DIR="${APPS_DIR:-$HOME/.local/share/applications}"
INCLUDE_VENV=1
INSTALL_DESKTOP=1

usage() {
  cat <<'EOF'
Usage: packaging/build_linux_desktop.sh [--dest DIR] [--bin-dir DIR] [--apps-dir DIR]
                                        [--no-venv] [--no-desktop]

Copies the application into DEST, creates a `mity-urlcove` launcher in
BIN_DIR and installs a freedesktop .desktop entry in APPS_DIR.

  --dest DIR       Application directory (default: ~/.local/share/mity-urlcove)
  --bin-dir DIR    Directory for the CLI launcher (default: ~/.local/bin)
  --apps-dir DIR   Directory for .desktop files (default: ~/.local/share/applications)
  --no-venv        Do not copy .venv (smaller install; needs system Python packages)
  --no-desktop     Write mity-urlcove.desktop into DEST only, do not install it in APPS_DIR

Afterwards run `mity-urlcove` (ensure BIN_DIR is in PATH) or find
"Mity & Ram Urlcove Bot" in the applications menu.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dest) [ $# -ge 2 ] || { echo "error: --dest requires a path" >&2; exit 2; }; DEST="$2"; shift 2 ;;
    --bin-dir) [ $# -ge 2 ] || { echo "error: --bin-dir requires a path" >&2; exit 2; }; BIN_DIR="$2"; shift 2 ;;
    --apps-dir) [ $# -ge 2 ] || { echo "error: --apps-dir requires a path" >&2; exit 2; }; APPS_DIR="$2"; shift 2 ;;
    --no-venv) INCLUDE_VENV=0; shift ;;
    --no-desktop) INSTALL_DESKTOP=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option '$1'" >&2; exit 2 ;;
  esac
done

DEST="${DEST/#\~/$HOME}"
BIN_DIR="${BIN_DIR/#\~/$HOME}"
APPS_DIR="${APPS_DIR/#\~/$HOME}"

mkdir -p "$(dirname "$DEST")"
DEST_PARENT="$(cd "$(dirname "$DEST")" && pwd)"
DEST="$DEST_PARENT/$(basename "$DEST")"
if [ "$DEST" = "$APP_ROOT" ]; then
  echo "error: refusing to install over the source directory ($DEST)" >&2
  exit 1
fi

if [ ! -f "$APP_ROOT/assets/icon.png" ]; then
  echo "==> assets/icon.png missing; generating icons (requires Pillow)"
  python3 "$APP_ROOT/packaging/make_icons.py"
fi

echo "==> Installing application files to $DEST"
rm -rf "$DEST"
mkdir -p "$DEST"
cp -R "$APP_ROOT/urlcove" "$DEST/urlcove"
find "$DEST/urlcove" -name "__pycache__" -type d -prune -exec rm -rf {} +
cp "$APP_ROOT/run.sh" "$DEST/run.sh"
cp "$APP_ROOT/requirements.txt" "$DEST/requirements.txt"
cp "$APP_ROOT/README.md" "$DEST/README.md" 2>/dev/null || true
mkdir -p "$DEST/assets"
cp "$APP_ROOT/assets/icon.png" "$DEST/assets/icon.png"
chmod +x "$DEST/run.sh"

if [ "$INCLUDE_VENV" -eq 1 ] && [ -x "$APP_ROOT/.venv/bin/python" ]; then
  echo "==> Copying .venv"
  cp -R "$APP_ROOT/.venv" "$DEST/.venv"
  find "$DEST/.venv" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
else
  echo "==> No .venv copied (launcher will use python3 from PATH)"
fi

EXEC_PATH="$DEST/run.sh"
DESKTOP_CONTENT="[Desktop Entry]
Type=Application
Version=1.0
Name=Mity & Ram Urlcove Bot
Comment=Cross-platform URL flow processor
Exec=\"$EXEC_PATH\"
Icon=$DEST/assets/icon.png
Terminal=false
Categories=Network;Utility;
StartupNotify=true
StartupWMClass=MityUrlcoveBot
"

printf '%s' "$DESKTOP_CONTENT" > "$DEST/mity-urlcove.desktop"
if [ "$INSTALL_DESKTOP" -eq 1 ]; then
  mkdir -p "$APPS_DIR"
  cp "$DEST/mity-urlcove.desktop" "$APPS_DIR/mity-urlcove.desktop"
  chmod +x "$APPS_DIR/mity-urlcove.desktop"
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
  fi
fi

mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/mity-urlcove" <<LAUNCHER
#!/bin/sh
exec "$DEST/run.sh" "\$@"
LAUNCHER
chmod +x "$BIN_DIR/mity-urlcove"

echo
echo "Installed:"
echo "  App files       : $DEST"
echo "  Launcher        : $BIN_DIR/mity-urlcove"
if [ "$INSTALL_DESKTOP" -eq 1 ]; then
  echo "  Desktop entry   : $APPS_DIR/mity-urlcove.desktop"
fi
echo
echo "Run: mity-urlcove        (or choose \"Mity & Ram Urlcove Bot\" in your app menu)"
echo "Make sure $BIN_DIR is on your PATH if it is not already."
