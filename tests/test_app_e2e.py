"""End-to-end tests: the real app process (backend + worker) and the real UI."""

from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for p in (str(APP_ROOT), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from test_worker import FlowSite  # noqa: E402
from urlcove import desktop  # noqa: E402
from urlcove import worker as worker_mod  # noqa: E402


def _launch_ui_browser(p):
    """Prefer Playwright's bundled Chromium for the test harness.

    It is hermetic and avoids system Chrome update/singleton interference
    when the worker launches its own Chrome instance concurrently.  Fall
    back to the system Chrome channel only when no cached binary exists.
    """
    exe = worker_mod._find_playwright_browser(headless=True)
    if exe:
        try:
            return p.chromium.launch(executable_path=exe, headless=True)
        except Exception:
            pass
    return p.chromium.launch(channel="chrome", headless=True)

DOCS_DIR = APP_ROOT / "docs"
URL_RE = re.compile(r"^URL=(http://127\.0\.0\.1:\d+/)$")


def _api(port: int, method: str, path: str, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    payload = resp.read()
    status = resp.status
    conn.close()
    return status, payload


def _state(port: int) -> dict:
    status, payload = _api(port, "GET", "/api/state")
    assert status == 200
    return json.loads(payload)


def _wait_state(port: int, predicate, timeout: float = 120.0, what: str = ""):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = _state(port)
        if predicate(last):
            return last
        time.sleep(0.25)
    raise AssertionError(f"state condition not met ({what}) within {timeout}s; last={last!r}")


class AppProcess:
    def __init__(self, tmp_path: Path) -> None:
        self.data_dir = tmp_path / "appdata"
        env = os.environ.copy()
        env["MITY_URLCOVE_DATA_DIR"] = str(self.data_dir)
        env["PYTHONUNBUFFERED"] = "1"
        env.pop("MITY_WORKER_CMD", None)
        env.pop("MITY_CHROME_CHANNEL", None)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "urlcove", "--no-window", "--port", "0"],
            cwd=str(APP_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.url = ""
        self._lines: list[str] = []
        self._ready = threading.Event()
        self._stderr_lines: list[str] = []
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        threading.Thread(target=self._pump_stderr, daemon=True).start()
        if not self._ready.wait(timeout=15):
            self.stop()
            raise AssertionError(
                f"app did not report URL in time; stdout={self._lines!r} stderr={self._stderr_lines!r}"
            )
        self.port = int(re.search(r":(\d+)/$", self.url).group(1))

    def _pump_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            stripped = line.rstrip("\r\n")
            self._lines.append(stripped)
            m = URL_RE.match(stripped)
            if m:
                self.url = m.group(1)
                self._ready.set()

    def _pump_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr_lines.append(line.rstrip("\r\n"))

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


@pytest.fixture
def app_process(tmp_path):
    app = AppProcess(tmp_path)
    yield app
    app.stop()


@pytest.fixture
def flow_site():
    site = FlowSite()
    yield site
    site.close()


# ---------------------------------------------------------------------------


def test_app_process_real_worker_success(app_process, flow_site):
    port = app_process.port
    state = _state(port)
    assert state["running"] is False
    assert state["totalProcessed"] == 0
    assert app_process.url.startswith("http://127.0.0.1:")

    target = f"http://127.0.0.1:{flow_site.port}/start"
    status, payload = _api(
        port,
        "POST",
        "/api/start",
        {
            "urls": target,
            "workers": 1,
            "targetViews": 0,
            "retries": 0,
            "timeout": 60,
            "useProxy": False,
            "rotateBrowser": False,
        },
    )
    assert status == 200 and json.loads(payload) == {"ok": True}

    state = _wait_state(
        port,
        lambda s: not s["running"] and s["totalProcessed"] >= 1,
        timeout=110,
        what="real worker batch completion",
    )
    assert state["totalProcessed"] == 1
    assert state["totalSuccess"] == 1 and state["totalFailed"] == 0
    assert state["batchSuccess"] == 1
    assert state["inQueue"] == 0 and state["pct"] == 100
    rec = state["history"][0]
    assert rec["Status"] == "OK"
    assert rec["SourceUrl"] == target
    assert rec["Destination"] == f"http://127.0.0.1:{flow_site.port}/destination"
    assert rec["Title"] == "Final Page"
    assert rec["LatencyMs"] > 0

    messages = [entry.split("|", 2)[2] for entry in state["logs"]]
    assert any(m.startswith("Batch started: 1 URL(s)") for m in messages)
    assert any(
        "| Direct |" in m and m.startswith(f"[Worker 1] Opening {target} | FP#")
        for m in messages
    )
    assert any("Page 1/3: Waiting for timer / Verify button on 127.0.0.1..." in m for m in messages)
    assert any("Page 3/3: Clicking 'Get Final Link'" in m for m in messages)
    assert any(
        f"] DONE (" in m and f"{target} -> " in m and "/destination" in m for m in messages
    )
    assert "Batch finished." in messages
    assert not any(x[0] == "ERR" for x in (e.split("|", 2) for e in state["logs"]))

    # History was persisted to the app data directory.
    saved = json.loads((app_process.data_dir / "history.json").read_text(encoding="utf-8"))
    assert len(saved) == 1 and saved[0]["Destination"].endswith("/destination")

    status, csv_bytes = _api(port, "GET", "/api/export-csv")
    assert status == 200
    csv_text = csv_bytes.decode("utf-8")
    assert csv_text.startswith("Time,Status,LatencyMs,SourceUrl,Destination,Title\r\n")
    assert '"OK"' in csv_text and target in csv_text and "Final Page" in csv_text


def test_app_ui_headless_browser_flow(app_process, flow_site):
    sync_api = pytest.importorskip("playwright.sync_api")
    port = app_process.port

    with sync_api.sync_playwright() as p:
        browser = _launch_ui_browser(p)
        context = browser.new_context(viewport={"width": 1380, "height": 840})
        page = context.new_page()
        page_errors: list[str] = []
        dialogs: list[tuple[str, str]] = []
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))

        def _on_dialog(dialog):
            dialogs.append((dialog.type, dialog.message))
            dialog.accept()

        page.on("dialog", _on_dialog)
        page.goto(app_process.url, wait_until="load")

        # First-run onboarding overlay -> skip it.
        page.wait_for_selector("#onboarding-overlay:not(.hidden)")
        page.click("#btn-ob-skip")
        page.wait_for_selector("#onboarding-overlay.hidden", state="attached")

        # Hardware recommendation badge is populated from /api/state.
        page.wait_for_function(
            "() => /Auto \\d+W/.test(document.getElementById('pcBadge').textContent)"
        )
        state = _state(port)
        assert f"Auto {state['recommendedWorkers']}W" in page.inner_text("#pcBadge")

        # Proxy Pool editor saves through /api/proxies and returns to dashboard.
        page.click("#nav-proxy")
        page.wait_for_selector("#view-proxy.active")
        page.fill("#proxyText", "http://127.0.0.1:8888\nsocks5://127.0.0.1:1080")
        page.click("button:has-text('Save Proxies')")
        page.wait_for_selector("#view-dash.active")
        page.wait_for_function("() => document.getElementById('kProxies').textContent === '2'")
        assert _state(port)["proxyCount"] == 2
        assert _state(port)["socks5Count"] == 1
        assert _state(port)["httpCount"] == 1

        # Clear the pool via the API; the UI poll reflects it.
        _api(port, "POST", "/api/proxies", {"proxies": ""})
        page.wait_for_function("() => document.getElementById('kProxies').textContent === '0'")

        # Start a real browser-flow batch from the UI (Direct-mode confirm).
        target = f"http://127.0.0.1:{flow_site.port}/start"
        page.fill("#urlBox", target)
        assert page.inner_text("#urlCount") == "1 URLs"
        page.click("#startBtn")
        page.wait_for_function("() => /Stop Processing/.test(document.getElementById('startBtn').textContent)")

        assert any(
            kind == "confirm" and "Proxy Required!" in msg and "Direct mode" in msg
            for kind, msg in dialogs
        ), dialogs

        # Wait until the UI shows completion: button idle, success counter 1.
        page.wait_for_function(
            "() => /Start Processing/.test(document.getElementById('startBtn').textContent)"
            " && document.getElementById('kOk').textContent === '1'",
            timeout=150_000,
        )
        page.wait_for_function("() => document.getElementById('ringPct').textContent === '100%'")
        # #ringSub is an SVG <text> node, so read textContent instead of innerText.
        assert page.text_content("#ringSub") == "Idle"
        assert page.inner_text("#kErr") == "0"
        # #kQueue mirrors the URL textarea (countUrls); the live remaining count is #pRem.
        assert page.text_content("#pRem") == "0"
        assert page.text_content("#pDone") == "1"
        assert "links/min" in page.text_content("#pSpeed")

        page.click("#nav-logs")
        page.wait_for_selector("#view-logs.active")
        page.wait_for_function(
            "() => document.getElementById('fullLiveLogs').innerText.includes('Batch finished.')"
        )
        logs_text = page.inner_text("#fullLiveLogs")
        assert "DONE (" in logs_text
        assert "Page 1/3: Waiting for timer / Verify button" in logs_text
        assert "Worker 1" in logs_text
        history_text = page.inner_text("#fullHistory")
        assert "OK" in history_text
        assert target in history_text
        assert "/destination" in history_text

        state = _state(port)
        assert state["totalProcessed"] == 1 and state["totalSuccess"] == 1
        assert state["history"][0]["Status"] == "OK"

        # Back to dashboard and capture a documentation screenshot.
        page.click("#nav-dash")
        page.wait_for_selector("#view-dash.active")
        DOCS_DIR.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(DOCS_DIR / "screenshot-dashboard.png"))

        assert page_errors == []
        context.close()
        browser.close()


