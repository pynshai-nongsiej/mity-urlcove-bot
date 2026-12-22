"""Entry point for ``python -m urlcove`` / the ``mity-urlcove`` command."""

from __future__ import annotations

import argparse
import threading
import time
from typing import Sequence

from .desktop import APP_TITLE, DEFAULT_HEIGHT, DEFAULT_WIDTH, launch_app_window
from .server import AppServer, make_server


def _wait_forever() -> None:
    while True:
        time.sleep(0.4)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mity-urlcove",
        description=f"{APP_TITLE} — cross-platform engine (macOS / Linux)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=0, help="bind port (default: random free port)")
    parser.add_argument(
        "--no-window",
        action="store_true",
        help="run the local HTTP server only without opening a window",
    )
    parser.add_argument(
        "--window",
        choices=("auto", "chrome", "webview", "browser", "none"),
        default="auto",
        help="how to present the UI (default: auto -> Chrome app window, pywebview, browser)",
    )
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    args = parser.parse_args(argv)

    app = AppServer()
    server = make_server(app, args.host, args.port)
    host, port = server.server_address[0], server.server_address[1]
    url = f"http://{host}:{port}/"
    window_mode = "none" if args.no_window else args.window

    print(f"{APP_TITLE} — {url}", flush=True)
    print(f"URL={url}", flush=True)

    if window_mode == "none":
        try:
            server.serve_forever(poll_interval=0.2)
        except KeyboardInterrupt:
            pass
        finally:
            app.cancel_current_batch()
            server.server_close()
        return 0

    server_thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True
    )
    server_thread.start()
    try:
        handle = launch_app_window(
            url, app._data_dir, width=args.width, height=args.height, mode=window_mode
        )
        if hasattr(handle, "wait"):
            handle.wait()
        elif handle is None:
            _wait_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.cancel_current_batch()
        try:
            server.shutdown()
        except Exception:
            pass
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
