"""Windows desktop entry point for the bundled local web workbench."""
from __future__ import annotations

import argparse
import threading
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from app import APP_VERSION, DATA, Handler
from launcher import existing_workbench
from audit_core.extraction.tesseract_setup import (
    ProvisionError,
    ensure_tesseract,
    find_executable,
)
from local_server import LocalHTTPServer, save_port, saved_port


class DesktopApp:
    def __init__(self, preferred_port, open_browser):
        self.root = tk.Tk()
        self.root.title("年报勾稽工作台")
        self.root.geometry("440x190")
        self.root.resizable(False, False)
        self.root.configure(background="#f4f6f5")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.server = None
        self.url = None
        self.preferred_port = preferred_port
        self.open_on_start = open_browser
        self.ocr_warning = ""

        frame = ttk.Frame(self.root, padding=24)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="年报勾稽工作台", font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
        self.status = tk.StringVar(value="正在启动本地服务...")
        ttk.Label(frame, textvariable=self.status, font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(18, 16))
        buttons = ttk.Frame(frame)
        buttons.pack(anchor="w")
        self.open_button = ttk.Button(buttons, text="打开网页", command=self.open_page, state="disabled")
        self.open_button.pack(side="left")
        ttk.Button(buttons, text="退出工具", command=self.close).pack(side="left", padx=(12, 0))
        self.root.after(100, self.start)

    def start(self):
        running_port = saved_port(APP_VERSION)
        if running_port and existing_workbench(running_port, APP_VERSION):
            self.url = f"http://127.0.0.1:{running_port}"
            self.status.set("已连接运行中的服务：" + self.url)
            self.finish_startup()
        elif self.preferred_port and existing_workbench(self.preferred_port, APP_VERSION):
            self.url = f"http://127.0.0.1:{self.preferred_port}"
            self.status.set("已连接运行中的服务：" + self.url)
            self.finish_startup()
        elif find_executable():
            self.ocr_warning = ""
            self.start_server()
        else:
            self.status.set("正在检查本地 OCR 组件...")
            confirmed = messagebox.askyesno(
                "年报勾稽工作台 - OCR 组件",
                "未检测到 Tesseract OCR 组件。\n\n"
                "是否现在下载并安装到当前用户的本地工具目录？\n"
                "安装需要联网，不需要管理员权限；拒绝后仍可正常处理文本型 PDF 和 DOCX，"
                "但扫描版 PDF 的 OCR 将不可用。",
                parent=self.root,
            )
            if not confirmed:
                self.ocr_warning = "OCR组件未安装"
                self.start_server()
            else:
                self.status.set("正在准备本地 OCR 组件...")
                threading.Thread(target=self.prepare_runtime, daemon=True).start()

    def update_status(self, message):
        self.root.after(0, self.status.set, message)

    def prepare_runtime(self):
        self.ocr_warning = ""
        try:
            result = ensure_tesseract(progress=self.update_status)
            if result.get("status") != "ready":
                self.ocr_warning = "OCR组件不可用"
        except (ProvisionError, OSError) as exc:
            self.ocr_warning = "OCR组件不可用：" + str(exc)
        self.root.after(0, self.start_server)

    def start_server(self):
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            try:
                self.server = LocalHTTPServer(("127.0.0.1", self.preferred_port), Handler)
            except OSError:
                self.server = LocalHTTPServer(("127.0.0.1", 0), Handler)
            self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
            save_port(APP_VERSION, self.server.server_address[1])
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
            suffix = f"（{self.ocr_warning}）" if self.ocr_warning else ""
            self.status.set("服务已启动：" + self.url + suffix)
            self.finish_startup()
        except OSError as exc:
            self.status.set("启动失败：" + str(exc))

    def finish_startup(self):
        self.open_button.configure(state="normal")
        if self.open_on_start:
            self.open_page()

    def open_page(self):
        if self.url:
            webbrowser.open_new_tab(self.url)

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.root.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    DesktopApp(args.port, not args.no_browser).root.mainloop()
