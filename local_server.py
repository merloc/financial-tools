"""HTTP server that refuses to share a local port with another version."""
from __future__ import annotations

import socket
import json
import os
import re
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "AnnualCheckWorkbench") if getattr(sys, "frozen", False) else ROOT / "产出" / "annual_check_data"


def service_record(version, data_dir=None):
    safe_version = re.sub(r"[^A-Za-z0-9._-]", "_", version)
    return (data_dir or DATA) / f"service-{safe_version}.json"


def saved_port(version, data_dir=None):
    try:
        record = json.loads(service_record(version, data_dir).read_text(encoding="utf-8"))
        port = int(record["port"])
        return port if 0 < port < 65536 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_port(version, port, data_dir=None):
    directory = data_dir or DATA
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = service_record(version, directory)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"version": version, "port": port}), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        pass


class LocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()
