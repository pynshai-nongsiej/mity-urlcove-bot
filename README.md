# Mity & Ram Urlcove Bot — cross-platform build (macOS / Linux)

A clean-room, cross-platform rebuild of the Windows app
`Mity & Ram Urlcove Bot (Standalone).exe` (originally an `UrlcoveCore.exe`
.NET 8 WinForms host that bundles a Python 3.15 Playwright worker).  This
version runs natively on **macOS (arm64 / x64)** and **Linux (x86_64 / arm64)**
using Python + Playwright, with the original UI, assets, API and worker
behaviour preserved.

> The original executable was dissected statically only (it was never run on
> this machine).  See [Dissection notes](#dissection-notes) below.

![Dashboard](docs/screenshot-dashboard.png)

## Features

* **Verbatim UI** — the original dark dashboard (`ui/index.html`, logo,
  favicon, robot artwork) served from a local HTTP server; chrome-free app
  window via Chrome/Chromium `--app=URL`.
* **Faithful backend** — port of the decompiled `AppServer` (ASP.NET Core)
  routes, state shape, settings/proxy persistence, hardware-based worker
  recommendation, batch scheduling, retry/rotation/target logic, live logs,
  history, CSV export and CSV log file format.
* **Faithful worker** — the 3-page mobile flow from the bundled Python 3.15
  Playwright worker: deterministic device/browser fingerprint generation,
  stealth init script, proxy parsing, "Verify / Continue to Article" clicks
  via injected JS, final link extraction, per-page waits and step logs.
* **Cross-platform data directory** — `MITY_URLCOVE_DATA_DIR` or the native
  per-user location (`~/Library/Application Support/MityRamShortnerAI` on
  macOS, `~/.local/share/MityRamShortnerAI` on Linux,
  `%LOCALAPPDATA%\MityRamShortnerAI` on Windows).
* **Browser fallback chain** — system Google Chrome (`channel="chrome"`) →
  Playwright's bundled Chromium → installed Playwright browser binary found
  in the cache (handles Playwright build-version drift, e.g. cached 1255 with
  driver expecting 1208).

## Requirements

* **macOS 11+** (arm64 or x64) or a modern **Linux** desktop (x86_64/arm64)
* **Python 3.9+** (tested with 3.13; the worker source also compiles under 3.9+)
* One of:
  * Google Chrome / Chromium installed on the system (recommended — default), or
  * Playwright's Chromium (`python -m playwright install chromium`), or
  * an already-downloaded Playwright browser in the Playwright cache.
* `tkinter`/`pywebview` are **not** required; the desktop window uses Chrome in
  app mode, falling back to `pywebview` if installed, then the system browser.

## Quick start

```bash
cd urlcove-app

# 1. Create .venv, install Playwright, download fallback Chromium
./install.sh

# 2. Launch the desktop app (Chrome app window)
./run.sh

# Or run headless/API-only on a fixed port
./run.sh --no-window --port 8765
```

Without the helper scripts:

```bash
python3 -m pip install -r requirements.txt
python3 -m urlcove            # desktop window
python3 -m urlcove --no-window --port 8765
```

`run.sh` uses `./.venv/bin/python` when present, otherwise `$PYTHON` or
`python3`.

Linux notes:

* Debian/Ubuntu may need `sudo apt install python3-venv python3-pip` before
  `./install.sh`.
* If you rely on Playwright's Chromium (no system Chrome), install its
  shared-library dependencies once with
  `./.venv/bin/python -m playwright install-deps chromium` (needs sudo), or
  simply install Google Chrome / Chromium from your distribution instead.
* Wayland/X11 both work with Chrome/Chromium `--app` windows.

### Install options

```text
./install.sh [--python PATH] [--no-browser] [--no-pip]
```

* `--python PATH` — interpreter used to create `.venv` (default `python3`).
* `--no-browser` — skip `python -m playwright install chromium` (use the
  system Chrome/Chromium or an existing Playwright cache).
* `--no-pip` — reuse existing site-packages (skip `pip install`).

## Packaging / installing as an app

### macOS `.app` bundle

```bash
./install.sh
./packaging/build_macos_app.sh
open dist/MityRamUrlcoveBot.app
```

Builds `dist/MityRamUrlcoveBot.app` with the generated icon
(`assets/icon.icns`, from `urlcove/ui/logo.png`), embedded sources and, when
present, the project `.venv`.  The bundle is ad-hoc signed so it launches
locally without Gatekeeper prompts for downloaded files.  It still requires
the base Python interpreter referenced by `.venv` and Chrome/Chromium on the
machine (or run `./install.sh` inside the bundle's Resources dir if you copy
it elsewhere).

CLI launch without a window:

```bash
"dist/MityRamUrlcoveBot.app/Contents/MacOS/MityRamUrlcoveBot" --no-window --port 8765
```

### Linux desktop install (XDG)

```bash
./install.sh
./packaging/build_linux_desktop.sh
```

Installs to `~/.local/share/mity-urlcove`, a `mity-urlcove` launcher in
`~/.local/bin`, and `~/.local/share/applications/mity-urlcove.desktop`
(menu entry **Mity & Ram Urlcove Bot** with icon `assets/icon.png`).

Flags: `--dest DIR`, `--bin-dir DIR`, `--apps-dir DIR`, `--no-venv`,
`--no-desktop`.  On Linux, the desktop window opens with Google Chrome/
Chromium (or Chromium from the Playwright cache); with no browser available
it falls back to `webbrowser.open`.

### Regenerating icons

`assets/icon.png` (1024²) and `assets/icon.icns` are generated from
`urlcove/ui/logo.png` (padded to a square on the app's dark background):

```bash
python3 -m pip install pillow
python3 packaging/make_icons.py
```

## Command-line reference

```text
python -m urlcove [--host HOST] [--port PORT] [--no-window]
                  [--window {auto,chrome,webview,browser,none}]
                  [--width WIDTH] [--height HEIGHT]
```

* `--no-window` — run only the local backend and print
  `Mity & Ram Urlcove Bot — http://127.0.0.1:PORT/` plus `URL=http://...`.
  Useful for scripting, tests and remote/headless use.
* `--port PORT` — fixed port (default `0` = ephemeral).
* `--host HOST` — bind address (default `127.0.0.1`; keep the default for
  local use only).
* `--window MODE` — how to present the UI: `auto` (Chrome app window →
  pywebview → system browser), `chrome` (force app window), `webview`
  (pywebview), `browser` (system default browser) or `none` (same as
  `--no-window`).
* `--width` / `--height` — app window size in pixels (default `1380x840`).
* The desktop launch prints the URL and opens an app window; closing the
  window (stopping the Chrome process) shuts the backend down.

### Environment variables

| Variable | Purpose |
| --- | --- |
| `MITY_URLCOVE_DATA_DIR` | Override the data directory (`config.json`, `proxies.txt`, `history.json`). |
| `MITY_CHROME_CHANNEL` | Chrome channel for the worker browser (default `chrome`). Set empty (`""`) to force Playwright's bundled Chromium first. |
| `MITY_APP_CHROME` | Explicit browser binary for the app window (Chrome/Chromium/Edge/Brave). |
| `MITY_WORKER_CMD` | Override the worker command (shell-style string; used by tests / custom workers). |
| `MITY_WORKER_CLEANUP_TIMEOUT` | Seconds after result emission before the worker watchdog force-exits (default `10`; `0` disables). |
| `MITY_WORKER_DEBUG_LOG` | Path to a file for optional worker lifecycle tracing. |

## How it works

```text
┌──────────────────────────────┐        ┌──────────────────────────────┐
│  ui/index.html (verbatim)    │  HTTP  │  server.py (AppServer port)  │
│  dashboard, proxies, logs,   │◀──────▶│  /api/state /api/start ...   │
│  history, CSV export         │        │  batch scheduler + log/hist  │
└──────────────┬───────────────┘        └──────────────┬───────────────┘
               │ Chrome --app=URL                      │ subprocess per job
               ▼                                       ▼
      Desktop app window                       worker.py (Playwright)
                                               Chrome headless + stealth
                                               fingerprint + 3-page flow
```

* **Backend** (`urlcove/server.py`): `ThreadingHTTPServer` bound to
  `127.0.0.1`.  Implements every route used by the UI, including
  method-agnostic `/api/state`, state defaults, JSON persistence, CSV
  export (`mitytech-resolved-links.csv`, CRLF), retry/backoff, proxy
  rotation weights, target views, parallel workers and graceful stop.
  Worker stdout JSON events (`step`, `result`) become the live log lines
  shown in the UI (`STEP|HH:MM:SS|[Worker N] ...`) and history records.
* **Worker** (`urlcove/worker.py`): a sync Playwright port of the original
  Python worker.  For each URL it generates a deterministic mobile Chrome
  fingerprint from a seed (`--browser` chooses Chrome/Firefox/Opera/Edge/
  Brave/Opera GX/Vivaldi label families), applies the stealth init script
  (`urlcove/js/stealth_tail.js`), optionally uses a proxy, sets the
  referer-derived header, navigates with retries, then up to three times
  injects `urlcove/js/find_and_click.js` to find and click
  "Verify / Continue to Article / Get Final Link" buttons.  Emits JSON
  `step` lines and a final `result` line with destination, title, device,
  browser, referer, latency and fingerprint id.
* **Desktop** (`urlcove/desktop.py`): finds a Chromium-family browser and
  launches `--app=http://127.0.0.1:PORT --user-data-dir=<data>/AppWindow
  --window-size=1380,840 --no-first-run --no-default-browser-check`.
  Falls back to `pywebview` then `webbrowser.open`.
* **Paths** (`urlcove/paths.py`): package/data dirs, hardware detection
  (macOS `sysctl`/`vm_stat`, Linux `/proc/meminfo`, Windows
  `GlobalMemoryStatusEx`), worker recommendation
  `min(floor(availGB*1024/450), floor(cores*0.75))` clamped to 1..24.

## Platform notes / known deviations from the Windows original

1. **No Windows-only components.**  The original `.NET 8` WinForms host
   (`UrlcoveCore.exe`, WebView2) is replaced by the Python local server +
   Chrome app-mode window.  The `.NET` backend logic was ported 1:1; UI
   resources are byte-for-byte the extracted originals except for item 2.
2. **No-proxy start flow.**  The original UI refuses to start without saved
   proxies ("Proxy Required!").  For this cross-platform build, when no
   proxies are saved the UI still shows the same warning, then asks:
   *"Cross-platform build: run in Direct mode (no proxy) now?"* — Cancel
   returns to Proxy Manager, OK starts the batch with `useProxy:false`
   (worker runs directly, logs `Direct` in `ip_tag`).  With at least one
   saved proxy, behaviour is identical to the original.
3. **Browser selection.**  The original expects bundled Playwright Chromium
   matching its driver version.  Here the worker tries system Chrome
   (`channel="chrome"`), then bundled Chromium, then any installed
   Playwright Chromium binary from the cache.  The UI's browser names are
   fingerprint labels; at the engine level Playwright's Chromium is always
   used (as in the original).
4. **Data directory.**  Windows used `%LOCALAPPDATA%\MityRamShortnerAI`;
   macOS/Linux use the native paths described above.
5. **Worker shutdown watchdog.**  The worker emits its result line before
   closing Playwright.  If Chrome/Playwright shutdown stalls (observed
   intermittently with system Chrome), a watchdog force-exits after
   `MITY_WORKER_CLEANUP_TIMEOUT` seconds (default 10) and the backend reaps
   the worker's process group.  Result data and logs are unaffected.
6. **Port.**  Always bound to `127.0.0.1` (loopback only), matching the
   original `AppServer` binding.

## Testing

```bash
python3 -m pip install pytest playwright   # dev dependencies
python3 -m pytest tests -q
```

Test suites:

* `tests/test_server.py` — 14 backend tests using a deterministic fake worker
  (`tests/fake_worker.py`): routes, persistence, CSV, retries, rotations,
  stop/cancel, open-url allowlist, state caps.
* `tests/test_worker.py` — parity tests against the original Python 3.15
  bytecode (fingerprints, stealth init script, proxy parsing), `_find_playwright_browser`
  fallback, error formatting, plus real Playwright end-to-end 3-page flows
  (headless, local fixture site) and proxy failure handling.
* `tests/test_app_e2e.py` — full app process tests: real worker batch via the
  API, real UI driven in a headless browser (onboarding skip, proxy editor,
  Direct-mode confirm, live logs, history, screenshot
  `docs/screenshot-dashboard.png`), window launcher flags, Chrome detection.

Tests use only local loopback servers and a local fixture flow site; no
external network traffic is generated (except Chrome's own startup requests
when launching a real browser).  Tests can take a few minutes because each
real worker flow intentionally follows the original per-page waits.

## Dissection notes

Static analysis artifacts live in `../dissect/`:

* `core_decomp/` — ILSpy decompilation of `UrlcoveCore.exe` (`.NET 8`
  single-file self-extract or apphost).  `AppServer.cs` implements the HTTP
  server, state model, batch engine and worker invocation; `Program.cs`
  starts it and opens a WebView2 window.
* `core_resources/` — embedded `ui.html`, `logo.png`, `app.ico`.
* `extracted/` — extracted bundle payload; payload assets include
  `robot.png` and the embedded Python 3.15 bytecode worker
  (`mity_flow_worker.pyc`/marshal payload).  The worker was unmarshalled with
  Python 3.15 and reconstructed (`../dissect/worker/mity_flow_worker`);
  embedded JS constants (`stealth_tail.js`, `find_and_click.js`) were
  recovered verbatim.
* Parity checks in `tests/test_worker.py` compare this rebuild's outputs
  against the original Python 3.15 code objects (0 mismatches across 105
  fingerprint cases and proxy/stealth parsers).

No code from the original executable is executed on the host; the rebuilt
app calls only the locally installed Python/Playwright and Chrome/Chromium.

## Project layout

```text
urlcove-app/
├── install.sh / run.sh
├── pyproject.toml / requirements.txt
├── assets/icon.png, icon.icns
├── docs/screenshot-dashboard.png
├── packaging/
│   ├── make_icons.py
│   ├── build_macos_app.sh
│   └── build_linux_desktop.sh
├── urlcove/
│   ├── __main__.py      CLI + desktop launch
│   ├── paths.py         data dirs, hardware detection, worker command
│   ├── server.py        AppServer port + HTTP routes + batch engine
│   ├── worker.py        Playwright flow worker
│   ├── desktop.py       Chrome app-window launcher
│   ├── ui/              index.html, logo.png, robot.png, app.ico
│   └── js/              stealth_tail.js, find_and_click.js
└── tests/
    ├── test_server.py, test_worker.py, test_app_e2e.py
    └── fake_worker.py
```
