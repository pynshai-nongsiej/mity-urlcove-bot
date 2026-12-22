#!/usr/bin/env bash
# Build dist/MityRamUrlcoveBot.app (macOS application bundle).
#
# The bundle embeds the Python sources and, when present, the project's .venv
# created by ./install.sh.  It expects the base Python interpreter referenced
# by that virtualenv (and Playwright's browser or Google Chrome/Chromium) to
# remain available on the machine.  If .venv is missing the launcher falls
# back to `python3` from PATH.
set -euo pipefail

APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="MityRamUrlcoveBot"
BUNDLE="$APP_ROOT/dist/$APP_NAME.app"
VERSION="5.0.0"
INCLUDE_VENV=1

usage() {
  cat <<'EOF'
Usage: packaging/build_macos_app.sh [--no-venv]

Builds dist/MityRamUrlcoveBot.app with:
  * app icon from assets/icon.icns (run packaging/make_icons.py to refresh)
  * embedded urlcove sources + run.sh
  * the project's .venv (unless --no-venv), so the bundle is self-contained
    on the current machine (base Python + Chrome/Chromium still required)

Run ./install.sh first so .venv exists and dependencies are installed.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --no-venv) INCLUDE_VENV=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option '$1'" >&2; exit 2 ;;
  esac
done

if [ "$(uname -s)" != "Darwin" ]; then
  echo "error: macOS .app bundles can only be built on macOS" >&2
  exit 1
fi

if [ ! -f "$APP_ROOT/assets/icon.icns" ]; then
  echo "==> assets/icon.icns missing; generating icons"
  python3 "$APP_ROOT/packaging/make_icons.py"
fi

rm -rf "$BUNDLE"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources/app"

echo "==> Copying application files"
cp -R "$APP_ROOT/urlcove" "$BUNDLE/Contents/Resources/app/urlcove"
find "$BUNDLE/Contents/Resources/app/urlcove" -name "__pycache__" -type d -prune -exec rm -rf {} +
cp "$APP_ROOT/run.sh" "$BUNDLE/Contents/Resources/app/run.sh"
cp "$APP_ROOT/requirements.txt" "$BUNDLE/Contents/Resources/app/requirements.txt"
cp "$APP_ROOT/README.md" "$BUNDLE/Contents/Resources/app/README.md" 2>/dev/null || true
chmod +x "$BUNDLE/Contents/Resources/app/run.sh"

if [ "$INCLUDE_VENV" -eq 1 ] && [ -x "$APP_ROOT/.venv/bin/python" ]; then
  echo "==> Embedding .venv"
  cp -R "$APP_ROOT/.venv" "$BUNDLE/Contents/Resources/app/.venv"
  # Drop caches that are not needed at runtime.
  find "$BUNDLE/Contents/Resources/app/.venv" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
else
  echo "==> No .venv embedded (launcher will use python3 from PATH)"
fi

cp "$APP_ROOT/assets/icon.icns" "$BUNDLE/Contents/Resources/icon.icns"

cat > "$BUNDLE/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleDisplayName</key>
    <string>Mity &amp; Ram Urlcove Bot</string>
    <key>CFBundleExecutable</key>
    <string>${APP_NAME}</string>
    <key>CFBundleIconFile</key>
    <string>icon.icns</string>
    <key>CFBundleIdentifier</key>
    <string>com.mitytech.urlcove</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>Mity &amp; Ram Urlcove Bot</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>${VERSION}</string>
    <key>CFBundleVersion</key>
    <string>${VERSION}</string>
    <key>LSApplicationCategoryType</key>
    <string>public.app-category.utilities</string>
    <key>LSMinimumSystemVersion</key>
    <string>11.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSPrincipalClass</key>
    <string>NSApplication</string>
</dict>
</plist>
PLIST

cat > "$BUNDLE/Contents/MacOS/$APP_NAME" <<'LAUNCHER'
#!/bin/bash
set -euo pipefail
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
APPDIR="$RES/app"
cd "$APPDIR"
if [ -x "$APPDIR/.venv/bin/python" ]; then
  PY="$APPDIR/.venv/bin/python"
elif [ -n "${PYTHON:-}" ]; then
  PY="$PYTHON"
else
  PY="python3"
fi
exec "$PY" -m urlcove "$@"
LAUNCHER
chmod +x "$BUNDLE/Contents/MacOS/$APP_NAME"

printf 'APPL????' > "$BUNDLE/Contents/PkgInfo"

if command -v codesign >/dev/null 2>&1; then
  echo "==> Ad-hoc signing"
  codesign --force --deep --sign - "$BUNDLE" >/dev/null 2>&1 || \
    echo "warning: ad-hoc codesign failed (bundle is still runnable locally)" >&2
fi

echo
echo "Built: $BUNDLE"
echo "Open with: open \"$BUNDLE\"    (or double-click in Finder)"
echo "CLI launch: \"$BUNDLE/Contents/MacOS/$APP_NAME\" --no-window --port 8765"
