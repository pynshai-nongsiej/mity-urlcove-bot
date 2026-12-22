"""Cross-platform port of the original .NET ``MityRamShortnerAI.AppServer``.

The original app hosted an embedded HTTP server on 127.0.0.1 (random free
port) inside a WebView2 WinForms window.  This module reproduces the same
HTTP API, persistence files, worker orchestration, retry/rotation logic,
live logs, history and CSV export using only the Python standard library.

Public endpoints (identical to the original):
    GET  /                       -> embedded UI (ui/index.html)
    GET  /index.html             -> same UI
    GET  /favicon.ico            -> embedded icon
    GET  /api/state              -> live state JSON
    POST /api/start              -> start batch {urls, workers, targetViews, ...}
    POST /api/stop               -> stop current batch
    POST /api/settings           -> save adminKey
    POST /api/proxies            -> save proxy list
    POST /api/logs/clear         -> clear live logs
    POST /api/history/clear      -> clear resolved history
    GET  /api/export-csv         -> download history CSV
    POST /api/open-url           -> open an external http(s) URL
"""

from __future__ import annotations

import base64
import json
import os
import queue
import random
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .paths import data_dir, package_dir

BROWSER_KEYS = ("chrome", "firefox", "edge", "brave", "opera")

REF_URLS = {
    "google": "https://www.google.com/",
    "youtube": "https://m.youtube.com/",
    "telegram": "https://t.me/",
    "instagram": "https://www.instagram.com/",
    "direct": "",
}

PROXY_ERROR_MARKERS = (
    "ERR_PROXY_",
    "ERR_TUNNEL_",
    "ERR_HTTP_RESPONSE_CODE_FAILURE",
    "ERR_NO_SUPPORTED_PROXIES",
)

# How long to wait for a worker to exit gracefully after it has emitted its
# final ``result`` line.  The worker watchdog force-exits after 10s of stalled
# browser shutdown; afterwards the process group is killed.
_WORKER_EXIT_GRACE_SEC = 12.0


def _now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _fmt_num(value: float) -> str:
    """Format a 1-decimal rounded double the way .NET's ToString() does."""
    text = f"{value:.1f}"
    return text[:-2] if text.endswith(".0") else text


def _convert_to_int(value: Any) -> int:
    """Approximate System.Convert.ToInt32."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    return int(str(value).strip())


def _convert_to_bool(value: Any) -> bool:
    """Approximate System.Convert.ToBoolean."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text == "true":
        return True
    if text == "false":
        return False
    raise ValueError(f"String '{value}' was not recognized as a valid Boolean.")


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    return str(value)


def _normalize_record(rec: dict[str, Any]) -> dict[str, Any]:
    """Return a ResolvedRecord dict with the original property order/names."""
    return {
        "SourceUrl": _as_text(rec.get("SourceUrl")),
        "Destination": _as_text(rec.get("Destination")),
        "Title": _as_text(rec.get("Title")),
        "Status": _as_text(rec.get("Status")),
        "Time": _as_text(rec.get("Time")),
        "LatencyMs": _convert_to_int(rec.get("LatencyMs")),
    }


def _esc_csv(value: Any) -> str:
    return _as_text(value).replace('"', '""')


