import unittest
from unittest.mock import patch

import portable_start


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


if __name__ == "__main__":
    unittest.main()
