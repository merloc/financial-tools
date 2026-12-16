import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import desktop


class _Status:
    def __init__(self):
        self.value = None

    def set(self, value):
        self.value = value


class _Thread:
    def __init__(self, *, target, daemon):
        self.target = target
        self.daemon = daemon
        self.started = False

    def start(self):
        self.started = True


class DesktopLauncherTests(unittest.TestCase):
    def _app(self):
        app = desktop.DesktopApp.__new__(desktop.DesktopApp)
        app.preferred_port = 8765
        app.open_on_start = True
        app.status = _Status()
        app.ocr_warning = ""
        app.url = None
        app.server = None
        app.root = object()
        app.start_server = Mock()
        return app

    def test_installed_ocr_starts_tool_without_prompt(self):
        app = self._app()
        with (
            patch.object(desktop, "saved_port", return_value=None),
            patch.object(desktop, "existing_workbench", return_value=False),
            patch.object(
                desktop,
                "find_executable",
                return_value=Path("C:/Program Files/Tesseract-OCR/tesseract.exe"),
            ),
            patch.object(desktop.messagebox, "askyesno") as prompt,
            patch.object(desktop.threading, "Thread") as thread,
        ):
            app.start()

        prompt.assert_not_called()
        thread.assert_not_called()
        app.start_server.assert_called_once_with()

    def test_missing_ocr_declined_starts_tool_without_install(self):
        app = self._app()
        with (
            patch.object(desktop, "saved_port", return_value=None),
            patch.object(desktop, "existing_workbench", return_value=False),
            patch.object(desktop, "find_executable", return_value=None),
            patch.object(desktop.messagebox, "askyesno", return_value=False) as prompt,
            patch.object(desktop.threading, "Thread") as thread,
        ):
            app.start()

        prompt.assert_called_once()
        thread.assert_not_called()
        self.assertEqual("OCR组件未安装", app.ocr_warning)
        app.start_server.assert_called_once_with()

    def test_missing_ocr_confirmed_installs_before_start(self):
        app = self._app()
        created = []

        def create_thread(*, target, daemon):
            instance = _Thread(target=target, daemon=daemon)
            created.append(instance)
            return instance

        with (
            patch.object(desktop, "saved_port", return_value=None),
            patch.object(desktop, "existing_workbench", return_value=False),
            patch.object(desktop, "find_executable", return_value=None),
            patch.object(desktop.messagebox, "askyesno", return_value=True) as prompt,
            patch.object(desktop.threading, "Thread", side_effect=create_thread),
        ):
            app.start()

        prompt.assert_called_once()
        self.assertEqual(1, len(created))
        self.assertTrue(created[0].daemon)
        self.assertTrue(created[0].started)
        self.assertEqual(app.prepare_runtime, created[0].target)
        app.start_server.assert_not_called()


if __name__ == "__main__":
    unittest.main()
