import unittest
from pathlib import Path

from audit_core.contracts.document import (
    AmountCell,
    DocumentPage,
    GenericExtractionResult,
    PendingAmount,
    TableGridCell,
)
from audit_core.extraction.coverage import (
    PageCoverage,
    analyze_document_coverage,
    analyze_page_coverage,
    load_extraction_policy,
)
from audit_core.extraction.evidence import execute_ocr_requests, fuse_page_evidence
from audit_core.extraction.methods import PDF_TEXT_OCR_FUSION
from audit_core.extraction.ocr_planner import plan_ocr_requests
from audit_core.extraction.preparation import PreparedDocument


def text_page(number, text):
    return {
        "page": number,
        "text": text,
        "raw": text,
        "method": "pdf-text",
        "confidence": 0.9,
        "words": [],
        "width": 595,
        "height": 842,
        "visual_tables": [{"horizontal": 4, "vertical": 3}] if "项目" in text else [],
    }


class CoverageTests(unittest.TestCase):
    def test_labels_without_amounts_requires_ocr(self):
        text = "\n".join([
            "合并资产负债表",
            "项目 期末余额 期初余额",
            "货币资金",
            "应收账款",
            "存货",
            "应付账款",
            "合计",
        ])
        coverage = analyze_page_coverage(text_page(1, text))
        self.assertEqual("labels_without_amounts", coverage.status)
        self.assertIn("labels_without_numeric_tokens", coverage.reasons)
        self.assertGreaterEqual(coverage.cjk_characters, 20)

    def test_native_sufficient_page_does_not_require_ocr(self):
        text = "项目 2025年 2024年\n货币资金 1,000 900\n应收账款 500 400\n合计 1,500 1,300"
        coverage = analyze_page_coverage(text_page(1, text), table_region_count=1)
        self.assertEqual("native_sufficient", coverage.status)

    def test_large_background_image_does_not_hide_sufficient_text_layer(self):
        text = "项目 2025年 2024年\n货币资金 1,000 900\n应收账款 500 400\n合计 1,500 1,300"
        page = text_page(1, text)
        page["image_area_ratio"] = 0.8
        coverage = analyze_page_coverage(page, table_region_count=1)
        self.assertEqual("native_sufficient", coverage.status)

    def test_document_coverage_is_serializable(self):
        pages = [text_page(1, "项目 2025年 2024年\n货币资金"), text_page(2, "图片页")]
        pages[1]["image_area_ratio"] = 0.8
        coverage = analyze_document_coverage(pages)
        self.assertEqual("image_dominated", coverage[1].status)
        payload = coverage[0].to_dict()
        self.assertEqual(payload, PageCoverage.from_dict(payload).to_dict())


class OcrPlannerTests(unittest.TestCase):
    def test_planner_prioritizes_all_valid_targets_without_page_budget_deletion(self):
        pages = [
            text_page(10, "资产负债表\n项目 2025年\n货币资金\n应收款项"),
            text_page(20, "财务报表附注\n项目 2025年\n货币资金\n应收款项"),
            text_page(40, "补充资料\n项目 2025年\n货币资金"),
        ]
        coverage = analyze_document_coverage(pages)
        navigation = {"targets": [
            {"name": "资产负债表", "pdf_start_page": 10, "pdf_end_page": 10},
            {"name": "附注", "pdf_start_page": 20, "pdf_end_page": 20},
            {"name": "补充资料", "pdf_start_page": 40, "pdf_end_page": 40},
        ], "ocr": {"attempted_pages": []}}
        plan = plan_ocr_requests(pages, coverage, navigation=navigation)
        self.assertEqual([10, 20, 40], [item["page"] for item in plan["requests"]])
        self.assertFalse(any("budget_exhausted" in item.get("reason", "")
                             for item in plan["skipped"]))
        self.assertEqual("batch_schedule_only", plan["budget"]["semantics"])
        self.assertEqual(0, plan["deferred_count"])

    def test_planner_deduplicates_same_page_region(self):
        pages = [text_page(10, "资产负债表\n项目 2025年\n货币资金\n应收款项")]
        coverage = analyze_document_coverage(pages)
        plan = plan_ocr_requests(pages, coverage)
        self.assertEqual(1, len(plan["requests"]))
        self.assertEqual(1, len(plan["requests"]))


