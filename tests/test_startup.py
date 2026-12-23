import json
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen

import app
import launcher


class StartupTests(unittest.TestCase):
    def test_source_package_manifest_covers_current_layout(self):
        script = (app.ROOT / "打包客户源码.ps1").read_text(encoding="utf-8-sig")
        for required in (
            '"overview.md"', '"report_profiles.py"',
            '"application" = "*.py"',
            '"presentation" = "*.py"', '"web" = "*.html"',
        ):
            self.assertIn(required, script)
        for removed in (
            'analysis_engine.py', 'report_adapters.py', 'note_reconciliation.py',
            'report_adapter_rules.json',
        ):
            self.assertNotIn(removed, script)

    def test_version_file_and_imported_version_have_no_bom(self):
        raw = (app.ROOT / "VERSION").read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        expected = raw.decode("utf-8").strip()
        self.assertRegex(expected, r"^\d+\.\d+\.\d+$")
        self.assertEqual(expected, app.APP_VERSION)
        self.assertEqual(expected, launcher.APP_VERSION)
        self.assertNotIn("\ufeff", app.APP_VERSION)
        self.assertNotIn("\ufeff", launcher.APP_VERSION)

    def test_versioned_service_record_has_clean_filename(self):
        with tempfile.TemporaryDirectory() as directory:
            app.save_port(app.APP_VERSION, 8801, Path(directory))
            self.assertTrue((Path(directory) / f"service-{app.APP_VERSION}.json").is_file())

    def test_existing_workbench_requires_matching_version(self):
        server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            port = server.server_address[1]
            self.assertTrue(app.existing_workbench(port, app.APP_VERSION))
            self.assertFalse(app.existing_workbench(port, "0.0.0"))
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    def test_occupied_port_falls_back_to_a_free_port(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        occupied = listener.getsockname()[1]
        try:
            with patch.object(app, "existing_workbench", return_value=False):
                server, actual, state = app.create_local_server(occupied)
            self.assertEqual("fallback", state)
            self.assertNotEqual(occupied, actual)
            self.assertGreater(actual, 0)
            server.server_close()
        finally:
            listener.close()

    def test_matching_running_service_is_reused_without_binding(self):
        with patch.object(app, "existing_workbench", return_value=True):
            server, port, state = app.create_local_server(4321)
        self.assertIsNone(server)
        self.assertEqual(4321, port)
        self.assertEqual("already_running", state)

    def test_direct_app_process_uses_free_port_when_requested_port_is_occupied(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        occupied = listener.getsockname()[1]
        process = subprocess.Popen(
            [sys.executable, "app.py", "--port", str(occupied)],
            cwd=app.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        messages = queue.Queue()

        def read_output():
            for line in iter(process.stdout.readline, ""):
                messages.put(line.strip())

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        try:
            deadline = time.time() + 10
            output = []
            while time.time() < deadline:
                try:
                    line = messages.get(timeout=0.25)
                except queue.Empty:
                    if process.poll() is not None:
                        raise AssertionError(process.stderr.read())
                    continue
                output.append(line)
                match = re.search(r"http://127\.0\.0\.1:(\d+)", line)
                if not match:
                    continue
                actual = int(match.group(1))
                self.assertNotEqual(occupied, actual)
                with urlopen(f"http://127.0.0.1:{actual}/api/health", timeout=5) as response:
                    health = json.load(response)
                self.assertEqual(app.APP_VERSION, health["version"])
                self.assertIn("using", " | ".join(output).lower())
                break
            else:
                self.fail("direct app startup timed out: " + " | ".join(output))
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            process.stdout.close()
            process.stderr.close()
            listener.close()

    def test_zero_port_uses_an_ephemeral_port(self):
        with patch.object(app, "existing_workbench", return_value=False):
            server, actual, state = app.create_local_server(0)
        try:
            self.assertEqual("started", state)
            self.assertGreater(actual, 0)
        finally:
            server.server_close()


if __name__ == "__main__":
    unittest.main()
