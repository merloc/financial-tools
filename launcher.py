"""Start the local workbench and open it in the default browser."""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from local_server import LocalHTTPServer, save_port, saved_port
from audit_core.extraction.tesseract_setup import ProvisionError, ensure_tesseract

ROOT = Path(__file__).resolve().parent
REQUIRED = ("fitz", "docx", "openpyxl")
try:
    APP_VERSION = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
except OSError:
    APP_VERSION = "development"


def ensure_dependencies():
    missing = [module for module in REQUIRED if importlib.util.find_spec(module) is None]
    if not missing:
        return
    print("Installing required Python packages...", flush=True)
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")],
        check=True,
    )
    missing = [module for module in REQUIRED if importlib.util.find_spec(module) is None]
    if missing:
        raise RuntimeError("Packages still missing after installation: " + ", ".join(missing))


def ensure_ocr_runtime():
    """Prepare OCR once, but keep text-only PDF processing available on failure."""
    try:
        result = ensure_tesseract(progress=lambda message: print(message, flush=True))
        if result.get("status") == "ready":
            print("OCR runtime is ready.", flush=True)
        return result
    except (ProvisionError, OSError, urllib.error.URLError) as exc:
        print("OCR runtime is unavailable; text PDF workflows remain available: " + str(exc), flush=True)
        return {"status": "unavailable", "error": str(exc)}


def existing_workbench(port, expected_version=None):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
            data = json.load(response)
            matches = data.get("application") == "annual-check-workbench" and data.get("status") == "ready"
            return matches and (expected_version is None or data.get("version") == expected_version)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="Run the server without opening a browser")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        raise RuntimeError("Python 3.11 or newer is required")
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")

    running_port = saved_port(APP_VERSION)
    if running_port and existing_workbench(running_port, APP_VERSION):
        url = f"http://127.0.0.1:{running_port}"
        print("Workbench is already running: " + url, flush=True)
        if not args.no_browser:
            webbrowser.open_new_tab(url)
        return

    if args.port and existing_workbench(args.port, APP_VERSION):
        url = f"http://127.0.0.1:{args.port}"
        print("Workbench is already running: " + url, flush=True)
        if not args.no_browser:
            webbrowser.open_new_tab(url)
        return

    ensure_dependencies()
    ensure_ocr_runtime()
    from app import DATA, Handler

    DATA.mkdir(parents=True, exist_ok=True)
    try:
        server = LocalHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        server = LocalHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_address[1]}"
    save_port(APP_VERSION, server.server_address[1])
    print("Workbench is ready: " + url, flush=True)
    print("Close this window to stop the server.", flush=True)
    if not args.no_browser:
        webbrowser.open_new_tab(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
        print("Startup failed: " + str(exc), file=sys.stderr, flush=True)
        raise SystemExit(1)
