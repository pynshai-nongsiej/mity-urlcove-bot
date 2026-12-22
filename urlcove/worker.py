#!/usr/bin/env python3
"""Mity Flow Worker — cross-platform (macOS / Linux) port.

This is a faithful Python reconstruction of the ``mity_flow_worker.py`` script
bundled inside the original Windows distribution (PyInstaller 6.22.3, Python
3.15 bytecode).  It keeps the same command line interface and emits the same
newline-delimited JSON events on stdout:

    {"type": "step", "step": <int>, "message": "..."}
    {"type": "result", "ok": true, "destination": "...", "title": "...",
     "fp_id": "...", "ip_tag": "...", "browser": "...", "referer": "...",
     "device": "...", "latency_ms": 1234}
    {"type": "result", "ok": false, "error": "...", "destination": "...",
     "fp_id": "...", "latency_ms": 1234}

Cross-platform differences (kept intentionally minimal):
  * When Google Chrome is not installed (``channel="chrome"`` fails), the
    worker falls back to Playwright's bundled Chromium.
  * ``MITY_CHROME_CHANNEL`` can be set to ``""`` to force the bundled
    Chromium, or to another Playwright Chromium channel name.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import secrets
import sys
import threading
import time
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PwTimeout
from playwright.sync_api import sync_playwright

MOBILE_DEVICES = (
    ("Samsung", "SM-S928B", "14", "UP1A.231005.007", 412, 915, 3.5, 12, 8, "Qualcomm", "Adreno (TM) 750"),
    ("Samsung", "SM-S921B", "14", "UP1A.231005.007", 360, 780, 3.0, 8, 8, "Qualcomm", "Adreno (TM) 750"),
    ("Samsung", "SM-S918B", "14", "UP1A.231005.007", 412, 915, 3.5, 12, 8, "Qualcomm", "Adreno (TM) 740"),
    ("Samsung", "SM-A546E", "14", "UP1A.231005.007", 412, 915, 2.625, 8, 8, "ARM", "Mali-G68"),
    ("Samsung", "SM-A346E", "13", "TP1A.220624.014", 412, 915, 2.625, 6, 8, "ARM", "Mali-G68 MC4"),
    ("Samsung", "SM-M346B", "14", "UP1A.231005.007", 412, 915, 2.625, 6, 8, "ARM", "Mali-G68"),
    ("Samsung", "SM-A155F", "14", "UP1A.231005.007", 412, 892, 2.625, 4, 8, "ARM", "Mali-G57 MC2"),
    ("Google", "Pixel 8 Pro", "14", "AP2A.240605.024", 412, 915, 3.0, 12, 8, "ARM", "Mali-G715"),
    ("Google", "Pixel 8", "14", "AP2A.240605.024", 412, 915, 2.625, 8, 8, "ARM", "Mali-G715"),
    ("Google", "Pixel 7a", "14", "AP1A.240505.004", 412, 915, 2.625, 8, 8, "ARM", "Mali-G710"),
    ("Google", "Pixel 7", "13", "TQ3A.230901.001", 412, 915, 2.625, 8, 8, "ARM", "Mali-G710"),
    ("OnePlus", "CPH2581", "14", "UKQ1.230924.001", 412, 915, 3.0, 12, 8, "Qualcomm", "Adreno (TM) 750"),
    ("OnePlus", "CPH2449", "14", "UKQ1.230924.001", 412, 915, 3.0, 8, 8, "Qualcomm", "Adreno (TM) 740"),
    ("OnePlus", "CPH2613", "14", "UKQ1.231108.001", 393, 873, 2.75, 8, 8, "Qualcomm", "Adreno (TM) 720"),
    ("OnePlus", "IV2201", "13", "TP1A.220905.001", 412, 915, 2.625, 8, 8, "Qualcomm", "Adreno (TM) 619"),
    ("Xiaomi", "23127PN0CG", "14", "UKQ1.231003.002", 393, 873, 3.0, 12, 8, "Qualcomm", "Adreno (TM) 750"),
    ("Xiaomi", "2312DRA50G", "14", "UKQ1.231003.002", 393, 873, 3.0, 8, 8, "Qualcomm", "Adreno (TM) 710"),
    ("Xiaomi", "23021RAA2Y", "13", "TKQ1.221114.001", 393, 873, 2.75, 6, 8, "Qualcomm", "Adreno (TM) 610"),
    ("Xiaomi", "2311DRK48G", "14", "UKQ1.230804.001", 393, 873, 3.0, 12, 8, "ARM", "Mali-G615 MC6"),
    ("Xiaomi", "22101316G", "13", "TP1A.220624.014", 393, 873, 2.75, 8, 8, "ARM", "Mali-G68 MC4"),
    ("Vivo", "V2318", "14", "UP1A.231005.007", 393, 873, 2.75, 8, 8, "Qualcomm", "Adreno (TM) 720"),
    ("Vivo", "V2334", "14", "UP1A.231005.007", 393, 873, 2.75, 8, 8, "ARM", "Mali-G615"),
    ("Vivo", "V2250", "13", "TP1A.220624.014", 384, 854, 2.75, 8, 8, "ARM", "Mali-G610 MC6"),
    ("Realme", "RMX3840", "14", "UKQ1.230924.001", 393, 873, 2.75, 8, 8, "Qualcomm", "Adreno (TM) 710"),
    ("Realme", "RMX3741", "13", "TP1A.220624.014", 393, 873, 2.75, 8, 8, "ARM", "Mali-G68 MC4"),
    ("Realme", "RMX3867", "14", "UP1A.231005.007", 360, 800, 2.0, 6, 8, "ARM", "Mali-G57 MC2"),
    ("Oppo", "CPH2599", "14", "UKQ1.230924.001", 393, 873, 2.75, 8, 8, "ARM", "Mali-G68 MC4"),
    ("Oppo", "CPH2525", "13", "TP1A.220905.001", 393, 873, 2.75, 8, 8, "Qualcomm", "Adreno (TM) 619"),
    ("Motorola", "XT2403-2", "14", "U3UMS34.12-42", 412, 915, 2.625, 8, 8, "Qualcomm", "Adreno (TM) 720"),
    ("Motorola", "XT2343-2", "13", "T2TMS33.54-19", 393, 873, 2.75, 8, 8, "Qualcomm", "Adreno (TM) 619"),
    ("Nothing", "A142", "14", "UP1A.231005.007", 412, 915, 2.625, 8, 8, "ARM", "Mali-G610 MC4"),
    ("iQOO", "I2302", "14", "UP1A.231005.007", 393, 873, 2.75, 8, 8, "ARM", "Mali-G615"),
    ("Redmi", "23076RN8DY", "13", "TKQ1.221114.001", 393, 873, 2.75, 6, 8, "Qualcomm", "Adreno (TM) 610"),
    ("Poco", "2311DRK48I", "14", "UKQ1.230924.001", 393, 873, 3.0, 12, 8, "ARM", "Mali-G615 MC6"),
)

CHROME_VERSIONS = (
    "125.0.6422.165",
    "126.0.6478.134",
    "127.0.6533.103",
    "128.0.6613.146",
    "129.0.6668.100",
    "130.0.6723.107",
    "131.0.6778.200",
    "132.0.6834.163",
    "133.0.6943.45",
)

LOCALES = (
    ("en-IN", "Asia/Kolkata"),
    ("en-US", "Asia/Kolkata"),
    ("en-GB", "Asia/Kolkata"),
    ("hi-IN", "Asia/Kolkata"),
)

_JS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "js")
with open(os.path.join(_JS_DIR, "stealth_tail.js"), encoding="utf-8") as _fh:
    _STEALTH_TAIL = _fh.read()
with open(os.path.join(_JS_DIR, "find_and_click.js"), encoding="utf-8") as _fh:
    _FIND_AND_CLICK_JS = _fh.read()

_DEBUG_LOG = os.environ.get("MITY_WORKER_DEBUG_LOG", "").strip()

# Once the final ``result`` JSON line has been flushed, shutting the browser
# down is best-effort only.  Playwright/Chrome cleanup can occasionally stall
# (e.g. while Google Chrome auto-updates or when several Chrome instances run
# concurrently); the watchdog makes sure the process still exits promptly so
# the backend receives EOF and can finalize the job.  The backend reaps any
# leftover browser processes in the worker's process group afterwards.
try:
    _CLEANUP_TIMEOUT = float(os.environ.get("MITY_WORKER_CLEANUP_TIMEOUT", "10") or 10)
except ValueError:
    _CLEANUP_TIMEOUT = 10.0


def _arm_exit_watchdog(code: int) -> threading.Timer | None:
    if _CLEANUP_TIMEOUT <= 0:
        return None
    timer = threading.Timer(_CLEANUP_TIMEOUT, os._exit, args=(code,))
    timer.daemon = True
    timer.start()
    return timer


def _dbg(message: str) -> None:
    """Optional lifecycle tracing (set MITY_WORKER_DEBUG_LOG=/path/to/file)."""
    if not _DEBUG_LOG:
        return
    try:
        with open(_DEBUG_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{time.time():.3f} pid={os.getpid()} {message}\n")
    except Exception:
        pass


def generate_fingerprint(seed_str: str = "", browser_name: str = "chrome") -> dict:
    raw_seed = seed_str or secrets.token_hex(16)
    digest = hashlib.sha256(raw_seed.encode()).hexdigest()
    rng = random.Random(digest)

    brand, model, android_ver, build_id, w, h, dpr, ram, cores, gpu_vendor, gpu_renderer = rng.choice(MOBILE_DEVICES)
    chrome_ver = rng.choice(CHROME_VERSIONS)
    chrome_major = chrome_ver.split(".")[0]
    locale, tz = rng.choice(LOCALES)

    fp_id = digest[:8].upper()
    canvas_noise = [rng.randint(-2, 2) for _ in range(4)]
    audio_noise = rng.uniform(1e-7, 9e-6)
    battery_level = round(rng.uniform(0.28, 0.96), 2)
    charging = rng.choice([True, False])
    downlink = round(rng.uniform(6.5, 45.0), 1)
    rtt = rng.choice([50, 75, 100, 125, 150])

    b_key = (browser_name or "chrome").strip().lower()
    if b_key == "firefox":
        ff_ver = rng.choice(["131.0", "132.0", "133.0", "134.0"])
        ua = f"Mozilla/5.0 (Android {android_ver}; Mobile; rv:{ff_ver}) Gecko/{ff_ver} Firefox/{ff_ver}"
        b_label = f"Firefox {ff_ver}"
    elif b_key == "edge":
        ua = (
            f"Mozilla/5.0 (Linux; Android {android_ver}; {model} Build/{build_id}) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_ver} Mobile Safari/537.36 EdgA/{chrome_ver}"
        )
        b_label = f"Edge {chrome_major}"
    elif b_key == "brave":
        ua = (
            f"Mozilla/5.0 (Linux; Android {android_ver}; {model} Build/{build_id}) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_ver} Mobile Safari/537.36"
        )
        b_label = f"Brave {chrome_major}"
    elif b_key == "opera":
        op_ver = rng.choice(["84.0.4437.81", "85.0.4480.93", "86.0.4530.102"])
        ua = (
            f"Mozilla/5.0 (Linux; Android {android_ver}; {model} Build/{build_id}) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_ver} Mobile Safari/537.36 OPR/{op_ver}"
        )
        b_label = f"Opera {op_ver.split('.')[0]}"
    else:
        b_key = "chrome"
        ua = (
            f"Mozilla/5.0 (Linux; Android {android_ver}; {model} Build/{build_id}) "
            f"AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_ver} Mobile Safari/537.36"
        )
        b_label = f"Chrome {chrome_major}"

    return {
        "fp_id": fp_id,
        "browser": b_key,
        "browser_label": b_label,
        "brand": brand,
        "model": model,
        "android_ver": android_ver,
        "chrome_major": chrome_major,
        "ua": ua,
        "width": w,
        "height": h,
        "dpr": dpr,
        "ram": ram,
        "cores": cores,
        "gpu_vendor": gpu_vendor,
        "gpu_renderer": gpu_renderer,
        "locale": locale,
        "timezone": tz,
        "canvas_noise": canvas_noise,
        "audio_noise": audio_noise,
        "battery_level": battery_level,
        "charging": charging,
        "downlink": downlink,
        "rtt": rtt,
    }


def build_stealth_init_script(fp: dict) -> str:
    return "\n(() => {\n  const FP = " + json.dumps(fp) + _STEALTH_TAIL


def parse_proxy(proxy_str: str) -> dict | None:
    if not proxy_str or not proxy_str.strip():
        return None
    p = proxy_str.strip()

    sess_id = secrets.token_hex(6)
    p = (
        p.replace("{session}", sess_id)
        .replace("{rand}", sess_id)
        .replace("{SESSION}", sess_id)
        .replace("{RAND}", sess_id)
    )

    scheme = "http"
    if "://" in p:
        scheme, rest = p.split("://", 1)
        scheme = scheme.lower()
    else:
        rest = p

    username = None
    password = None
    host = None
    port = None

    if "@" in rest:
        auth, hp = rest.rsplit("@", 1)
        if ":" in auth:
            username, password = auth.split(":", 1)
        if ":" in hp:
            host, port = hp.rsplit(":", 1)
    else:
        parts = rest.split(":")
        if len(parts) == 4:
            host, port, username, password = parts
        elif len(parts) == 2:
            host, port = parts
        elif len(parts) == 3:
            host, port, username = parts

    if not host or not port:
        return None

    cfg = {"server": f"{scheme}://{host}:{port}"}
    if username:
        cfg["username"] = username
    if password:
        cfg["password"] = password
    return cfg


def detect_proxy_geo(proxy_cfg: dict | None) -> dict | None:
    if not proxy_cfg:
        return None
    try:
        import urllib.request

        server = proxy_cfg["server"]
        if proxy_cfg.get("username"):
            parsed = urlparse(server)
            auth_url = (
                f"{parsed.scheme}://{proxy_cfg['username']}:{proxy_cfg.get('password', '')}"
                f"@{parsed.hostname}:{parsed.port}"
            )
        else:
            auth_url = server

        if auth_url.startswith("http://") or auth_url.startswith("https://"):
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": auth_url, "https": auth_url})
            )
            with opener.open(
                "http://ip-api.com/json/?fields=status,query,countryCode,timezone", timeout=4
            ) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
            if data.get("status") == "success":
                return {
                    "ip": data.get("query", ""),
                    "cc": data.get("countryCode", ""),
                    "tz": data.get("timezone", ""),
                }
    except Exception:
        return None
    return None


def emit(kind: str, **kwargs) -> None:
    payload = {"type": kind, **kwargs}
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _playwright_browser_dirs() -> list[str]:
    dirs: list[str] = []
    env_dir = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if env_dir and env_dir != "0":
        dirs.append(os.path.expanduser(env_dir))
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        dirs.append(os.path.join(home, "Library", "Caches", "ms-playwright"))
    elif os.name == "posix":
        xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
        dirs.append(os.path.join(os.path.expanduser(xdg) if xdg else os.path.join(home, ".cache"), "ms-playwright"))
    else:
        local = os.environ.get("LOCALAPPDATA", "").strip()
        if local:
            dirs.append(os.path.join(local, "ms-playwright"))
    seen: list[str] = []
    for d in dirs:
        if d and d not in seen:
            seen.append(d)
    return seen


def _find_playwright_browser(headless: bool) -> str | None:
    """Locate an installed Playwright Chromium binary directly.

    Playwright's Python package pins a specific browser revision.  When the
    cache contains a different revision (common when several Playwright
    versions share a machine, or after ``playwright install`` was run by a
    newer CLI), the default launch fails even though a usable browser is
    present.  Passing ``executable_path`` sidesteps the revision check.
    """
    import glob

    shell_patterns: list[str] = []
    full_patterns: list[str] = []
    for root in _playwright_browser_dirs():
        shell_patterns += [
            os.path.join(root, "chromium_headless_shell-*", "chrome-headless-shell-*", "chrome-headless-shell"),
            os.path.join(root, "chromium_headless_shell-*", "chrome-headless-shell-*", "headless_shell"),
            os.path.join(root, "chromium_headless_shell-*", "chrome-linux", "headless_shell"),
        ]
        full_patterns += [
            os.path.join(root, "chromium-*", "chrome-mac", "Chromium.app", "Contents", "MacOS", "Chromium"),
            os.path.join(root, "chromium-*", "chrome-mac-*", "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing"),
            os.path.join(root, "chromium-*", "chrome-linux", "chrome"),
            os.path.join(root, "chromium-*", "chrome-linux*", "chrome"),
            os.path.join(root, "chromium-*", "chrome-win", "chrome.exe"),
        ]

    def _pick(patterns: list[str]) -> str | None:
        for pattern in patterns:
            matches = sorted(glob.glob(pattern), reverse=True)
            for candidate in matches:
                if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                    return candidate
        return None

    if headless:
        return _pick(shell_patterns) or _pick(full_patterns)
    return _pick(full_patterns) or _pick(shell_patterns)


def _launch_browser(p, headless: bool, proxy_cfg: dict | None, launch_args: list[str]):
    """Launch Chromium, preferring Google Chrome but falling back gracefully.

    The original Windows build always used ``channel="chrome"``.  On Linux (and
    some macOS setups) Google Chrome may not be installed, so fall back to
    Playwright's bundled Chromium instead of failing the job outright.  If the
    default bundled launch fails because of a Playwright browser revision
    mismatch, an installed browser binary is located and used directly.
    """
    kwargs = {"headless": headless, "proxy": proxy_cfg, "args": launch_args}
    channel = os.environ.get("MITY_CHROME_CHANNEL", "chrome").strip()
    errors: list[str] = []
    if channel:
        try:
            browser = p.chromium.launch(channel=channel, **kwargs)
            _dbg(f"launched channel={channel} version={browser.version}")
            return browser
        except Exception as first_err:  # noqa: BLE001 - missing system Chrome
            errors.append(f"Chrome channel error: {first_err}")
            _dbg(f"launch channel={channel} failed: {first_err}")
    try:
        browser = p.chromium.launch(**kwargs)
        _dbg(f"launched bundled default version={browser.version}")
        return browser
    except Exception as second_err:  # noqa: BLE001
        errors.append(f"bundled Chromium error: {second_err}")
        _dbg(f"launch bundled default failed: {second_err}")
    exe = _find_playwright_browser(headless)
    if exe:
        try:
            browser = p.chromium.launch(executable_path=exe, **kwargs)
            _dbg(f"launched executable_path={exe} version={browser.version}")
            return browser
        except Exception as third_err:  # noqa: BLE001
            errors.append(f"executable_path error: {third_err}")
            _dbg(f"launch executable_path={exe} failed: {third_err}")
    raise RuntimeError("Browser launch failed. " + "; ".join(errors))


def run_flow(
    url: str,
    proxy: str,
    ua: str,
    mobile: bool,
    timeout_sec: int,
    headless: bool,
    max_pages: int,
    seed: str,
    browser_name: str,
    referer: str,
) -> int:
    start_ts = time.time()
    if not url.startswith("http://") and not url.startswith("https://"):
        url = "https://" + url

    fp = generate_fingerprint(seed, browser_name)
    initial_host = (urlparse(url).hostname or "").lower()
    proxy_cfg = parse_proxy(proxy)
    geo = detect_proxy_geo(proxy_cfg)
    if geo:
        if geo.get("tz"):
            fp["timezone"] = geo["tz"]
        if geo.get("cc") and geo["cc"] != "IN":
            fp["locale"] = f"en-{geo['cc']}" if geo["cc"] in ("US", "GB", "CA", "AU") else "en-US"
    ip_tag = (
        f"IP:{geo['ip']}({geo['cc']})"
        if (geo and geo.get("ip"))
        else ("Proxy:Active" if proxy_cfg else "Direct")
    )

    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--no-sandbox",
    ]

    watchdog: threading.Timer | None = None
    try:
        with sync_playwright() as p:
            browser = None
            context = None
            page = None
            try:
                browser = _launch_browser(p, headless, proxy_cfg, launch_args)

                ctx_kwargs = {
                    "user_agent": fp["ua"],
                    "viewport": {"width": fp["width"], "height": fp["height"]},
                    "device_scale_factor": fp["dpr"],
                    "is_mobile": True,
                    "has_touch": True,
                    "locale": fp["locale"],
                    "timezone_id": fp["timezone"],
                    "ignore_https_errors": True,
                }
                context = browser.new_context(**ctx_kwargs)
                context.add_init_script(build_stealth_init_script(fp))
                page = context.new_page()
                page.set_default_timeout(min(timeout_sec * 1000, 45000))

                ref_tag = urlparse(referer).hostname if referer else "direct"
                emit(
                    "step",
                    step=0,
                    message=(
                        f"Opening {url} | FP#{fp['fp_id']} | {ip_tag} | "
                        f"{fp['brand']} {fp['model']} ({fp['browser_label']}) | Ref:{ref_tag}"
                    ),
                )

                goto_kwargs = {"wait_until": "domcontentloaded", "timeout": 35000}
                if referer:
                    goto_kwargs["referer"] = referer
                page.goto(url, **goto_kwargs)

                def human_mobile_scroll(p, r):
                    try:
                        for _ in range(r.randint(2, 4)):
                            dy = r.randint(140, 420)
                            p.evaluate(f"window.scrollBy({{top:{dy},behavior:'smooth'}})")
                            time.sleep(r.uniform(0.6, 1.4))
                        if r.random() < 0.45:
                            p.evaluate(f"window.scrollBy({{top:-{r.randint(80, 200)},behavior:'smooth'}})")
                    except Exception:
                        return None

                def _on_popup(new_page):
                    try:
                        new_host = (urlparse(new_page.url).hostname or "").lower()
                        if not new_host or new_host != initial_host:
                            new_page.close()
                    except Exception:
                        return None

                context.on("page", _on_popup)

                for step_idx in range(1, max_pages + 1):
                    if time.time() - start_ts > timeout_sec:
                        raise TimeoutError(f"Global timeout ({timeout_sec}s) exceeded")

                    page.wait_for_timeout(1500)
                    cur_url = page.url
                    cur_host = (urlparse(cur_url).hostname or "").lower()

                    body_text = ""
                    try:
                        body_text = page.inner_text("body")[:1200]
                    except Exception:
                        pass

                    m_art = re.search(r"Article\s+(\d+)\s+of\s+(\d+)", body_text, re.I)
                    step_label = (
                        f"Page {m_art.group(1)}/{m_art.group(2)}" if m_art else f"Page {step_idx}"
                    )
                    emit(
                        "step",
                        step=step_idx,
                        message=f"{step_label}: Waiting for timer / Verify button on {cur_host}...",
                    )
                    human_mobile_scroll(page, random.Random())

                    btn_text = None
                    deadline = time.time() + min(45, max(25, timeout_sec - (time.time() - start_ts)))
                    while time.time() < deadline:
                        res = page.evaluate(_FIND_AND_CLICK_JS, False)
                        if res and res.get("found"):
                            btn_text = res["text"]
                            break
                        new_host = (urlparse(page.url).hostname or "").lower()
                        if (
                            new_host
                            and new_host != initial_host
                            and "/continue/" not in page.url
                            and "gp" not in new_host
                        ):
                            break
                        time.sleep(0.5)

                    new_host = (urlparse(page.url).hostname or "").lower()
                    if not btn_text and new_host and new_host != initial_host and "/continue/" not in page.url:
                        break
                    if not btn_text:
                        raise TimeoutError(
                            f"Verify/Continue button did not appear on {step_label} ({page.url})"
                        )

                    emit("step", step=step_idx, message=f"{step_label}: Clicking '{btn_text}'")
                    prev_url = page.url

                    click_res = page.evaluate(_FIND_AND_CLICK_JS, True)
                    clicked = click_res.get("text") if click_res and click_res.get("found") else None
                    if not clicked:
                        raise RuntimeError(f"Failed to click button on {step_label}")

                    nav_deadline = time.time() + 12
                    while time.time() < nav_deadline:
                        if page.url != prev_url:
                            break
                        time.sleep(0.35)
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=15000)
                    except PwTimeout:
                        pass

                    after_host = (urlparse(page.url).hostname or "").lower()
                    if re.search(r"final\s*link", clicked, re.I) or (
                        after_host and after_host != initial_host and "/continue/" not in page.url
                    ):
                        page.wait_for_timeout(1000)
                        break

                final_url = page.url
                try:
                    final_title = page.title()
                except Exception:
                    final_title = ""

                elapsed_ms = int((time.time() - start_ts) * 1000)
                _dbg("emitting result ok")
                emit(
                    "result",
                    ok=True,
                    destination=final_url,
                    title=final_title,
                    fp_id=fp["fp_id"],
                    ip_tag=ip_tag,
                    browser=fp["browser_label"],
                    referer=ref_tag,
                    device=f"{fp['brand']} {fp['model']}",
                    latency_ms=elapsed_ms,
                )
                _dbg("result emitted ok; entering cleanup")
                watchdog = _arm_exit_watchdog(0)
                return 0
            except Exception as e:
                elapsed_ms = int((time.time() - start_ts) * 1000)
                err_msg = str(e)
                if any(
                    k in err_msg
                    for k in (
                        "ERR_PROXY_",
                        "ERR_TUNNEL_",
                        "ERR_HTTP_RESPONSE_CODE_FAILURE",
                        "ERR_NO_SUPPORTED_PROXIES",
                    )
                ):
                    err_msg = (
                        f"Proxy Dead/Blocked/Auth Failed "
                        f"({proxy_cfg['server'] if proxy_cfg else 'none'}): {err_msg}"
                    )
                _dbg(f"emitting result err: {err_msg[:120]}")
                emit(
                    "result",
                    ok=False,
                    error=err_msg,
                    destination=page.url if page else url,
                    fp_id=fp["fp_id"],
                    latency_ms=elapsed_ms,
                )
                _dbg("result emitted err; entering cleanup")
                watchdog = _arm_exit_watchdog(1)
                return 1
            finally:
                try:
                    if context:
                        _dbg("cleanup: context.close() start")
                        context.close()
                        _dbg("cleanup: context.close() done")
                    if browser:
                        _dbg("cleanup: browser.close() start")
                        browser.close()
                        _dbg("cleanup: browser.close() done")
                except Exception as close_err:
                    _dbg(f"cleanup: close error: {close_err}")
    except Exception as e:  # Playwright itself failed to start/close
        if watchdog is not None:
            watchdog.cancel()
        _dbg(f"outer exception: {e}; emitting result err")
        emit(
            "result",
            ok=False,
            error=str(e),
            destination=url,
            fp_id=fp["fp_id"],
            latency_ms=int((time.time() - start_ts) * 1000),
        )
        _dbg("outer result emitted err")
        watchdog = _arm_exit_watchdog(1)
        return 1
    finally:
        if watchdog is not None:
            watchdog.cancel()
        _dbg("run_flow exiting")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--proxy", default="")
    ap.add_argument("--ua", default="")
    ap.add_argument("--mobile", action="store_true", default=True)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--max-pages", type=int, default=5)
    ap.add_argument("--seed", default="")
    ap.add_argument("--browser", default="chrome")
    ap.add_argument("--referer", default="")
    args = ap.parse_args()
    sys.exit(
        run_flow(
            args.url,
            args.proxy,
            args.ua,
            True,
            args.timeout,
            not args.headed,
            args.max_pages,
            args.seed,
            args.browser,
            args.referer,
        )
    )
