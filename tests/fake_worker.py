#!/usr/bin/env python3
"""Deterministic stand-in for worker.py used by backend tests.

Behaviour is controlled through environment variables:
  FAKE_WORKER_LOG   append a JSON line with parsed args for each invocation
  FAKE_STATE_DIR    directory used to track per-(url,browser,proxy) attempts
  FAKE_OUTCOMES     JSON map url -> list of outcomes ("ok" | "fail" | "hang" | "crash")
  FAKE_SLEEP_MS     delay before emitting the result (lets tests observe in-flight state)
  FAKE_LATENCY_MS   latency_ms reported in the result (default 1234)
  FAKE_HANG_AFTER_RESULT_MS
                    sleep this long after emitting the result (simulates a stalled
                    Playwright/Chrome cleanup in the real worker)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time


def emit(kind: str, **kwargs) -> None:
    print(json.dumps({"type": kind, **kwargs}, ensure_ascii=False), flush=True)


def main() -> int:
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
    args, _ = ap.parse_known_args()

    log_path = os.environ.get("FAKE_WORKER_LOG")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "url": args.url,
                        "proxy": args.proxy,
                        "browser": args.browser,
                        "referer": args.referer,
                        "seed": args.seed,
                        "timeout": args.timeout,
                        "headed": args.headed,
                        "mobile": args.mobile,
                    }
                )
                + "\n"
            )

    outcomes = json.loads(os.environ.get("FAKE_OUTCOMES", "{}"))
    seq = outcomes.get(args.url, ["ok"])
    attempt = 0
    state_dir = os.environ.get("FAKE_STATE_DIR")
    if state_dir:
        os.makedirs(state_dir, exist_ok=True)
        key = hashlib.sha1(
            f"{args.url}|{args.browser}|{args.proxy}".encode()
        ).hexdigest()[:16]
        counter_path = os.path.join(state_dir, key)
        if os.path.exists(counter_path):
            try:
                attempt = int(open(counter_path, encoding="utf-8").read() or 0)
            except ValueError:
                attempt = 0
        with open(counter_path, "w", encoding="utf-8") as fh:
            fh.write(str(attempt + 1))
    outcome = seq[min(attempt, len(seq) - 1)]

    emit("step", step=0, message=f"Opening {args.url}")
    if outcome == "hang":
        time.sleep(60)
        return 1
    if outcome == "crash":
        print("worker exploded", file=sys.stderr, flush=True)
        return 3

    sleep_ms = int(os.environ.get("FAKE_SLEEP_MS", "0") or 0)
    if sleep_ms > 0:
        time.sleep(sleep_ms / 1000.0)

    latency = int(os.environ.get("FAKE_LATENCY_MS", "1234"))
    hang_after_ms = int(os.environ.get("FAKE_HANG_AFTER_RESULT_MS", "0") or 0)
    if outcome == "ok":
        emit("step", step=1, message="Page 1/1: Clicking 'Get Final Link'")
        emit(
            "result",
            ok=True,
            destination=args.url.rstrip("/") + "/final",
            title="Final Destination",
            fp_id="ABCD1234",
            ip_tag="Proxy:Active" if args.proxy else "Direct",
            browser="Chrome 130",
            referer="direct",
            device="Samsung SM-S928B",
            latency_ms=latency,
        )
        if hang_after_ms > 0:
            time.sleep(hang_after_ms / 1000.0)
        return 0
    emit(
        "result",
        ok=False,
        error=f"simulated {outcome}",
        destination=args.url,
        fp_id="ABCD1234",
        latency_ms=latency,
    )
    if hang_after_ms > 0:
        time.sleep(hang_after_ms / 1000.0)
    return 1


if __name__ == "__main__":
    sys.exit(main())
