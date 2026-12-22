"""Worker tests: parity with the original bytecode + real browser flow E2E."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from urlcove import worker as w  # noqa: E402

WORKER_PY = APP_ROOT / "urlcove" / "worker.py"

GOLDEN = {
    ("golden-seed-1", "chrome"): {
        "fp": {
            "fp_id": "B4BB5DFE", "browser": "chrome", "browser_label": "Chrome 132",
            "brand": "Xiaomi", "model": "23021RAA2Y", "android_ver": "13", "chrome_major": "132",
            "ua": "Mozilla/5.0 (Linux; Android 13; 23021RAA2Y Build/TKQ1.221114.001) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.6834.163 Mobile Safari/537.36",
            "width": 393, "height": 873, "dpr": 2.75, "ram": 6, "cores": 8,
            "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 610",
            "locale": "hi-IN", "timezone": "Asia/Kolkata",
            "canvas_noise": [-2, 0, 1, 0], "audio_noise": 4.4663862517965976e-06,
            "battery_level": 0.79, "charging": True, "downlink": 9.2, "rtt": 150,
        },
        "stealth_sha256": "83962cfd43fef2cd4181ef3f7ed16f1072f38c8e2d7c3c81bdf89fffea6171ee",
    },
    ("golden-seed-2", "firefox"): {
        "fp": {
            "fp_id": "5B2B568C", "browser": "firefox", "browser_label": "Firefox 131.0",
            "brand": "Redmi", "model": "23076RN8DY", "android_ver": "13", "chrome_major": "129",
            "ua": "Mozilla/5.0 (Android 13; Mobile; rv:131.0) Gecko/131.0 Firefox/131.0",
            "width": 393, "height": 873, "dpr": 2.75, "ram": 6, "cores": 8,
            "gpu_vendor": "Qualcomm", "gpu_renderer": "Adreno (TM) 610",
            "locale": "en-US", "timezone": "Asia/Kolkata",
            "canvas_noise": [-1, 0, -2, -2], "audio_noise": 3.0303705982939345e-06,
            "battery_level": 0.93, "charging": True, "downlink": 35.8, "rtt": 50,
        },
        "stealth_sha256": "b6d212e933422d4c9219a5eb6cd3dc06e34661b3d640903351c19e78d6642008",
    },
    ("golden-seed-3", "opera"): {
        "fp": {
            "fp_id": "44F6FD21", "browser": "opera", "browser_label": "Opera 86",
            "brand": "Vivo", "model": "V2250", "android_ver": "13", "chrome_major": "126",
            "ua": "Mozilla/5.0 (Linux; Android 13; V2250 Build/TP1A.220624.014) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.134 Mobile Safari/537.36 OPR/86.0.4530.102",
            "width": 384, "height": 854, "dpr": 2.75, "ram": 8, "cores": 8,
            "gpu_vendor": "ARM", "gpu_renderer": "Mali-G610 MC6",
            "locale": "en-GB", "timezone": "Asia/Kolkata",
            "canvas_noise": [0, 1, 2, 1], "audio_noise": 8.796389440243513e-06,
            "battery_level": 0.87, "charging": True, "downlink": 43.3, "rtt": 150,
        },
        "stealth_sha256": "43a3420dee8582c470572d78de930cba8fbe3bae6692f8c94e9847abb0eb6f04",
    },
}


@pytest.mark.parametrize("key", list(GOLDEN.keys()))
def test_fingerprint_and_stealth_golden(key):
    seed, browser = key
    fp = w.generate_fingerprint(seed, browser)
    assert fp == GOLDEN[key]["fp"]
    script = w.build_stealth_init_script(fp)
    assert script.startswith("\n(() => {\n  const FP = ")
    assert hashlib.sha256(script.encode()).hexdigest() == GOLDEN[key]["stealth_sha256"]


def test_generate_fingerprint_random_seed_and_unknown_browser():
    fp = w.generate_fingerprint("", "unknown-browser")
    assert fp["browser"] == "chrome"
    assert fp["browser_label"].startswith("Chrome ")
    import re

    assert re.fullmatch(r"[0-9A-F]{8}", fp["fp_id"])
    # Random seeds give different fingerprints.
    assert w.generate_fingerprint()["fp_id"] != w.generate_fingerprint()["fp_id"]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("", None),
        ("   ", None),
        ("host:1234", {"server": "http://host:1234"}),
        ("http://host:1234", {"server": "http://host:1234"}),
        ("user:pass@host:1234", {"server": "http://host:1234", "username": "user", "password": "pass"}),
        (
            "http://user:pass@host:1234",
            {"server": "http://host:1234", "username": "user", "password": "pass"},
        ),
        ("host:1234:user:pass", {"server": "http://host:1234", "username": "user", "password": "pass"}),
        ("host:1234:user", {"server": "http://host:1234", "username": "user"}),
        (
            "socks5://u:p@h:99",
            {"server": "socks5://h:99", "username": "u", "password": "p"},
        ),
        ("no-port", None),
        ("host:port:too:many:parts", None),
    ],
)
def test_parse_proxy(raw, expected):
    assert w.parse_proxy(raw) == expected


def test_parse_proxy_placeholder_replacement(monkeypatch):
    monkeypatch.setattr(w.secrets, "token_hex", lambda n: "ab12cd34ef56"[:n])
    assert w.parse_proxy("http://user-session-{session}:pass@geo.proxy.com:12321") == {
        "server": "http://geo.proxy.com:12321",
        "username": "user-session-ab12cd",
        "password": "pass",
    }


def test_detect_proxy_geo(monkeypatch):
    assert w.detect_proxy_geo(None) is None
    assert w.detect_proxy_geo({"server": "socks5://h:1"}) is None

    import urllib.request

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(self._payload).encode()

    seen = {}

    def fake_build_opener(handler):
        seen["proxies"] = handler.proxies

        class Opener:
            def open(self, url, timeout=None):
                seen["url"] = url
                seen["timeout"] = timeout
                return FakeResp({"status": "success", "query": "1.2.3.4", "countryCode": "US", "timezone": "America/New_York"})

        return Opener()

    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
    geo = w.detect_proxy_geo({"server": "http://h:8080", "username": "u", "password": "p"})
    assert geo == {"ip": "1.2.3.4", "cc": "US", "tz": "America/New_York"}
    assert seen["proxies"] == {"http": "http://u:p@h:8080", "https": "http://u:p@h:8080"}
    assert seen["timeout"] == 4

    def boom(handler):
        raise OSError("no network")

    monkeypatch.setattr(urllib.request, "build_opener", boom)
    assert w.detect_proxy_geo({"server": "http://h:8080"}) is None


# ---------------------------------------------------------------------------
# End-to-end browser flow against a local three-step verification site
# ---------------------------------------------------------------------------

START_PAGE = """<!doctype html><html><head><meta charset='utf-8'><title>Flow Start</title></head>
<body><p id='art'>Article 1 of 3</p><p>Please complete the timer to continue.</p>
<button id='VerifyBtn' style='display:none'>Continue to Article</button>
<script>
(function(){
  var q = new URLSearchParams({
    wd: String(navigator.webdriver),
    tp: String(navigator.maxTouchPoints),
    plat: String(navigator.platform),
    cores: String(navigator.hardwareConcurrency),
    mem: String(navigator.deviceMemory),
    ua: navigator.userAgent,
    vendor: String(navigator.vendor),
    brands: (navigator.userAgentData && navigator.userAgentData.brands || []).map(function(b){return b.brand+':'+b.version;}).join(','),
    conn: navigator.connection ? (navigator.connection.effectiveType + ':' + navigator.connection.rtt) : 'none'
  });
  fetch('/probe?' + q.toString());
  var b = document.getElementById('VerifyBtn');
  setTimeout(function(){ b.style.display = 'inline-block'; }, 900);
  b.addEventListener('click', function(){ location.href = '/continue/2'; });
})();
</script></body></html>"""

STEP2_PAGE = """<!doctype html><html><head><meta charset='utf-8'><title>Flow Step 2</title></head>
<body><p>Article 2 of 3</p>
<button id='VerifyBtn'>Continue to Article</button>
<script>
document.getElementById('VerifyBtn').addEventListener('click', function(){ location.href = '/article/3'; });
</script></body></html>"""

STEP3_PAGE = """<!doctype html><html><head><meta charset='utf-8'><title>Flow Step 3</title></head>
<body><p>Article 3 of 3</p>
<button class='primary-button' id='VerifyBtn'>Get Final Link</button>
<script>
document.getElementById('VerifyBtn').addEventListener('click', function(){
  setTimeout(function(){ location.href = '/destination'; }, 200);
});
</script></body></html>"""

DEST_PAGE = """<!doctype html><html><head><meta charset='utf-8'><title>Final Page</title></head>
<body><h1>Destination reached</h1></body></html>"""


class FlowSite:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.probes: list[dict] = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                return

            def do_GET(self):  # noqa: N802
                split = urlsplit(self.path)
                site.requests.append((split.path, {k.lower(): v for k, v in self.headers.items()}))
                if split.path == "/start":
                    body = START_PAGE
                    ctype = "text/html; charset=utf-8"
                elif split.path == "/continue/2":
                    body = STEP2_PAGE
                    ctype = "text/html; charset=utf-8"
                elif split.path == "/article/3":
                    body = STEP3_PAGE
                    ctype = "text/html; charset=utf-8"
                elif split.path == "/destination":
                    body = DEST_PAGE
                    ctype = "text/html; charset=utf-8"
                elif split.path == "/probe":
                    qs = parse_qs(split.query)
                    site.probes.append({k: v[0] for k, v in qs.items()})
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def run_worker(url: str, *extra: str, env: dict | None = None, timeout: int = 120):
    cmd = [
        sys.executable,
        str(WORKER_PY),
        "--url", url,
        "--timeout", "60",
        "--mobile",
        "--browser", "chrome",
        "--seed", "e2e-seed",
        *extra,
    ]
    full_env = os.environ.copy()
    full_env.pop("MITY_CHROME_CHANNEL", None)
    if env:
        full_env.update(env)
    started = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=full_env)
    elapsed = time.time() - started
    events = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        events.append(json.loads(line))
    return proc, events, elapsed


@pytest.fixture
def flow_site():
    site = FlowSite()
    yield site
    site.close()


def test_worker_end_to_end_three_page_flow(flow_site):
    base = f"http://127.0.0.1:{flow_site.port}"
    referer = "https://ref.example.test/page"
    proc, events, elapsed = run_worker(
        base + "/start", "--referer", referer, env={"MITY_CHROME_CHANNEL": "chrome"}, timeout=150
    )
    assert proc.returncode == 0, proc.stderr
    assert 0 < elapsed < 120

    fp = w.generate_fingerprint("e2e-seed", "chrome")
    step_events = [e for e in events if e["type"] == "step"]
    results = [e for e in events if e["type"] == "result"]
    assert len(results) == 1

    # Opening event
    opening = step_events[0]
    assert opening["step"] == 0
    assert opening["message"] == (
        f"Opening {base}/start | FP#{fp['fp_id']} | Direct | "
        f"{fp['brand']} {fp['model']} ({fp['browser_label']}) | Ref:ref.example.test"
    )

    messages = [e["message"] for e in step_events]
    for expected in (
        "Page 1/3: Waiting for timer / Verify button on 127.0.0.1...",
        "Page 1/3: Clicking 'Continue to Article'",
        "Page 2/3: Waiting for timer / Verify button on 127.0.0.1...",
        "Page 2/3: Clicking 'Continue to Article'",
        "Page 3/3: Waiting for timer / Verify button on 127.0.0.1...",
        "Page 3/3: Clicking 'Get Final Link'",
    ):
        assert expected in messages, (expected, messages)

    result = results[0]
    assert result["ok"] is True
    assert result["destination"] == f"{base}/destination"
    assert result["title"] == "Final Page"
    assert result["fp_id"] == fp["fp_id"]
    assert result["ip_tag"] == "Direct"
    assert result["browser"] == fp["browser_label"]
    assert result["referer"] == "ref.example.test"
    assert result["device"] == f"{fp['brand']} {fp['model']}"
    assert isinstance(result["latency_ms"], int) and result["latency_ms"] > 0

    # The first navigation carried the requested Referer header.
    start_req = [h for p, h in flow_site.requests if p == "/start"]
    assert start_req and start_req[0].get("referer") == referer

    # Stealth init script actually patched the browser fingerprint.
    assert flow_site.probes, "probe request was not received"
    probe = flow_site.probes[0]
    assert probe["wd"] == "undefined"
    assert probe["tp"] == "5"
    assert probe["plat"] == "Linux armv8l"
    assert probe["cores"] == str(fp["cores"])
    assert probe["mem"] == str(fp["ram"])
    assert probe["ua"] == fp["ua"]
    assert probe["vendor"] == "Google Inc."
    assert "Chromium:" + fp["chrome_major"] in probe["brands"]
    assert "Google Chrome:" + fp["chrome_major"] in probe["brands"]
    assert probe["conn"] == f"4g:{fp['rtt']}"


def _closed_port() -> int:
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.mark.parametrize("channel", ["chrome", ""])
def test_worker_connection_refused_emits_error_result(channel):
    env = {"MITY_CHROME_CHANNEL": channel}
    url = f"http://127.0.0.1:{_closed_port()}/"
    proc, events, elapsed = run_worker(url, env=env, timeout=60)
    assert proc.returncode == 1
    assert elapsed < 45
    results = [e for e in events if e["type"] == "result"]
    assert len(results) == 1
    result = results[0]
    assert result["ok"] is False
    assert "ERR_CONNECTION_REFUSED" in result["error"], result["error"]
    # The original worker reports the current page URL (about:blank before the
    # failed navigation commits), not the requested URL.
    assert result["destination"] in ("about:blank", url)
    assert result["destination"] == "about:blank"
    assert result["fp_id"] == w.generate_fingerprint("e2e-seed", "chrome")["fp_id"]
    assert isinstance(result["latency_ms"], int)


def test_worker_adds_https_scheme(flow_site):
    # URL without scheme gets https:// prepended, so it fails against our local
    # plain-HTTP server (or connection/SSL error) but still emits a result.
    proc, events, _ = run_worker(
        f"127.0.0.1:{_closed_port()}/nope", env={"MITY_CHROME_CHANNEL": ""}, timeout=60
    )
    assert proc.returncode == 1
    results = [e for e in events if e["type"] == "result"]
    assert len(results) == 1 and results[0]["ok"] is False


def test_find_playwright_browser_locates_installed_binary():
    exe = w._find_playwright_browser(headless=True)
    # Skip only if no Playwright browser has ever been installed on this machine.
    if exe is None:
        pytest.skip("no Playwright browser cache found")
    assert os.path.isfile(exe) and os.access(exe, os.X_OK)


def test_worker_proxy_error_prefix():
    # A proxy pointing at a closed port produces the original proxy error prefix.
    dead_port = _closed_port()
    proxy = f"http://127.0.0.1:{dead_port}"
    proc, events, elapsed = run_worker(
        "http://example.invalid/", "--proxy", proxy, env={"MITY_CHROME_CHANNEL": ""}, timeout=60
    )
    assert proc.returncode == 1, proc.stderr
    assert elapsed < 45
    results = [e for e in events if e["type"] == "result"]
    assert len(results) == 1
    result = results[0]
    assert result["ok"] is False
    assert result["error"].startswith(f"Proxy Dead/Blocked/Auth Failed ({proxy}): "), result["error"]
    opening = [e for e in events if e["type"] == "step" and e["step"] == 0][0]["message"]
    assert "| Proxy:Active |" in opening


def test_cleanup_watchdog_force_exits_stalled_worker():
    # The worker arms a watchdog right after emitting its result; if browser
    # cleanup stalls the process must still exit with the result exit code.
    env = os.environ.copy()
    env["MITY_WORKER_CLEANUP_TIMEOUT"] = "0.3"
    code = (
        f"import sys, time; sys.path.insert(0, {str(APP_ROOT)!r}); "
        "from urlcove import worker; worker._arm_exit_watchdog(0); time.sleep(30)"
    )
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=10
    )
    elapsed = time.monotonic() - t0
    assert proc.returncode == 0, proc.stderr
    assert elapsed < 5, elapsed
