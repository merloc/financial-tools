import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

from audit_core.contracts.document import DocumentPage
from audit_core.extraction.preparation import PreparedDocument, prepare_document
from audit_core.extractor import GenericExtractionPipeline


def _page(text="合并资产负债表\n单位：人民币百万元\n货币资金 100 90"):
    return {
        "page": 1,
        "text": text,
        "raw": text,
        "method": "pdf-text",
        "confidence": 0.93,
        "words": [],
        "visual_table_evidence": [{"horizontal": 3, "vertical": 2}],
    }


class Phase3PreparationTests(unittest.TestCase):
    def test_docx_preparation_keeps_candidate_regions_and_page_quality(self):
        pages = [
            {"page": None, "node_type": "paragraph", "text": "合并资产负债表", "raw": "合并资产负债表",
             "method": "python-docx", "confidence": 0.8},
            {"page": None, "node_type": "table_row", "table_index": 0, "row_index": 0,
             "cells": ["项目", "2024年", "2023年"], "text": "项目 | 2024年 | 2023年", "method": "python-docx"},
            {"page": None, "node_type": "table_row", "table_index": 0, "row_index": 1,
             "cells": ["货币资金", "100", "90"], "text": "货币资金 | 100 | 90", "method": "python-docx"},
        ]
        prepared = prepare_document(Path("sample.docx"), extract_fn=lambda *args, **kwargs: pages)
        self.assertEqual("not_applicable", prepared.navigation["status"])
        self.assertEqual(3, prepared.quality_report["pages_read"])
        self.assertIn("python-docx", prepared.quality_report["methods"])
        self.assertEqual([], prepared.quality_report["suspect_pages"])
        self.assertEqual([], prepared.candidate_regions)

    def test_pdf_target_ocr_evidence_is_retained(self):
        def fake_extract(path, progress_callback=None):
            if progress_callback:
                progress_callback(1, 1)
            return [_page("资产负债表项目 100 90")]

        def fake_locate(pages, **kwargs):
            return {
                "toc_pages": [1],
                "targets": [{
                    "name": "资产负债表", "entry_title": "合并资产负债表",
                    "pages": [1], "pdf_start_page": 1, "pdf_end_page": 1,
                    "status": "verified", "mapping_method": "near_toc_mapping",
                }],
                "ocr": {},
            }

        def fake_ocr(number):
            return (
                "合并资产负债表\n单位：人民币百万元\n货币资金 100 90",
                0.71,
                "ocr-batch",
                [
                    {"text": "合并资产负债表", "bbox": [10, 30, 180, 42]},
                    {"text": "单位：人民币百万元", "bbox": [10, 45, 180, 56]},
                    {"text": "货币资金", "bbox": [10, 60, 80, 72]},
                    {"text": "100", "bbox": [300, 60, 340, 72]},
                    {"text": "90", "bbox": [390, 60, 420, 72]},
                ],
            )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            document = fitz.open()
            document.new_page()
            document.save(path)
            document.close()
            with patch("audit_core.extraction.preparation.locate_report", side_effect=fake_locate):
                prepared = prepare_document(path, extract_fn=fake_extract, ocr_page=fake_ocr)
        self.assertEqual([1], prepared.navigation["toc_pages"])
        self.assertEqual([1], prepared.navigation["ocr"]["attempted_pages"])
        self.assertEqual("target-ocr", prepared.pages[0]["method"])
        self.assertTrue(prepared.pages[0]["ocr_alternative"])
        self.assertIn("ocr_alternative_retained", prepared.quality_report["page_details"][0])
        self.assertTrue(prepared.quality_report["page_details"][0]["ocr_alternative_retained"])
        self.assertTrue(prepared.quality_report["page_details"][0]["label_source"])
        self.assertTrue(prepared.quality_report["page_details"][0]["amount_source"])
        selection = prepared.quality_report["page_selection"][0]
        self.assertEqual("included", selection["decision"])
        self.assertEqual("navigation_target_range", selection["reason"])
        self.assertEqual(["资产负债表"], selection["navigation_targets"])
        region = next(item for item in prepared.candidate_regions if item["kind"] == "statement_range")
        self.assertEqual("资产负债表", region["statement_type"])
        self.assertEqual([1], region["table_supported_pages"])

        result = GenericExtractionPipeline().run(
            prepared=PreparedDocument.from_dict(prepared.to_dict()), source={"sha256": "hash"}
        )
        self.assertEqual(1, len(result.pages))
        self.assertEqual("target-ocr", result.pages[0].method)
        self.assertEqual(0.71, result.pages[0].ocr_alternative["confidence"])
        self.assertEqual(prepared.navigation["toc_pages"],
                         result.diagnostics["preparation"]["toc_pages"])
        self.assertEqual(prepared.ocr_plan, result.diagnostics["ocr_plan"])

    def test_invalid_pdf_navigation_does_not_block_extraction(self):
        def fake_extract(path, progress_callback=None):
            return [_page("项目 2024年 2023年\n资产总计 100 90")]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "not-a-real.pdf"
            path.write_bytes(b"not a pdf")
            prepared = prepare_document(path, extract_fn=fake_extract)
        self.assertEqual("unavailable", prepared.navigation["status"])
        self.assertEqual(1, prepared.quality_report["pages_read"])
        self.assertIn("目录导航不可用", prepared.navigation["reason"])


if __name__ == "__main__":
    unittest.main()
