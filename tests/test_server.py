"""Backend integration tests against a deterministic fake worker."""

from __future__ import annotations

import http.client
import json
import re
import shlex
import sys
import threading
import time
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from urlcove import server as server_mod  # noqa: E402
from urlcove.server import AppServer, make_server  # noqa: E402

FAKE_WORKER = Path(__file__).resolve().parent / "fake_worker.py"
TIME_RE = re.compile(r"^\d{2}:\d{2}:\d{2}$")


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def request(self, method: str, path: str, body=None, raw_body: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = {}
        data = None
        if raw_body is not None:
            data = raw_body
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
        status = resp.status
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return status, resp_headers, payload

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, body=None):
        return self.request("POST", path, body=body if body is not None else {})

    def json(self, method: str, path: str, body=None):
        status, headers, payload = self.request(method, path, body)
        return status, headers, json.loads(payload.decode("utf-8"))


def wait_for(predicate, timeout: float = 15.0, interval: float = 0.05):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"condition not met within {timeout}s (last={last!r})")


@pytest.fixture
def factory(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    log_path = tmp_path / "worker_log.jsonl"
    state_dir = tmp_path / "state"
    monkeypatch.setenv("MITY_URLCOVE_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "MITY_WORKER_CMD", f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE_WORKER))}"
    )
    monkeypatch.setenv("FAKE_WORKER_LOG", str(log_path))
    monkeypatch.setenv("FAKE_STATE_DIR", str(state_dir))
    monkeypatch.delenv("FAKE_OUTCOMES", raising=False)
    monkeypatch.delenv("FAKE_SLEEP_MS", raising=False)

    servers: list[tuple[AppServer, object]] = []

    def make(outcomes: dict | None = None, sleep_ms: int = 0):
        if outcomes is not None:
            monkeypatch.setenv("FAKE_OUTCOMES", json.dumps(outcomes))
        else:
            monkeypatch.delenv("FAKE_OUTCOMES", raising=False)
        monkeypatch.setenv("FAKE_SLEEP_MS", str(sleep_ms))
        app = AppServer()
        srv = make_server(app, "127.0.0.1", 0)
        thread = threading.Thread(
            target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        servers.append((app, srv))
        client = Client(srv.server_address[1])
        return app, client, data_dir, log_path

    yield make

    for app, srv in servers:
        app.cancel_current_batch()
        srv.shutdown()
        srv.server_close()


def read_worker_log(log_path: Path) -> list[dict]:
    if not log_path.exists():
        return []
    return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]


def wait_idle(client: Client, timeout: float = 15.0) -> dict:
    def _done():
        _, _, state = client.json("GET", "/api/state")
        return state if not state["running"] else None

    return wait_for(_done, timeout=timeout)


# ---------------------------------------------------------------------------


def test_state_defaults_and_assets(factory):
    app, client, _data_dir, _log = factory()
    status, headers, payload = client.get("/api/state")
    assert status == 200
    assert headers["content-type"].startswith("application/json")
    state = json.loads(payload)
    assert state["running"] is False
    assert state["totalProcessed"] == state["totalSuccess"] == state["totalFailed"] == 0
    assert state["inQueue"] == 0 and state["pct"] == 0
    assert state["speed"] == "0 links/min"
    assert state["hasKey"] is False
    assert state["proxyCount"] == 0
    assert state["perfSeries"] == [0] * 12
    assert state["logs"] == [] and state["history"] == []
    assert state["cpuCores"] >= 1 and state["ramGb"] >= 1 and state["availRamGb"] >= 1
    assert 1 <= state["recommendedWorkers"] <= 24

    status, headers, html = client.get("/")
    assert status == 200
    text = html.decode("utf-8")
    assert "Mity &amp; Ram" in text
    assert "{{LOGO_URI}}" not in text and "{{ROBOT_URI}}" not in text
    assert "data:image/png;base64," in text
    assert "fetch('/api/state')" in text

    status, _, html2 = client.get("/index.html")
    assert status == 200 and html2 == html

    status, headers, ico = client.get("/favicon.ico")
    assert status == 200 and headers["content-type"] == "image/x-icon"
    assert ico.startswith(b"\x00\x00\x01\x00")

    status, _, payload = client.get("/does-not-exist")
    assert status == 404
    # /api/state is method-agnostic in the original server.
    status, _, payload = client.post("/api/state", {})
    assert status == 200 and json.loads(payload)["running"] is False
    # POST-only endpoints reject GET with 404.
    status, _, _ = client.get("/api/start")
    assert status == 404


def test_settings_persistence(factory):
    app, client, data_dir, _log = factory()
    status, _, resp = client.json("POST", "/api/settings", {"adminKey": "  my-key-123  "})
    assert status == 200 and resp == {"ok": True}
    state = client.json("GET", "/api/state")[2]
    assert state["hasKey"] is True
    assert state["logs"][0].split("|")[0] == "OK"
    assert state["logs"][0].endswith("|ADMIN_RESOLVER_KEY saved to local vault")
    assert json.loads((data_dir / "config.json").read_text(encoding="utf-8")) == {
        "adminKey": "my-key-123"
    }

    # A fresh server instance (e.g. app restart) loads the saved key.
    app2, client2, _, _ = factory()
    assert app2._admin_key == "my-key-123"
    assert client2.json("GET", "/api/state")[2]["hasKey"] is True

    # Clearing the key persists too.
    status, _, resp = client2.json("POST", "/api/settings", {"adminKey": ""})
    assert resp == {"ok": True}
    assert client2.json("GET", "/api/state")[2]["hasKey"] is False


def test_proxies_and_counts(factory):
    app, client, data_dir, _log = factory()
    raw = "\n".join(
        [
            "http://user:pass@host:1111",
            "host2:2222",
            "https://secure:abc@host3:3333",
            "socks4://host4:4444",
            "socks5://user:pw@host5:5555",
            "",
            "   ",
        ]
    )
    status, _, resp = client.json("POST", "/api/proxies", {"proxies": raw})
    assert status == 200 and resp == {"ok": True, "count": 5}

    state = client.json("GET", "/api/state")[2]
    assert state["proxyCount"] == 5
    assert state["httpCount"] == 2
    assert state["httpsCount"] == 1
    assert state["socks4Count"] == 1
    assert state["socks5Count"] == 1
    assert state["logs"][0].endswith("|Loaded 5 proxies into pool")

    saved = (data_dir / "proxies.txt").read_text(encoding="utf-8").splitlines()
    assert saved == [
        "http://user:pass@host:1111",
        "host2:2222",
        "https://secure:abc@host3:3333",
        "socks4://host4:4444",
        "socks5://user:pw@host5:5555",
    ]

    app2, client2, _, _ = factory()
    assert client2.json("GET", "/api/state")[2]["proxyCount"] == 5

    # Replace with an empty pool.
    status, _, resp = client2.json("POST", "/api/proxies", {"proxies": ""})
    assert resp == {"ok": True, "count": 0}
    assert client2.json("GET", "/api/state")[2]["proxyCount"] == 0


def test_start_validation_and_bad_json(factory):
    app, client, _data_dir, log_path = factory()
    status, _, resp = client.json("POST", "/api/start", {"urls": "  \nftp://x\nnot-a-url\n"})
    assert status == 200 and resp == {"error": "No valid URLs provided."}
    assert read_worker_log(log_path) == []

    status, _, resp = client.json(
        "POST", "/api/start", {"urls": "https://ok.test/a", "workers": "abc"}
    )
    assert "error" in resp
    assert client.json("GET", "/api/state")[2]["running"] is False

    status, _, payload = client.request("POST", "/api/start", raw_body=b"{not json")
    assert status == 200 and "error" in json.loads(payload)

    # A second start while one is running is rejected.
    _app, client2, _, _log2 = factory(outcomes={"https://slow.test/": ["hang"]})
    status, _, resp = client2.json("POST", "/api/start", {"urls": "https://slow.test/"})
    assert resp == {"ok": True}
    for _ in range(100):
        if read_worker_log(_log2):
            break
        time.sleep(0.05)
    status, _, resp = client2.json("POST", "/api/start", {"urls": "https://another.test/"})
    assert resp == {"error": "Batch is already running."}
    client2.post("/api/stop")
    wait_idle(client2, timeout=10)


def test_batch_success_flow_and_export(factory, monkeypatch):
    app, client, data_dir, log_path = factory()
    urls = "https://one.test/a\n\nhttps://two.test/b\n"
    body = {
        "urls": urls,
        "workers": 2,
        "targetViews": 0,
        "retries": 2,
        "timeout": 30,
        "headed": False,
        "useProxy": False,
        "rotateBrowser": False,
        "browserWeights": {"chrome": 50, "firefox": 15, "edge": 15, "brave": 10, "opera": 10},
        "refererWeights": {"google": 40, "youtube": 25, "telegram": 15, "instagram": 10, "direct": 10},
    }
    status, _, resp = client.json("POST", "/api/start", body)
    assert status == 200 and resp == {"ok": True}

    state = wait_idle(client)
    assert state["totalProcessed"] == 2
    assert state["totalSuccess"] == 2 and state["totalFailed"] == 0
    assert state["batchSuccess"] == 2
    assert state["inQueue"] == 0 and state["pct"] == 100
    assert state["speed"].endswith(" links/min")
    assert state["targetViews"] == 0
    assert len(state["history"]) == 2
    for rec in state["history"]:
        assert set(rec) == {"SourceUrl", "Destination", "Title", "Status", "Time", "LatencyMs"}
        assert rec["Status"] == "OK"
        assert rec["Destination"].endswith("/final")
        assert rec["Title"] == "Final Destination"
        assert rec["LatencyMs"] == 1234
        assert TIME_RE.match(rec["Time"])
    assert {r["SourceUrl"] for r in state["history"]} == {"https://one.test/a", "https://two.test/b"}

    # perfSeries starts with 12 zeros and appends cumulative batchSuccess values.
    assert len(state["perfSeries"]) == 14
    assert state["perfSeries"][-2:] == [1, 2]

    logs = [entry.split("|", 2) for entry in state["logs"]]
    statuses = [x[0] for x in logs]
    assert all(TIME_RE.match(x[1]) for x in logs)
    messages = [x[2] for x in logs]
    assert messages[0] == "Batch finished."
    assert any(
        m == "Batch started: 2 URL(s) · Target: Once · 2 workers · 3-Page Mobile Flow"
        for m in messages
    )
    assert sum("] DONE (1.2s)" in m for m in messages) == 2
    assert any("[Worker 1] Opening https://" in m for m in messages)
    assert any("] FAIL" in m for m in messages) is False
    assert "ERR" not in statuses

    # Worker invocation arguments.
    invocations = read_worker_log(log_path)
    assert len(invocations) == 2
    for inv in invocations:
        assert inv["browser"] == "chrome"
        assert inv["referer"] == ""
        assert inv["proxy"] == ""
        assert inv["timeout"] == 30
        assert inv["mobile"] is True and inv["headed"] is False
        assert re.fullmatch(r"[0-9a-f]{32}", inv["seed"])

    # Persistence + CSV export + clears.
    saved = json.loads((data_dir / "history.json").read_text(encoding="utf-8"))
    assert len(saved) == 2 and saved[0]["Status"] == "OK"

    status, headers, csv_bytes = client.get("/api/export-csv")
    assert status == 200
    assert headers["content-type"] == "text/csv; charset=utf-8"
    assert headers["content-disposition"] == "attachment; filename=mitytech-resolved-links.csv"
    csv_text = csv_bytes.decode("utf-8")
    lines = csv_text.split("\r\n")
    assert lines[0] == "Time,Status,LatencyMs,SourceUrl,Destination,Title"
    assert lines[-1] == ""
    for line, rec in zip(lines[1:-1], state["history"]):
        assert line == (
            f'"{rec["Time"]}","OK",1234,"{rec["SourceUrl"]}",'
            f'"{rec["Destination"]}","Final Destination"'
        )

    # Restart loads history from history.json.
    app2, client2, _, _ = factory()
    st2 = client2.json("GET", "/api/state")[2]
    assert len(st2["history"]) == 2

    # Clear logs (no log line added) and clear history.
    status, _, payload = client.post("/api/logs/clear")
    assert status == 200 and json.loads(payload) == {"ok": True}
    assert client.json("GET", "/api/state")[2]["logs"] == []
    status, _, payload = client.post("/api/history/clear")
    assert status == 200 and json.loads(payload) == {"ok": True}
    st3 = client.json("GET", "/api/state")[2]
    assert st3["history"] == []
    assert st3["logs"][0].endswith("|History cleared.")
    assert json.loads((data_dir / "history.json").read_text(encoding="utf-8")) == []


def test_retry_then_success(factory):
    url = "https://flaky.test/x"
    app, client, _data_dir, log_path = factory(outcomes={url: ["fail", "ok"]})
    status, _, resp = client.json(
        "POST",
        "/api/start",
        {"urls": url, "workers": 1, "retries": 2, "timeout": 30, "useProxy": False},
    )
    assert resp == {"ok": True}
    state = wait_idle(client)
    assert state["totalProcessed"] == 1
    assert state["totalSuccess"] == 1 and state["totalFailed"] == 0
    assert len(state["history"]) == 1 and state["history"][0]["Status"] == "OK"
    assert len(read_worker_log(log_path)) == 2
    messages = [entry.split("|", 2)[2] for entry in state["logs"]]
    assert any("] DONE" in m for m in messages)
    assert not any("] FAIL" in m for m in messages)


def test_retry_exhausted(factory):
    url = "https://dead.test/x"
    app, client, _data_dir, log_path = factory(outcomes={url: ["fail"]})
    status, _, resp = client.json(
        "POST",
        "/api/start",
        {"urls": url, "workers": 2, "retries": 2, "timeout": 30, "useProxy": False},
    )
    assert resp == {"ok": True}
    state = wait_idle(client)
    assert state["totalProcessed"] == 1
    assert state["totalSuccess"] == 0 and state["totalFailed"] == 1
    assert len(read_worker_log(log_path)) == 3  # 1 initial + 2 retries
    rec = state["history"][0]
    assert rec["Status"] == "ERR"
    assert rec["Title"] == "simulated fail"
    assert rec["LatencyMs"] == 1234
    messages = [entry.split("|", 2)[2] for entry in state["logs"]]
    assert any("] FAIL (1.2s) · https://dead.test/x · simulated fail" in m for m in messages)


def test_retries_clamped_to_five(factory):
    url = "https://dead2.test/x"
    app, client, _data_dir, log_path = factory(outcomes={url: ["fail"]})
    client.json("POST", "/api/start", {"urls": url, "workers": 1, "retries": 99, "timeout": 1})
    state = wait_idle(client)
    assert len(read_worker_log(log_path)) == 6  # 1 + 5
    assert state["totalFailed"] == 1


def test_target_views_queue_and_perf_cap(factory):
    app, client, _data_dir, log_path = factory(
        outcomes={"https://a.test/1": ["ok"], "https://b.test/2": ["ok"]}, sleep_ms=300
    )
    body = {
        "urls": "https://a.test/1\nhttps://b.test/2",
        "workers": 1,
        "targetViews": 3,
        "retries": 0,
        "timeout": 30,
        "useProxy": False,
        "rotateBrowser": False,
    }
    status, _, resp = client.json("POST", "/api/start", body)
    assert resp == {"ok": True}
    state = client.json("GET", "/api/state")[2]
    assert state["running"] is True
    assert state["targetViews"] == 3
    assert state["inQueue"] == 3
    assert state["batchSuccess"] == 0
    assert state["pct"] == 0

    state = wait_idle(client)
    assert state["totalProcessed"] == 3 and state["totalSuccess"] == 3
    assert state["batchSuccess"] == 3 and state["targetViews"] == 3
    assert state["inQueue"] == 0 and state["pct"] == 100
    assert len(state["history"]) == 3
    assert len(read_worker_log(log_path)) == 3
    messages = [entry.split("|", 2)[2] for entry in state["logs"]]
    assert "Batch started: 2 URL(s) · Target: 3 views · 1 workers · 3-Page Mobile Flow" in messages
    assert "Target reached (3/3 views)! Stopping engine." in messages

    # Perf series cap: 12 initial zeros + 3 completions = 15 entries.
    assert state["perfSeries"] == [0] * 12 + [1, 2, 3]


def test_perf_series_cap_24(factory):
    app, client, _data_dir, _log = factory(outcomes={"https://fast.test/": ["ok"]})
    client.json(
        "POST",
        "/api/start",
        {"urls": "https://fast.test/", "workers": 4, "targetViews": 30, "retries": 0, "timeout": 30},
    )
    state = wait_idle(client, timeout=30)
    # Up to `workers - 1` jobs already in flight may finish after the target is
    # hit (same behaviour as the original .NET engine).
    assert 30 <= state["totalSuccess"] <= 33
    assert state["batchSuccess"] == state["totalSuccess"]
    assert len(state["perfSeries"]) == 24
    assert state["perfSeries"][-1] == state["batchSuccess"]


def test_rotation_weights_and_proxies(factory):
    app, client, _data_dir, log_path = factory()
    proxies = "http://p0.test:1111\nhttp://u:p@p1.test:2222\nsocks5://p2.test:3333"
    client.post("/api/proxies", {"proxies": proxies})
    body = {
        "urls": "https://x.test/0\nhttps://x.test/1\nhttps://x.test/2",
        "workers": 1,
        "retries": 0,
        "timeout": 30,
        "useProxy": True,
        "rotateBrowser": True,
        "browserWeights": {"chrome": 0, "firefox": 100, "edge": 0, "brave": 0, "opera": 0},
        "refererWeights": {"google": 0, "youtube": 0, "telegram": 0, "instagram": 0, "direct": 100},
    }
    assert client.json("POST", "/api/start", body)[2] == {"ok": True}
    state = wait_idle(client)
    assert state["totalSuccess"] == 3
    invocations = read_worker_log(log_path)
    assert [i["url"] for i in invocations] == [
        "https://x.test/0",
        "https://x.test/1",
        "https://x.test/2",
    ]
    assert [i["proxy"] for i in invocations] == [
        "http://p0.test:1111",
        "http://u:p@p1.test:2222",
        "socks5://p2.test:3333",
    ]
    assert all(i["browser"] == "firefox" for i in invocations)
    assert all(i["referer"] == "" for i in invocations)

    log_path.unlink()
    body2 = {
        "urls": "https://y.test/one",
        "workers": 1,
        "retries": 0,
        "timeout": 30,
        "useProxy": False,
        "rotateBrowser": True,
        "browserWeights": {"chrome": 0, "firefox": 0, "edge": 0, "brave": 0, "opera": 100},
        "refererWeights": {"google": 100, "youtube": 0, "telegram": 0, "instagram": 0, "direct": 0},
    }
    assert client.json("POST", "/api/start", body2)[2] == {"ok": True}
    wait_idle(client)
    invocations = read_worker_log(log_path)
    assert len(invocations) == 1
    assert invocations[0]["browser"] == "opera"
    assert invocations[0]["referer"] == "https://www.google.com/"
    assert invocations[0]["proxy"] == ""
    # Headed flag, clamped timeout.
    log_path.unlink()
    params = {"urls": "https://z.test/", "workers": 100, "timeout": 1, "headed": True, "useProxy": False, "rotateBrowser": False}
    assert client.json("POST", "/api/start", params)[2] == {"ok": True}
    wait_idle(client)
    inv = read_worker_log(log_path)[0]
    assert inv["headed"] is True and inv["timeout"] == 15


def test_stop_running_batch(factory):
    app, client, _data_dir, log_path = factory(
        outcomes={"https://slow.test/": ["hang"], "https://slow.test/2": ["hang"]}
    )
    started = time.time()
    status, _, resp = client.json(
        "POST",
        "/api/start",
        {"urls": "https://slow.test/\nhttps://slow.test/2", "workers": 2, "retries": 4, "timeout": 30},
    )
    assert resp == {"ok": True}
    wait_for(lambda: len(read_worker_log(log_path)) == 2, timeout=5)
    state = client.json("GET", "/api/state")[2]
    assert state["running"] is True and state["inQueue"] == 2

    assert client.json("POST", "/api/stop", {})[2] == {"ok": True}
    state = wait_idle(client, timeout=10)
    assert time.time() - started < 9
    assert state["running"] is False
    assert state["inQueue"] == 0 and state["pct"] == 100
    messages = [entry.split("|", 2) for entry in state["logs"]]
    assert any(m[0] == "ERR" and m[2] == "Batch stopped by operator" for m in messages)
    assert messages[0][2] == "Batch finished."
    # Killed workers end with no result JSON -> ERR "Exit code -9" record(s).
    assert state["totalProcessed"] >= 1 and state["totalFailed"] == state["totalProcessed"]
    for rec in state["history"]:
        assert rec["Status"] == "ERR" and rec["Title"] == "Exit code -9"


def test_crash_worker_stderr_becomes_title(factory):
    url = "https://crash.test/"
    app, client, _dir, _log = factory(outcomes={url: ["crash"]})
    client.json("POST", "/api/start", {"urls": url, "workers": 1, "retries": 0, "timeout": 30})
    state = wait_idle(client)
    assert state["totalProcessed"] == 1 and state["totalFailed"] == 1
    rec = state["history"][0]
    assert rec["Status"] == "ERR"
    assert rec["Destination"] == ""
    assert rec["Title"] == "worker exploded"
    messages = [entry.split("|", 2)[2] for entry in state["logs"]]
    assert any("] FAIL" in m and "worker exploded" in m for m in messages)


def test_result_finalized_when_worker_cleanup_stalls(factory, monkeypatch):
    # Regression: the worker emits its result and then Playwright/Chrome
    # shutdown can stall.  The backend must finalize the record and reap the
    # lingering process group instead of blocking the whole batch.
    monkeypatch.setattr(server_mod, "_WORKER_EXIT_GRACE_SEC", 0.4)
    monkeypatch.setenv("FAKE_HANG_AFTER_RESULT_MS", "30000")
    url = "https://stuck-cleanup.test/"
    app, client, _dir, _log = factory()
    started = time.monotonic()
    status, _, resp = client.json("POST", "/api/start", {"urls": url, "workers": 1, "retries": 0})
    assert status == 200 and resp == {"ok": True}
    state = wait_idle(client, timeout=6.0)
    elapsed = time.monotonic() - started
    assert elapsed < 5.0, elapsed
    assert state["totalProcessed"] == 1 and state["totalSuccess"] == 1
    rec = state["history"][0]
    assert rec["Status"] == "OK"
    assert rec["Destination"] == url.rstrip("/") + "/final"


def test_open_url_endpoint(factory, monkeypatch):
    app, client, _dir, _log = factory()
    captured: list[str] = []
    monkeypatch.setattr(app, "open_external_url", lambda url: captured.append(url))
    status, _, resp = client.json("POST", "/api/open-url", {"url": "  https://example.com/x  "})
    assert status == 200 and resp == {"ok": True}
    assert captured == ["https://example.com/x"]

    # Real method: only http(s) URLs are opened, through the platform opener.
    spawned: list[list[str]] = []

    class DummyPopen:
        def __init__(self, args, **kwargs):
            spawned.append(list(args))

    monkeypatch.setattr(server_mod.subprocess, "Popen", DummyPopen)
    AppServer.open_external_url(app, "javascript:alert(1)")
    AppServer.open_external_url(app, "file:///etc/passwd")
    AppServer.open_external_url(app, "http://good.test/path")
    assert len(spawned) == 1
    assert spawned[0][0] in ("open", "xdg-open")
    assert spawned[0][1] == "http://good.test/path"
