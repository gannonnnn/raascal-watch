"""Open a known local RaaScal server only after its requested page is ready."""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

from . import __version__

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def server_state(port: int, path: str) -> str:
    """Return free, ready, or occupied without changing an existing process."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            pass
    except OSError:
        return "free"
    base = f"http://127.0.0.1:{port}"
    try:
        with _OPENER.open(base + "/health/live", timeout=2) as response:
            health = json.loads(response.read(65536))
        if not isinstance(health, dict) or any(
            health.get(key) != value
            for key, value in {
                "application": "raascal-watch", "status": "ok", "version": __version__
            }.items()
        ):
            return "occupied"
        with _OPENER.open(base + path.split("#", 1)[0], timeout=3) as response:
            return "ready" if response.status == 200 else "occupied"
    except (OSError, ValueError, urllib.error.URLError):
        return "occupied"


def open_page(port: int, path: str) -> None:
    url = f"http://127.0.0.1:{port}{path}"
    print(f"RaaScal Watch {__version__} is ready: {url}", flush=True)
    if os.environ.get("RAASCAL_OPEN_BROWSER", "true").lower() in {"0", "false", "no"}:
        return
    if sys.platform == "darwin":
        subprocess.run(["open", url], check=False)
    else:
        print("Open the URL above in your browser.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "wait"))
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--path", choices=("/", "/presentation#slide=1", "/incident-replay"), default="/"
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.mode == "check":
        state = server_state(args.port, args.path)
        if state == "free":
            return 3
        if state == "ready":
            print("Using the running RaaScal Watch server.")
            open_page(args.port, args.path)
            return 0
        print(f"Port {args.port} is already in use by an older or different server.")
        print("If it is your earlier RaaScal Watch window, press Control-C there,")
        print("then run this launcher again. No running process was stopped.")
        return 1
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if server_state(args.port, args.path) == "ready":
            open_page(args.port, args.path)
            return 0
        time.sleep(0.25)
    print("The page did not become ready. Check the server messages in this window.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
