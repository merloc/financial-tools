import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import portable_start
from tools.build_windows_portable import (
    SOURCE_DIRECTORIES,
    WINDOWS_REQUIREMENTS,
    _build_archive,
    _sha256,
    _split_archive,
    _write_assembly,
    _write_launchers,
)


class PortableLauncherTests(unittest.TestCase):
    def test_windows_runtime_requirements_include_pillow(self):
        self.assertTrue(
            any(requirement.lower().startswith("pillow==") for requirement in WINDOWS_REQUIREMENTS)
        )

    def test_portable_source_includes_runtime_packages(self):
        self.assertTrue(
            {"application", "audit_core", "audit_v2", "config", "observability", "presentation", "web"}
            .issubset(SOURCE_DIRECTORIES)
        )

    def test_rule_catalog_returns_empty_when_template_missing(self):
        from presentation.rule_catalog import load_rules

        with TemporaryDirectory() as temporary:
            self.assertEqual([], load_rules(Path(temporary) / "missing.xlsx"))

    def test_missing_ocr_is_not_downloaded_after_user_declines(self):
        with (
            patch(
                "audit_core.extraction.tesseract_setup.find_executable",
                return_value=None,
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
                "audit_core.extraction.tesseract_setup.find_executable",
                return_value=None,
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

    def test_installed_ocr_opens_without_prompt_or_install(self):
        executable = Path("C:/Program Files/Tesseract-OCR/tesseract.exe")
        with (
            patch(
                "audit_core.extraction.tesseract_setup.find_executable",
                return_value=executable,
            ),
            patch.object(portable_start, "_message_box") as prompt,
            patch("audit_core.extraction.tesseract_setup.ensure_tesseract") as ensure,
        ):
            result = portable_start.prepare_ocr()

        prompt.assert_not_called()
        ensure.assert_not_called()
        self.assertEqual("ready", result["status"])
        self.assertEqual("existing", result["source"])
        self.assertEqual(str(executable), result["executable"])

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
        self.assertIn('-aaaaaaaaaaaa"', text)
        self.assertIn("$env:PACKAGE_ZIP", text)
        self.assertIn("$env:PACKAGE_STAGE", text)
        locked_check = text.index('if exist "%APP%" goto :failed_locked')
        move = text.index('move "%STAGE%" "%APP%"')
        self.assertLess(locked_check, move)
        self.assertIn("Expand-Archive", text)
        self.assertNotIn("System.IO.File]::OpenRead", text)
        start_text = start.decode("ascii")
        self.assertIn(r"runtime\python311.dll", start_text)
        self.assertIn("Missing files:", start_text)
        self.assertIn(":missing_runtime", start_text)

    @unittest.skipUnless(os.name == "nt", "Windows batch integration test")
    def test_generated_assembly_extracts_and_starts_without_nested_folder(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "package"
            runtime = package / "runtime"
            runtime.mkdir(parents=True)
            for name in (
                "python.exe",
                "python311.dll",
                "python311.zip",
                "python311._pth",
            ):
                (runtime / name).write_bytes(b"test")
            (package / "portable_start.py").write_text("# test\n", encoding="ascii")
            (package / "Start.bat").write_bytes(
                b'@echo off\r\necho started>"%~dp0started.txt"\r\nexit /b 0\r\n'
            )
            archive = root / "Pkg.zip"
            _build_archive(package, archive)
            sha = _sha256(archive)
            output = root / "客户 邮件"
            parts = _split_archive(
                archive,
                output,
                "Pkg",
                max(1, archive.stat().st_size // 2),
            )
            _write_assembly(output, "Pkg", sha, [part.name for part in parts])

            result = subprocess.run(
                ["cmd", "/c", str(output / "AssembleAndStart.bat")],
                cwd=output,
                capture_output=True,
                text=True,
                timeout=60,
            )

            app = output / f"Pkg-{sha[:12]}"
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertTrue((app / "runtime" / "python.exe").is_file())
            self.assertTrue((app / "started.txt").is_file())
            self.assertFalse((app / "Pkg").exists())


if __name__ == "__main__":
    unittest.main()