class EvidenceFusionTests(unittest.TestCase):
    def test_fusion_preserves_native_labels_and_adds_ocr_numbers(self):
        page = {
            "page": 1,
            "text": "货币资金 应收账款 合计",
            "raw": "货币资金 应收账款 合计",
            "method": "pdf-text",
            "confidence": 0.9,
            "words": [
                {"text": "货币资金", "bbox": [40, 100, 160, 114], "confidence": 0.9},
                {"text": "应收账款", "bbox": [40, 130, 150, 144], "confidence": 0.9},
            ],
        }
        ocr_words = [
            {"text": "1,000", "bbox": [430, 100, 490, 114], "confidence": 0.9},
            {"text": "500", "bbox": [430, 130, 470, 144], "confidence": 0.9},
        ]
        diagnostic = fuse_page_evidence(
            page, ocr_text="货币资金 1,000\n应收账款 500", confidence=0.9,
            method="target-ocr", ocr_words=ocr_words,
        )
        self.assertTrue(diagnostic["accepted"])
        self.assertEqual(PDF_TEXT_OCR_FUSION, page["method"])
        self.assertIn("货币资金", [word["text"] for word in page["words"]])
        self.assertIn("1,000", [word["text"] for word in page["words"]])
        self.assertEqual("pdf-text", page["token_sources"]["labels"])
        self.assertEqual("ocr", page["token_sources"]["numbers"])

    def test_region_fusion_counts_only_numbers_missing_from_native_text(self):
        page = {
            "page": 1,
            "text": "货币资金 1,000\n应收账款 500\n存货",
            "raw": "货币资金 1,000\n应收账款 500\n存货",
            "method": "pdf-text", "confidence": 0.9,
            "words": [
                {"text": "货币资金", "bbox": [40, 100, 160, 114]},
                {"text": "1,000", "bbox": [430, 100, 490, 114]},
                {"text": "应收账款", "bbox": [40, 130, 150, 144]},
                {"text": "500", "bbox": [430, 130, 470, 144]},
                {"text": "存货", "bbox": [40, 160, 100, 174]},
            ],
        }
        diagnostic = fuse_page_evidence(
            page, ocr_text="1,000\n500\n300", confidence=0.9,
            method="ocr-batch",
            ocr_words=[
                {"text": "1,000", "bbox": [430, 100, 490, 114]},
                {"text": "500", "bbox": [430, 130, 470, 144]},
                {"text": "300", "bbox": [430, 160, 470, 174]},
            ],
            request={"region_kind": "amount_columns"},
        )
        self.assertTrue(diagnostic["accepted"])
        self.assertEqual(1, diagnostic["novel_numeric_tokens"])

    def test_header_region_can_be_accepted_without_numeric_gain(self):
        page = {
            "page": 1, "text": "项目\n货币资金\n应收账款", "raw": "项目\n货币资金\n应收账款",
            "method": "pdf-text", "confidence": 0.9,
            "words": [{"text": "货币资金", "bbox": [40, 100, 160, 114]},
                      {"text": "应收账款", "bbox": [40, 130, 160, 144]}],
        }
        diagnostic = fuse_page_evidence(
            page, ocr_text="项目 期末余额 期初余额", confidence=0.9,
            method="ocr-batch",
            ocr_words=[{"text": "期末余额", "bbox": [300, 70, 370, 82]},
                       {"text": "期初余额", "bbox": [430, 70, 500, 82]}],
            request={"region_kind": "table_header"},
        )
        self.assertTrue(diagnostic["accepted"])
        self.assertTrue(diagnostic["header_evidence"])

    def test_low_confidence_ocr_is_not_fused(self):
        page = {
            "page": 1, "text": "货币资金 应收账款", "raw": "货币资金 应收账款",
            "method": "pdf-text", "confidence": 0.9,
            "words": [{"text": "货币资金", "bbox": [40, 100, 160, 114]}],
        }
        diagnostic = fuse_page_evidence(
            page, ocr_text="货币资金 1,000", confidence=0.1,
            method="target-ocr",
            ocr_words=[{"text": "1,000", "bbox": [430, 100, 490, 114]}],
        )
        self.assertFalse(diagnostic["accepted"])
        self.assertNotIn("1,000", [word["text"] for word in page["words"]])

    def test_execute_plan_attaches_fusion_diagnostics(self):
        page = {
            "page": 1, "text": "货币资金 应收账款", "raw": "货币资金 应收账款",
            "method": "pdf-text", "confidence": 0.9,
            "words": [{"text": "货币资金", "bbox": [40, 100, 160, 114]}],
        }
        plan = {"requests": [{"page": 1, "reason": "labels_without_amounts", "mode": "page"}]}

        def fake_ocr(number):
            return ("货币资金 1,000 500", 0.9, "target-ocr", [
                {"text": "1,000", "bbox": [430, 100, 490, 114], "confidence": 0.9},
                {"text": "500", "bbox": [430, 130, 470, 144], "confidence": 0.9},
            ])

        execute_ocr_requests("fake.txt", [page], plan, ocr_page=fake_ocr)
        self.assertEqual(1, len(plan["executed"]))
        self.assertEqual(0, len(plan["failed"]))

    def test_region_ocr_deduplicates_native_labels_and_preserves_page_text(self):
        native_label = "\u8d27\u5e01\u8d44\u91d1"
        second_label = "\u4e70\u5165\u8fd4\u552e\u91d1\u878d\u8d44\u4ea7"
        native_text = native_label + "\n" + second_label
        page = {
            "page": 1, "text": native_text, "raw": native_text,
            "method": "pdf-text", "confidence": 0.9,
            "words": [
                {"text": native_label, "bbox": [79, 110, 122, 120]},
                {"text": second_label, "bbox": [79, 522, 165, 532]},
            ],
        }
        diagnostic = fuse_page_evidence(
            page,
            ocr_text="\u4e8c " + native_label,
            confidence=0.9,
            method="ocr-batch",
            ocr_words=[
                {"text": "\u4e8c", "bbox": [58, 112, 65, 120]},
                {"text": "\u8d27\u5e01", "bbox": [82, 110.8, 99.2, 120.3]},
                {"text": "\u8d44\u91d1", "bbox": [105.2, 110.8, 121.7, 120.3]},
            ],
            request={"region_kind": "table_header", "bbox": [56, 85, 519, 152]},
        )
        self.assertTrue(diagnostic["accepted"])
        self.assertEqual(native_text, page["text"])
        self.assertEqual(
            [native_label, "\u4e8c", second_label],
            [word["text"] for word in page["words"]],
        )
        self.assertEqual(2, diagnostic["duplicate_words"])
        self.assertEqual({"labels": "pdf-text", "numbers": "ocr"}, page["token_sources"])