def test_launch_app_window_chrome_flags(monkeypatch, tmp_path):
    spawned: list[dict] = []

    class FakePopen:
        def __init__(self, args, **kwargs):
            spawned.append({"args": args, "kwargs": kwargs})

        def wait(self):
            return 0

    monkeypatch.setattr(desktop, "find_chrome_binary", lambda: "/bin/echo")
    monkeypatch.setattr(desktop.subprocess, "Popen", FakePopen)
    handle = desktop.launch_app_window(
        "http://127.0.0.1:5555/", tmp_path, mode="auto"
    )
    assert handle is not None and hasattr(handle, "wait")
    assert len(spawned) == 1
    args = spawned[0]["args"]
    assert args[0] == "/bin/echo"
    assert "--app=http://127.0.0.1:5555/" in args
    assert any(a.startswith("--user-data-dir=") and a.endswith("AppWindow") for a in args)
    assert "--window-size=1380,840" in args
    assert (tmp_path / "AppWindow").is_dir()


def test_launch_app_window_browser_fallback(monkeypatch, tmp_path):
    opened: list[str] = []
    monkeypatch.setattr(desktop, "find_chrome_binary", lambda: None)
    monkeypatch.setattr(desktop.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setitem(sys.modules, "webview", None)  # force ImportError
    handle = desktop.launch_app_window("http://127.0.0.1:5555/", tmp_path, mode="auto")
    assert handle is None
    assert opened == ["http://127.0.0.1:5555/"]


def test_find_chrome_binary_detects_installed_browser():
    exe = desktop.find_chrome_binary()
    if exe is None:
        pytest.skip("no Chrome/Chromium installed on this machine")
    assert os.path.isfile(exe) and os.access(exe, os.X_OK)
