import unittest

from audit_core.extraction.note_refinement import refine_note_ocr_pages


def _word(text, x, y, width=100, height=14):
    return {
        "text": text,
        "bbox": [x, y, x + width, y + height],
        "confidence": 0.9,
    }


class R2NoteRefinementTests(unittest.TestCase):
    def test_native_sufficient_note_page_is_not_reocrd(self):
        calls = []
        page = {
            "page": 3,
            "raw": "1.货币资金 100",
            "text": "1.货币资金 100",
            "coverage": {"page": 3, "status": "native_sufficient"},
        }
        result = refine_note_ocr_pages(
            "/tmp/sample.pdf",
            [page],
            note_pages=[3],
            ocr_page=lambda number: calls.append(number) or ("", 0, "", []),
        )
        self.assertEqual("no_candidate", result["status"])
        self.assertEqual([], calls)

    def test_previously_attempted_note_page_is_not_reocrd(self):
        page = {
            "page": 3,
            "raw": "1.货币资金",
            "text": "1.货币资金",
            "coverage": {"page": 3, "status": "labels_without_amounts"},
            "ocr_alternative": {"text": "1.货币资金", "confidence": 0.8},
        }
        result = refine_note_ocr_pages(
            "/tmp/sample.pdf",
            [page],
            note_pages=[3],
            ocr_page=lambda number: ("", 0, "", []),
        )
        self.assertEqual("no_candidate", result["status"])

    def test_missing_note_amounts_trigger_targeted_fusion(self):
        page = {
            "page": 3,
            "page_number": 3,
            "raw": "1.货币资金\n银行存款\n库存现金",
            "text": "1.货币资金\n银行存款\n库存现金",
            "width": 1000,
            "height": 700,
            "method": "pdf-text",
            "confidence": 0.9,
            "words": [
                _word("1.货币资金", 70, 40, 160, 18),
                _word("银行存款", 70, 90),
                _word("库存现金", 70, 130),
            ],
            "visual_table_evidence": [{"horizontal": 4, "vertical": 2}],
            "coverage": {"page": 3, "status": "labels_without_amounts"},
        }
        ocr_words = [
            _word("1.货币资金", 70, 40, 160, 18),
            _word("银行存款", 70, 90),
            _word("100", 480, 90, 70),
            _word("库存现金", 70, 130),
            _word("20", 480, 130, 70),
            _word("合计", 70, 170),
            _word("120", 480, 170, 70),
        ]
        result = refine_note_ocr_pages(
            "/tmp/sample.pdf",
            [page],
            note_pages=[3],
            heading_pages=[3],
            ocr_page=lambda number: (
                "1.货币资金\n银行存款 100\n库存现金 20\n合计 120",
                0.9,
                "ocr",
                ocr_words,
            ),
        )
        self.assertEqual("executed", result["status"])
        self.assertEqual(1, result["executed_count"])
        self.assertEqual("pdf-text+ocr-fusion", page["method"])
        self.assertIn("银行存款 100", page["raw"])


if __name__ == "__main__":
    unittest.main()
