import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import portable_start
from tools.build_windows_portable import _write_assembly, _write_launchers


class PortableLauncherTests(unittest.TestCase):
    def test_missing_ocr_is_not_downloaded_after_user_declines(self):
        with (
            patch(
                "audit_core.extraction.tesseract_setup.probe_runtime",
                return_value=(None, None, set()),
            ),
            patch.object(portable_start, "_message_box", return_value=False),
            patch("audit_core.extraction.tesseract_setup.ensure_tesseract") as ensure,
        ):
            result = portable_start.prepare_ocr()

        ensure.assert_not_called()
        self.assertEqual("skipped", result["status"])

    def test_confirmed_missing_ocr_is_downloaded(self):
        with (
            patch(
                "audit_core.extraction.tesseract_setup.probe_runtime",
                return_value=(None, None, set()),
            ),
            patch.object(portable_start, "_message_box", return_value=True),
            patch(
                "audit_core.extraction.tesseract_setup.ensure_tesseract",
                return_value={"status": "ready"},
            ) as ensure,
        ):
            result = portable_start.prepare_ocr()

        ensure.assert_called_once()
        self.assertEqual("ready", result["status"])

    def test_generated_batch_files_use_crlf_and_static_part_join(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            _write_launchers(root, "1.0.18")
            _write_assembly(
                root,
                "Pkg",
                "a" * 64,
                ["Pkg.zip.part.001", "Pkg.zip.part.002"],
            )
            start = (root / "Start.bat").read_bytes()
            assembly = (root / "AssembleAndStart.bat").read_bytes()

        self.assertIn(b"\r\n", start)
        self.assertIn(b"\r\n", assembly)
        self.assertNotIn(b"\n", start.replace(b"\r\n", b""))
        self.assertNotIn(b"\n", assembly.replace(b"\r\n", b""))
        text = assembly.decode("ascii")
        self.assertIn('copy /Y /B "Pkg.zip.part.001"+"Pkg.zip.part.002"', text)
        self.assertIn(r"%STAGE%\runtime\python.exe", text)
        self.assertIn(r"%STAGE%\runtime\python311.dll", text)
        self.assertIn(r"%APP%\runtime\python311._pth", text)
        self.assertIn("Expand-Archive", text)
        self.assertNotIn("System.IO.File]::OpenRead", text)
        start_text = start.decode("ascii")
        self.assertIn(r"runtime\python311.dll", start_text)
        self.assertIn(":missing_runtime", start_text)


if __name__ == "__main__":
    unittest.main()
