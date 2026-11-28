import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audit_core.extraction import tesseract_setup


class TesseractSetupTests(unittest.TestCase):
    def test_pinned_assets_have_sha256_values(self):
        self.assertRegex(tesseract_setup.TESSERACT_INSTALLER_SHA256, r"^[0-9a-f]{64}$")
        self.assertEqual({"chi_sim", "chi_tra", "eng"}, set(tesseract_setup.REQUIRED_LANGUAGES))
        for language in tesseract_setup.REQUIRED_LANGUAGES:
            self.assertRegex(tesseract_setup.TESSDATA_SHA256[language], r"^[0-9a-f]{64}$")

    def test_probe_uses_configured_executable_and_tessdata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "tesseract"
            executable.touch()
            executable.chmod(0o755)
            tessdata = root / "tessdata"
            (tessdata / "configs").mkdir(parents=True)
            (tessdata / "configs" / "tsv").write_text("tessedit_create_tsv 1\n", encoding="utf-8")
            for language in tesseract_setup.REQUIRED_LANGUAGES:
                (tessdata / f"{language}.traineddata").touch()
            with patch.dict(os.environ, {
                "TESSERACT_CMD": str(executable),
                "TESSDATA_PREFIX": str(tessdata),
            }, clear=False):
                found_executable, found_data, languages = tesseract_setup.probe_runtime()
            self.assertEqual(str(executable), found_executable)
            self.assertEqual(str(tessdata), found_data)
            self.assertEqual(set(tesseract_setup.REQUIRED_LANGUAGES), languages)

    def test_existing_complete_runtime_is_reused_without_download(self):
        complete = ("C:/Tesseract/tesseract.exe", "C:/Tesseract/tessdata", {"chi_sim", "chi_tra", "eng"})
        with patch.object(tesseract_setup, "probe_runtime", return_value=complete), \
             patch.object(tesseract_setup, "_download") as download:
            result = tesseract_setup.ensure_tesseract()
        self.assertEqual("ready", result["status"])
        self.assertEqual("existing", result["source"])
        download.assert_not_called()

    def test_non_windows_missing_runtime_reports_package_manager_error(self):
        with patch.object(tesseract_setup, "probe_runtime", return_value=(None, None, set())), \
             patch.object(tesseract_setup.os, "name", "posix"):
            with self.assertRaisesRegex(tesseract_setup.ProvisionError, "包管理器"):
                tesseract_setup.ensure_tesseract()
        self.assertEqual("unavailable", tesseract_setup.provisioning_status()["status"])

    def test_language_setup_creates_tsv_config_and_fetches_missing_models(self):
        with tempfile.TemporaryDirectory() as directory:
            tessdata = Path(directory)
            with patch.object(tesseract_setup, "_bundled_dirs", return_value=[]), \
                 patch.object(tesseract_setup, "_download") as download:
                tesseract_setup.ensure_language_data(tessdata, allow_download=True)
            self.assertEqual("tessedit_create_tsv 1\n", (tessdata / "configs" / "tsv").read_text(encoding="utf-8"))
            self.assertEqual(3, download.call_count)
            self.assertEqual([f"{name}.traineddata" for name in tesseract_setup.REQUIRED_LANGUAGES],
                             [call.args[0].filename for call in download.call_args_list])

    def test_windows_bundled_runtime_is_installed_without_downloading_installer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            installer = root / tesseract_setup.TESSERACT_INSTALLER_NAME
            installer.touch()
            executable = root / "tesseract" / "tesseract.exe"

            def install(_installer, _target, _progress):
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.touch()
                return executable

            calls = {"probe": 0, "language": 0}

            def probe():
                calls["probe"] += 1
                if calls["probe"] == 1:
                    return None, None, set()
                return str(executable), str(root / "tessdata"), {"chi_sim", "chi_tra", "eng"}

            def language_data(path, progress=None, allow_download=True):
                calls["language"] += 1
                path.mkdir(parents=True, exist_ok=True)

            with patch.object(tesseract_setup.os, "name", "nt"), \
                 patch.object(tesseract_setup, "_user_data_dir", return_value=root), \
                 patch.object(tesseract_setup, "probe_runtime", side_effect=probe), \
                 patch.object(tesseract_setup, "find_bundled_installer", return_value=installer), \
                 patch.object(tesseract_setup, "_install_windows_runtime", side_effect=install), \
                 patch.object(tesseract_setup, "ensure_language_data", side_effect=language_data), \
                 patch.object(tesseract_setup, "_download") as download:
                result = tesseract_setup.ensure_tesseract()
        self.assertEqual("ready", result["status"])
        self.assertEqual("bundled", result["source"])
        self.assertEqual(1, calls["language"])
        download.assert_not_called()

    def test_tsv_config_is_created_even_when_models_are_supplied_by_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "bundle"
            destination = Path(directory) / "tessdata"
            bundle.mkdir()
            (bundle / "tessdata").mkdir()
            digests = {}
            for language in tesseract_setup.REQUIRED_LANGUAGES:
                content = f"model:{language}".encode()
                digests[language] = hashlib.sha256(content).hexdigest()
                (bundle / "tessdata" / f"{language}.traineddata").write_bytes(content)
            with patch.dict(tesseract_setup.TESSDATA_SHA256, digests), \
                 patch.object(tesseract_setup, "_bundled_dirs", return_value=[bundle]), \
                 patch.object(tesseract_setup, "_download") as download:
                tesseract_setup.ensure_language_data(destination, allow_download=False)
            download.assert_not_called()
            self.assertTrue((destination / "configs" / "tsv").is_file())


if __name__ == "__main__":
    unittest.main()
