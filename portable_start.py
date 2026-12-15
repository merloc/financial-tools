"""Portable Windows launcher with an explicit OCR installation prompt."""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "runtime"
SITE_PACKAGES = RUNTIME / "Lib" / "site-packages"

for path in (str(ROOT), str(SITE_PACKAGES)):
    if path not in sys.path:
        sys.path.insert(0, path)

if os.name == "nt":
    for path in (
        RUNTIME,
        SITE_PACKAGES,
        SITE_PACKAGES / "pymupdf",
        SITE_PACKAGES / "fitz",
        SITE_PACKAGES / "lxml",
    ):
        if path.is_dir() and hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(path))

os.chdir(ROOT)
os.environ.setdefault("PYTHONUTF8", "1")


def _message_box(message: str, title: str) -> bool:
    if os.name == "nt":
        try:
            flags = 0x00000004 | 0x00000040
            return ctypes.windll.user32.MessageBoxW(0, message, title, flags) == 6
        except (AttributeError, OSError):
            pass
    if sys.stdin and sys.stdin.isatty():
        answer = input(f"{message}\n输入 Y 确认，其他键跳过：").strip().lower()
        return answer in {"y", "yes"}
    return False


def prepare_ocr() -> dict:
    from audit_core.extraction.tesseract_setup import (
        REQUIRED_LANGUAGES,
        ProvisionError,
        ensure_tesseract,
        probe_runtime,
    )

    executable, data_dir, languages = probe_runtime()
    if (
        executable
        and data_dir
        and set(REQUIRED_LANGUAGES).issubset(languages)
    ):
        print("OCR runtime is ready.", flush=True)
        return {"status": "ready", "source": "existing"}

    confirmed = _message_box(
        "未检测到完整的中英文 Tesseract OCR 组件。\n\n"
        "是否现在下载并安装到当前用户的本地工具目录？\n"
        "安装需要联网，不需要管理员权限；拒绝后仍可正常处理文本型 PDF 和 DOCX，"
        "但扫描版 PDF 的 OCR 将不可用。",
        "年报勾稽工作台 - OCR 组件",
    )
    if not confirmed:
        print(
            "OCR installation skipped. Text PDF and DOCX workflows remain available.",
            flush=True,
        )
        return {"status": "skipped", "source": "user"}

    previous = os.environ.get("ANNUAL_CHECK_OCR_AUTO_INSTALL")
    os.environ["ANNUAL_CHECK_OCR_AUTO_INSTALL"] = "1"
    try:
        result = ensure_tesseract(progress=lambda message: print(message, flush=True))
        print("OCR runtime is ready.", flush=True)
        return result
    except (ProvisionError, OSError, urllib.error.URLError) as exc:
        print(
            "OCR runtime is unavailable; text PDF and DOCX workflows remain available: "
            + str(exc),
            flush=True,
        )
        return {"status": "unavailable", "error": str(exc)}
    finally:
        if previous is None:
            os.environ.pop("ANNUAL_CHECK_OCR_AUTO_INSTALL", None)
        else:
            os.environ["ANNUAL_CHECK_OCR_AUTO_INSTALL"] = previous


def existing_workbench(port: int, expected_version: str) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/health", timeout=1,
        ) as response:
            data = json.load(response)
        return (
            data.get("application") == "annual-check-workbench"
            and data.get("status") == "ready"
            and data.get("version") == expected_version
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def main() -> int:
    if sys.version_info < (3, 11):
        raise RuntimeError("Python 3.11 or newer is required")

    os.environ["ANNUAL_CHECK_OCR_AUTO_INSTALL"] = "0"
    from app import APP_VERSION, DATA, Handler
    from local_server import LocalHTTPServer, save_port, saved_port

    saved = saved_port(APP_VERSION)
    if saved and existing_workbench(saved, APP_VERSION):
        url = f"http://127.0.0.1:{saved}"
        print("Workbench is already running: " + url, flush=True)
        webbrowser.open_new_tab(url)
        return 0
    if existing_workbench(8765, APP_VERSION):
        url = "http://127.0.0.1:8765"
        print("Workbench is already running: " + url, flush=True)
        webbrowser.open_new_tab(url)
        return 0

    prepare_ocr()
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        server = LocalHTTPServer(("127.0.0.1", 8765), Handler)
    except OSError:
        server = LocalHTTPServer(("127.0.0.1", 0), Handler)

    port = int(server.server_address[1])
    url = f"http://127.0.0.1:{port}"
    save_port(APP_VERSION, port)
    print("Workbench is ready: " + url, flush=True)
    print("Close this window to stop the local workbench.", flush=True)
    threading.Timer(0.8, lambda: webbrowser.open_new_tab(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