class Phase4ContractTests(unittest.TestCase):
    def test_new_internal_contract_fields_roundtrip(self):
        page = DocumentPage(
            1, token_sources={"labels": "pdf-text", "numbers": "ocr"},
            coverage={"status": "labels_without_amounts"}, ocr_evidence=[{"text": "1,000"}],
        )
        cell = TableGridCell(0, 0, "1,000", label_source="pdf-text", amount_source="ocr",
                             region_id="REG-1")
        amount = AmountCell("table", 0, 0, "货币资金", "1,000", None,
                            label_source="pdf-text", amount_source="ocr", region_id="REG-1")
        pending = PendingAmount("table", 1, 0, 0, "货币资金", "1,000",
                                region_id="REG-1", label_source="pdf-text", amount_source="ocr")
        prepared = PreparedDocument([], {}, [], {}, page_coverage=[{"page": 1}],
                                    ocr_plan={"requests": [{"page": 1}]})
        result = GenericExtractionResult(page_coverage=[{"page": 1}],
                                         ocr_plan={"requests": [{"page": 1}]})
        for original, restored in (
            (page, DocumentPage.from_dict(page.to_dict())),
            (cell, TableGridCell.from_dict(cell.to_dict())),
            (amount, AmountCell.from_dict(amount.to_dict())),
            (pending, PendingAmount.from_dict(pending.to_dict())),
            (prepared, PreparedDocument.from_dict(prepared.to_dict())),
            (result, GenericExtractionResult.from_dict(result.to_dict())),
        ):
            self.assertEqual(type(original), type(restored))


if __name__ == "__main__":
    unittest.main()