class AppServer:
    """Backend state + batch orchestration (port of AppServer.cs)."""

    def __init__(self, work_dir: Path | None = None) -> None:
        self._data_dir = Path(work_dir) if work_dir is not None else Path(data_dir())
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._config_path = self._data_dir / "config.json"
        self._history_path = self._data_dir / "history.json"
        self._proxies_path = self._data_dir / "proxies.txt"

        self._admin_key = ""
        self._proxies: list[str] = []
        self._history: list[dict[str, Any]] = []
        self._live_logs: list[str] = []
        self._lock = threading.RLock()

        self._total_processed = 0
        self._total_success = 0
        self._total_failed = 0
        self._in_queue = 0
        self._last_pct = 0
        self._target_views = 0
        self._batch_success = 0
        self._perf_series: list[int] = [0] * 12
        self._last_speed = "0 links/min"
        self._is_running = False
        self._stop_event: threading.Event | None = None

        self._robot_data_uri = ""
        self._logo_data_uri = ""
        self._ico_bytes = b""
        self._html_cache = ""

        self._cpu_cores = 1
        self._ram_gb = 8
        self._avail_ram_gb = 4
        self._recommended_workers = 1
        self._rng = random.Random()

        self._detect_hardware()
        self._load_persisted()
        self._load_resources()

    # ------------------------------------------------------------------ setup
    def _detect_hardware(self) -> None:
        self._cpu_cores = max(1, os.cpu_count() or 1)
        self._ram_gb = 8
        self._avail_ram_gb = 4
        try:
            if sys.platform == "darwin":
                total = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
                self._ram_gb = max(1, int(round(total / 1024**3)))
                # Available memory: use vm_stat free+inactive+speculative pages.
                try:
                    vm = subprocess.check_output(["vm_stat"], text=True)
                    page_size = 4096
                    m = re.search(r"page size of (\d+) bytes", vm)
                    if m:
                        page_size = int(m.group(1))
                    free_pages = 0
                    for line in vm.splitlines():
                        if line.startswith(("Pages free", "Pages inactive", "Pages speculative")):
                            free_pages += int(line.split(":")[1].strip().rstrip("."))
                    self._avail_ram_gb = max(1, int(free_pages * page_size / 1024**3))
                except Exception:
                    self._avail_ram_gb = max(1, self._ram_gb // 2)
            elif os.name == "posix":
                info: dict[str, int] = {}
                with open("/proc/meminfo", encoding="utf-8") as fh:
                    for line in fh:
                        parts = line.split()
                        if len(parts) >= 2:
                            info[parts[0].rstrip(":")] = int(parts[1]) * 1024
                total = info.get("MemTotal", 0)
                avail = info.get("MemAvailable", info.get("MemFree", 0))
                if total:
                    self._ram_gb = max(1, int(round(total / 1024**3)))
                    self._avail_ram_gb = max(1, int(avail // 1024**3))
        except Exception:
            pass
        by_ram = max(1, int((self._avail_ram_gb * 1024) // 450))
        by_cpu = max(1, int(self._cpu_cores * 0.75))
        self._recommended_workers = max(1, min(24, min(by_ram, by_cpu)))

    def _load_persisted(self) -> None:
        try:
            if self._config_path.exists():
                cfg = json.loads(self._config_path.read_text(encoding="utf-8-sig"))
                if isinstance(cfg, dict) and "adminKey" in cfg:
                    self._admin_key = _as_text(cfg.get("adminKey"))
        except Exception:
            pass
        try:
            if self._proxies_path.exists():
                for line in self._proxies_path.read_text(encoding="utf-8-sig").splitlines():
                    line = line.strip()
                    if line:
                        self._proxies.append(line)
        except Exception:
            pass
        try:
            if self._history_path.exists():
                data = json.loads(self._history_path.read_text(encoding="utf-8-sig"))
                if isinstance(data, list):
                    self._history.extend(
                        _normalize_record(r) for r in data if isinstance(r, dict)
                    )
        except Exception:
            pass

    def _load_resources(self) -> None:
        ui_dir = package_dir() / "ui"
        try:
            robot = (ui_dir / "robot.png").read_bytes()
            self._robot_data_uri = "data:image/png;base64," + base64.b64encode(robot).decode("ascii")
        except Exception:
            pass
        try:
            logo = (ui_dir / "logo.png").read_bytes()
            self._logo_data_uri = "data:image/png;base64," + base64.b64encode(logo).decode("ascii")
        except Exception:
            pass
        try:
            self._ico_bytes = (ui_dir / "app.ico").read_bytes()
        except Exception:
            pass
        try:
            html = (ui_dir / "index.html").read_text(encoding="utf-8")
            self._html_cache = html.replace("{{ROBOT_URI}}", self._robot_data_uri).replace(
                "{{LOGO_URI}}", self._logo_data_uri
            )
        except Exception:
            self._html_cache = ""

    # ------------------------------------------------------------- persistence
    def _save_history(self) -> None:
        try:
            with self._lock:
                snapshot = list(self._history[:500])
            self._history_path.write_text(
                json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
            )
        except Exception:
            pass

    # ------------------------------------------------------------------- logs
    def add_log(self, status: str, message: str) -> None:
        with self._lock:
            self._live_logs.insert(0, f"{status}|{_now_hms()}|{message}")
            if len(self._live_logs) > 1000:
                del self._live_logs[1000:]

    # ---------------------------------------------------------------- state
    def get_state_object(self) -> dict[str, Any]:
        with self._lock:
            low = [p.lower() for p in self._proxies]
            http_count = sum(1 for p, pl in zip(self._proxies, low) if pl.startswith("http://") or "://" not in p)
            https_count = sum(1 for pl in low if pl.startswith("https://"))
            socks4_count = sum(1 for pl in low if pl.startswith("socks4://"))
            socks5_count = sum(1 for pl in low if pl.startswith("socks5://"))
            return {
                "totalProcessed": self._total_processed,
                "totalSuccess": self._total_success,
                "totalFailed": self._total_failed,
                "inQueue": self._in_queue,
                "pct": self._last_pct,
                "speed": self._last_speed,
                "running": self._is_running,
                "hasKey": bool(self._admin_key),
                "proxyCount": len(self._proxies),
                "httpCount": http_count,
                "httpsCount": https_count,
                "socks4Count": socks4_count,
                "socks5Count": socks5_count,
                "cpuCores": self._cpu_cores,
                "ramGb": self._ram_gb,
                "availRamGb": self._avail_ram_gb,
                "recommendedWorkers": self._recommended_workers,
                "targetViews": self._target_views,
                "batchSuccess": self._batch_success,
                "perfSeries": list(self._perf_series),
                "logs": self._live_logs[:300],
                "history": self._history[:200],
            }

    # ------------------------------------------------------------- mutations
    def set_admin_key(self, key: str) -> None:
        with self._lock:
            self._admin_key = key.strip()
            value = self._admin_key
        try:
            self._config_path.write_text(
                json.dumps({"adminKey": value}, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
        except Exception:
            pass
        self.add_log("OK", "ADMIN_RESOLVER_KEY saved to local vault")

    def set_proxies(self, raw: str) -> int:
        lines = [x.strip() for x in re.split(r"[\r\n]+", raw or "") if x.strip()]
        with self._lock:
            self._proxies.clear()
            self._proxies.extend(lines)
        try:
            text = "\n".join(lines)
            if lines:
                text += "\n"
            self._proxies_path.write_text(text, encoding="utf-8")
        except Exception:
            pass
        self.add_log("OK", f"Loaded {len(lines)} proxies into pool")
        return len(lines)

    def clear_logs(self) -> None:
        with self._lock:
            self._live_logs.clear()

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()
        self._save_history()
        self.add_log("OK", "History cleared.")

    def cancel_current_batch(self) -> None:
        with self._lock:
            ev = self._stop_event
        if ev is not None:
            ev.set()

    def export_csv(self) -> bytes:
        out = ["Time,Status,LatencyMs,SourceUrl,Destination,Title\r\n"]
        with self._lock:
            snap = list(self._history)
        for item in snap:
            out.append(
                '"{0}","{1}",{2},"{3}","{4}","{5}"\r\n'.format(
                    _esc_csv(item.get("Time")),
                    _esc_csv(item.get("Status")),
                    _convert_to_int(item.get("LatencyMs")),
                    _esc_csv(item.get("SourceUrl")),
                    _esc_csv(item.get("Destination")),
                    _esc_csv(item.get("Title")),
                )
            )
        return "".join(out).encode("utf-8")

    # ------------------------------------------------------------ worker glue
    def _worker_command(self) -> tuple[list[str], bool]:
        env_cmd = os.environ.get("MITY_WORKER_CMD", "").strip()
        if env_cmd:
            return shlex.split(env_cmd), False
        worker_py = package_dir() / "worker.py"
        return [sys.executable, str(worker_py)], True

    @staticmethod
    def _kill_process_tree(proc: subprocess.Popen) -> None:
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _resolve_via_browser_flow(
        self,
        worker_id: int,
        url: str,
        proxy: str,
        browser_name: str,
        referer: str,
        headed: bool,
        timeout_sec: int,
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        sw = time.monotonic()
        base_cmd, using_default = self._worker_command()
        if using_default and not (package_dir() / "worker.py").exists():
            return {
                "SourceUrl": url,
                "Destination": "",
                "Title": "mity_flow_worker.py not found",
                "Status": "ERR",
                "Time": _now_hms(),
                "LatencyMs": 0,
            }

        cmd = list(base_cmd) + [
            "--url", url,
            "--timeout", str(timeout_sec),
            "--mobile",
            "--browser", browser_name,
            "--seed", uuid.uuid4().hex,
        ]
        if referer:
            cmd += ["--referer", referer]
        if headed:
            cmd.append("--headed")
        if proxy:
            cmd += ["--proxy", proxy]

        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "stdin": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "cwd": str(package_dir()),
        }
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True
        else:
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        proc = subprocess.Popen(cmd, **popen_kwargs)

        stderr_chunks: list[str] = []

        def _read_stderr() -> None:
            try:
                if proc.stderr is not None:
                    stderr_chunks.append(proc.stderr.read())
            except Exception:
                pass

        err_thread = threading.Thread(target=_read_stderr, daemon=True)
        err_thread.start()

        done = threading.Event()

        def _watch_cancel() -> None:
            while not done.is_set():
                if cancel_event.wait(0.1):
                    if proc.poll() is None:
                        self._kill_process_tree(proc)
                    return

        threading.Thread(target=_watch_cancel, daemon=True).start()

        final_rec: dict[str, Any] | None = None
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except Exception:
                    continue
                if not isinstance(payload, dict):
                    continue
                kind = _as_text(payload.get("type"))
                if kind == "step":
                    msg = _as_text(payload.get("message"))
                    if msg:
                        self.add_log("STEP", f"[Worker {worker_id}] {msg}")
                elif kind == "result":
                    ok = _convert_to_bool(payload.get("ok", False))
                    destination = _as_text(payload.get("destination"))
                    title = _as_text(payload.get("title"))
                    error = _as_text(payload.get("error"))
                    if payload.get("latency_ms") is None:
                        latency_ms = int((time.monotonic() - sw) * 1000)
                    else:
                        latency_ms = _convert_to_int(payload.get("latency_ms"))
                    final_rec = {
                        "SourceUrl": url,
                        "Destination": destination,
                        "Title": title if ok else error,
                        "Status": "OK" if ok else "ERR",
                        "Time": _now_hms(),
                        "LatencyMs": latency_ms,
                    }
                    # The worker emits exactly one result line and then only
                    # performs best-effort browser cleanup.  Stop reading now
                    # so a stalled Playwright/Chrome shutdown can never keep
                    # the batch from finalizing (the worker watchdog and the
                    # process-group reap below bound the remaining wait).
                    break
            # Give the worker time to close the browser gracefully, but do
            # not wait forever: the worker watchdog force-exits after 10s and
            # the process group is killed below.
            try:
                proc.wait(timeout=_WORKER_EXIT_GRACE_SEC)
            except subprocess.TimeoutExpired:
                self._kill_process_tree(proc)
        finally:
            done.set()

        err_thread.join(timeout=2)
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        # Reap any Playwright driver / browser processes still lingering in
        # the worker's process group.  The worker emits its result before
        # cleanup and its watchdog may force-exit if browser shutdown stalls,
        # which would otherwise leave orphaned browser processes behind.
        self._kill_process_tree(proc)

        if final_rec is not None:
            return final_rec

        stderr_text = "".join(stderr_chunks).strip()
        return {
            "SourceUrl": url,
            "Destination": "",
            "Title": stderr_text if stderr_text else f"Exit code {proc.returncode}",
            "Status": "ERR",
            "Time": _now_hms(),
            "LatencyMs": int((time.monotonic() - sw) * 1000),
        }

    # ------------------------------------------------------------- batch run
    def start_batch(self, body: dict[str, Any]) -> str:
        with self._lock:
            if self._is_running:
                return "Batch is already running."

        text = _as_text(body.get("urls"))
        urls: list[str] = []
        for raw in re.split(r"[\r\n]+", text):
            u = raw.strip()
            if u.lower().startswith("http://") or u.lower().startswith("https://"):
                urls.append(u)
        if not urls:
            return "No valid URLs provided."

        workers = (
            max(1, min(64, _convert_to_int(body["workers"])))
            if "workers" in body
            else self._recommended_workers
        )
        target_views = max(0, _convert_to_int(body["targetViews"])) if "targetViews" in body else 0
        retries = (
            max(0, min(5, _convert_to_int(body["retries"]))) if "retries" in body else 2
        )
        timeout_sec = (
            max(15, min(300, _convert_to_int(body["timeout"]))) if "timeout" in body else 120
        )
        headed = "headed" in body and _convert_to_bool(body["headed"])
        use_proxy = "useProxy" in body and _convert_to_bool(body["useProxy"])
        rotate_browser = (
            _convert_to_bool(body["rotateBrowser"]) if "rotateBrowser" in body else True
        )

        weights = {"chrome": 50, "firefox": 15, "edge": 15, "brave": 10, "opera": 10}
        browser_weights = body.get("browserWeights")
        if isinstance(browser_weights, dict):
            for key in BROWSER_KEYS:
                if key in browser_weights:
                    weights[key] = max(0, _convert_to_int(browser_weights[key]))
        total_w = sum(weights.values())
        if total_w <= 0:
            weights["chrome"] = 100
            total_w = 100

        ref_weights = {"google": 40, "youtube": 25, "telegram": 15, "instagram": 10, "direct": 10}
        referer_weights = body.get("refererWeights")
        if isinstance(referer_weights, dict):
            for key in list(REF_URLS.keys()):
                if key in referer_weights:
                    ref_weights[key] = max(0, _convert_to_int(referer_weights[key]))
        total_ref_w = sum(ref_weights.values())
        if total_ref_w <= 0:
            ref_weights["direct"] = 100
            total_ref_w = 100

        total_jobs = target_views if target_views > 0 else len(urls)
        stop_event = threading.Event()
        with self._lock:
            self._is_running = True
            self._target_views = target_views
            self._batch_success = 0
            self._in_queue = total_jobs
            self._last_pct = 0
            self._stop_event = stop_event

        target_text = f"{target_views} views" if target_views > 0 else "Once"
        self.add_log(
            "OK",
            f"Batch started: {len(urls)} URL(s) · Target: {target_text} · "
            f"{workers} workers · 3-Page Mobile Flow",
        )

        batch_thread = threading.Thread(
            target=self._run_batch,
            args=(
                urls,
                workers,
                target_views,
                retries,
                timeout_sec,
                headed,
                use_proxy,
                rotate_browser,
                weights,
                total_w,
                ref_weights,
                total_ref_w,
                stop_event,
            ),
            daemon=True,
            name="urlcove-batch",
        )
        batch_thread.start()
        return ""

    def _run_batch(
        self,
        urls: list[str],
        workers: int,
        target_views: int,
        retries: int,
        timeout_sec: int,
        headed: bool,
        use_proxy: bool,
        rotate_browser: bool,
        weights: dict[str, int],
        total_w: int,
        ref_weights: dict[str, int],
        total_ref_w: int,
        stop_event: threading.Event,
    ) -> None:
        total_jobs = target_views if target_views > 0 else len(urls)
        batch_start = time.monotonic()
        sem = threading.BoundedSemaphore(workers)
        worker_slots: queue.Queue[int] = queue.Queue()
        for i in range(1, workers + 1):
            worker_slots.put(i)
        done_in_batch = 0
        tasks: list[threading.Thread] = []

        def run_job(u: str, idx: int, worker_id: int) -> None:
            nonlocal done_in_batch
            try:
                chosen_browser = "chrome"
                if rotate_browser:
                    with self._lock:
                        num2 = self._rng.randrange(total_w)
                    acc = 0
                    for key in BROWSER_KEYS:
                        acc += weights.get(key, 0)
                        if num2 < acc:
                            chosen_browser = key
                            break

                chosen_ref = ""
                if rotate_browser:
                    with self._lock:
                        num4 = self._rng.randrange(total_ref_w)
                    acc = 0
                    for key, weight in ref_weights.items():
                        acc += weight
                        if num4 < acc:
                            chosen_ref = REF_URLS[key]
                            break

                rec: dict[str, Any] | None = None
                for attempt in range(retries + 1):
                    if stop_event.is_set():
                        break
                    proxy = ""
                    with self._lock:
                        if use_proxy and self._proxies:
                            proxy = self._proxies[(idx + attempt) % len(self._proxies)]
                    rec = self._resolve_via_browser_flow(
                        worker_id, u, proxy, chosen_browser, chosen_ref, headed, timeout_sec, stop_event
                    )
                    if rec is not None and rec["Status"] == "OK":
                        break

                if rec is not None:
                    hit_target = False
                    with self._lock:
                        self._total_processed += 1
                        if rec["Status"] == "OK":
                            self._total_success += 1
                            self._batch_success += 1
                        else:
                            self._total_failed += 1
                        self._history.insert(0, rec)
                        if len(self._history) > 500:
                            del self._history[500:]
                        done_in_batch += 1
                        self._perf_series.append(self._batch_success)
                        if len(self._perf_series) > 24:
                            self._perf_series.pop(0)
                        num6 = target_views if target_views > 0 else total_jobs
                        num7 = self._batch_success if target_views > 0 else done_in_batch
                        self._in_queue = max(0, num6 - num7)
                        self._last_pct = min(100, round(num7 * 100.0 / max(1, num6)))
                        minutes = max(0.01, (time.monotonic() - batch_start) / 60.0)
                        self._last_speed = (
                            f"{_fmt_num(round(done_in_batch / minutes, 1))} links/min"
                        )
                        if target_views > 0 and self._batch_success >= target_views:
                            hit_target = True
                        batch_success_now = self._batch_success

                    if rec["Status"] == "OK":
                        self.add_log(
                            "OK",
                            f"[Worker {worker_id}] DONE ({rec['LatencyMs'] / 1000.0:.1f}s) · "
                            f"{rec['SourceUrl']} -> {rec['Destination']}",
                        )
                    else:
                        self.add_log(
                            "ERR",
                            f"[Worker {worker_id}] FAIL ({rec['LatencyMs'] / 1000.0:.1f}s) · "
                            f"{rec['SourceUrl']} · {rec['Title']}",
                        )
                    if hit_target:
                        self.add_log(
                            "OK",
                            f"Target reached ({batch_success_now}/{target_views} views)! Stopping engine.",
                        )
                        stop_event.set()
            except Exception as ex:  # noqa: BLE001
                self.add_log("ERR", f"Failed: {u} ({ex})")
            finally:
                worker_slots.put(worker_id)
                sem.release()

        job_idx = 0
        while not stop_event.is_set():
            if target_views > 0:
                with self._lock:
                    if self._batch_success >= target_views:
                        break
            elif job_idx >= len(urls):
                break

            u = urls[job_idx % len(urls)]
            idx = job_idx
            job_idx += 1

            acquired = False
            while not stop_event.is_set():
                if sem.acquire(timeout=0.1):
                    acquired = True
                    break
            if not acquired:
                break

            if target_views > 0:
                with self._lock:
                    if self._batch_success >= target_views:
                        sem.release()
                        break

            try:
                worker_id = worker_slots.get_nowait()
            except queue.Empty:
                worker_id = idx % workers + 1

            t = threading.Thread(target=run_job, args=(u, idx, worker_id), daemon=True)
            tasks.append(t)
            t.start()

        for t in tasks:
            t.join()

        self._save_history()
        with self._lock:
            self._is_running = False
            self._in_queue = 0
            self._last_pct = 100
        self.add_log("OK", "Batch finished.")

    # ------------------------------------------------------------ misc ops
    def open_external_url(self, url: str) -> None:
        url = (url or "").strip()
        if not (url.lower().startswith("https://") or url.lower().startswith("http://")):
            return
        try:
            if sys.platform == "darwin":
                subprocess.Popen(
                    ["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            elif os.name == "posix":
                subprocess.Popen(
                    ["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            else:
                webbrowser.open(url)
        except Exception:
            try:
                webbrowser.open(url)
            except Exception:
                pass


# --------------------------------------------------------------------------
# HTTP layer
# --------------------------------------------------------------------------
class _RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MityUrlcove/5.0"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # silence request logs
        return

    # -- helpers
    def _read_body_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        text = raw.decode("utf-8", "replace").strip()
        if not text:
            return {}
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _send_bytes(
        self,
        body: bytes,
        content_type: str | None = None,
        status: int = 200,
        headers: dict[str, str] | None = None,
        head_only: bool = False,
    ) -> None:
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body and not head_only:
            try:
                self.wfile.write(body)
            except BrokenPipeError:
                pass

    def _send_json(self, obj: Any, head_only: bool = False) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", head_only=head_only)

    # -- dispatch
    def _dispatch(self, method: str, head_only: bool = False) -> None:
        app: AppServer = self.server.app  # type: ignore[attr-defined]
        path = (urlsplit(self.path).path or "/").lower()
        try:
            if path == "/favicon.ico" and app._ico_bytes:
                self._send_bytes(app._ico_bytes, "image/x-icon", head_only=head_only)
            elif path in ("/", "/index.html"):
                self._send_bytes(
                    app._html_cache.encode("utf-8"),
                    "text/html; charset=utf-8",
                    head_only=head_only,
                )
            elif path == "/api/state":
                self._send_json(app.get_state_object(), head_only=head_only)
            elif path == "/api/open-url" and method == "POST":
                body = self._read_body_json()
                app.open_external_url(_as_text(body.get("url")).strip())
                self._send_json({"ok": True})
            elif path == "/api/settings" and method == "POST":
                body = self._read_body_json()
                key = _as_text(body.get("adminKey")) if "adminKey" in body else ""
                app.set_admin_key(key)
                self._send_json({"ok": True})
            elif path == "/api/proxies" and method == "POST":
                body = self._read_body_json()
                raw = _as_text(body.get("proxies")) if "proxies" in body else ""
                count = app.set_proxies(raw)
                self._send_json({"ok": True, "count": count})
            elif path == "/api/logs/clear" and method == "POST":
                app.clear_logs()
                self._send_json({"ok": True})
            elif path == "/api/history/clear" and method == "POST":
                app.clear_history()
                self._send_json({"ok": True})
            elif path == "/api/stop" and method == "POST":
                app.cancel_current_batch()
                app.add_log("ERR", "Batch stopped by operator")
                self._send_json({"ok": True})
            elif path == "/api/start" and method == "POST":
                err = app.start_batch(self._read_body_json())
                if err:
                    self._send_json({"error": err})
                else:
                    self._send_json({"ok": True})
            elif path == "/api/export-csv":
                self._send_bytes(
                    app.export_csv(),
                    "text/csv; charset=utf-8",
                    headers={
                        "Content-Disposition": "attachment; filename=mitytech-resolved-links.csv"
                    },
                    head_only=head_only,
                )
            else:
                self._send_bytes(b"", status=404, head_only=head_only)
        except Exception as ex:  # noqa: BLE001 - mirror .NET catch-all JSON error
            try:
                self._send_json({"error": str(ex)})
            except Exception:
                pass

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("HEAD", head_only=True)

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._dispatch("OPTIONS")


class AppHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], app: AppServer) -> None:
        self.app = app
        super().__init__(server_address, _RequestHandler)


def make_server(app: AppServer, host: str = "127.0.0.1", port: int = 0) -> AppHTTPServer:
    return AppHTTPServer((host, port), app)
