import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

from audit_core.extraction.ocr_tasks import OcrResult, plan_ocr_graph
from audit_core.extraction.ocr_executor import _parse_tsv_page, execute_ocr_graph
from audit_core.extraction.coverage import analyze_document_coverage


def _page():
    return {
        "page": 1,
        "text": "货币资金 应收账款",
        "raw": "货币资金 应收账款",
        "method": "pdf-text",
        "confidence": 0.9,
        "width": 600,
        "height": 800,
        "words": [
            {"text": "货币资金", "bbox": [30, 100, 110, 112], "source": "native"},
            {"text": "应收账款", "bbox": [30, 130, 110, 142], "source": "native"},
        ],
        "visual_tables": [{"horizontal": 5, "vertical": 4}],
    }


class OcrExecutorTests(unittest.TestCase):
    def test_plan_results_are_fused_by_target_id(self):
        page = _page()
        coverage = analyze_document_coverage([page])
        graph = plan_ocr_graph([page], coverage, sources=["coverage"])
        calls = []

        def fake_ocr(number):
            calls.append(number)
            words = [
                {"text": "1,000", "bbox": [430, 100, 490, 112]},
                {"text": "500", "bbox": [430, 130, 470, 142]},
            ]
            return "货币资金 1,000\n应收账款 500", 0.9, "ocr-batch", words

        execute_ocr_graph(Path("sample.pdf"), [page], graph, ocr_page=fake_ocr)
        self.assertEqual([1], calls)
        self.assertEqual(1, graph["execution"]["target_count"])
        self.assertEqual(1, graph["execution"]["executed_count"])
        self.assertEqual(0, graph["execution"]["deferred_count"])
        self.assertIn("1,000", [item["text"] for item in page["words"]])
        self.assertEqual(graph["targets"][0]["target_id"],
                         graph["executed"][0]["target_id"])
        self.assertEqual("executed", graph["executed"][0]["status"])

    def test_parallel_batches_keep_result_mapping(self):
        targets = [
            {"target_id": f"t{i}", "page": i, "bbox": [0, 0, 100, 100],
             "region_kind": "table_band", "source": "coverage", "priority": 2,
             "reason": "gap", "estimated_cost": 1000, "language": "chi_sim+eng",
             "psm": 6, "resolution_scale": 2.0, "status": "planned"}
            for i in (1, 2)
        ]
        graph = {
            "targets": targets,
            "batches": [
                {"batch_id": f"b{i}", "target_ids": [target["target_id"]],
                 "targets": [target], "language": "chi_sim+eng", "psm": 6,
                 "resolution_scale": 2.0, "estimated_pixels": 1000}
                for i, target in enumerate(targets, start=1)
            ],
        }
        pages = [
            {"page": i, "text": "项目 货币资金", "raw": "项目 货币资金",
             "words": [], "method": "pdf-text", "confidence": 0.9}
            for i in (1, 2)
        ]

        def fake_batch(document, batch_targets, *, language, psm):
            target = batch_targets[0]
            return [OcrResult(target["target_id"], target["page"], target["bbox"],
                              "1,000", 0.9, "ocr-batch",
                              [{"text": "1,000", "bbox": [400, 100, 470, 112]}])]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            document = fitz.open()
            document.new_page()
            document.new_page()
            document.save(path)
            document.close()
            policy = {
                "ocr": {"min_accept_numeric_gain": 1},
                "fusion": {"preserve_native_labels": True},
                "ocr_batch": {"max_workers": 2, "max_inflight_batches": 2,
                              "single_page_fallback": True},
            }
            with patch("audit_core.extraction.ocr_executor._run_tesseract_batch", side_effect=fake_batch) as mocked:
                execute_ocr_graph(path, pages, graph, policy=policy)
        self.assertEqual(2, mocked.call_count)
        self.assertEqual(2, graph["execution"]["process_starts"])
        self.assertEqual(2, len(graph["results"]))

    def test_tsv_parser_keeps_batch_page_coordinates(self):
        output = (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            "5\t2\t1\t1\t1\t1\t40\t20\t80\t20\t90\t1,000\n"
        ).encode("utf-8")
        text, confidence, words = _parse_tsv_page(
            output, 1, fitz.Rect(10, 30, 500, 700), 2.0, "ocr-batch",
        )
        self.assertEqual("1,000", text)
        self.assertAlmostEqual(0.9, confidence)
        self.assertEqual([30.0, 40.0, 70.0, 50.0], words[0]["bbox"])

    def test_batches_invoke_one_process_for_multiple_targets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            document = fitz.open()
            document.new_page()
            document.new_page()
            document.save(path)
            document.close()
            pages = [_page(), {**_page(), "page": 2}]
            for page in pages:
                page["text"] = page["raw"] = "项目 2025年\n货币资金\n应收账款"
            coverage = analyze_document_coverage(pages)
            graph = plan_ocr_graph(pages, coverage, sources=["coverage"])
            batches = len(graph["batches"])
            self.assertEqual(1, batches)
            result = []
            for target in graph["targets"]:
                result.append(None)
            def fake_batch(document, targets, *, language, psm):
                return [
                    OcrResult(str(target["target_id"]), int(target["page"]), target.get("bbox"),
                              "货币资金 100 90\n应收账款 200 80", 0.9, "ocr-batch",
                              [{"text": "100", "bbox": [430, 100, 470, 112]},
                               {"text": "200", "bbox": [430, 130, 470, 142]}])
                    for target in targets
                ]

            with patch("audit_core.extraction.ocr_executor._run_tesseract_batch", side_effect=fake_batch) as mocked:
                execute_ocr_graph(path, pages, graph)
            self.assertEqual(1, mocked.call_count)
            self.assertEqual(1, graph["execution"]["process_starts"])

    def test_progress_reports_batch_completion(self):
        targets = [
            {"target_id": "t1", "page": 1, "bbox": [0, 0, 100, 100],
             "region_kind": "table_band", "source": "coverage", "priority": 2,
             "reason": "gap", "estimated_cost": 1000, "language": "chi_sim+eng",
             "psm": 6, "resolution_scale": 2.0, "status": "planned"},
        ]
        graph = {
            "targets": targets,
            "batches": [
                {"batch_id": "b1", "target_ids": ["t1"], "targets": targets,
                 "language": "chi_sim+eng", "psm": 6,
                 "resolution_scale": 2.0, "estimated_pixels": 1000},
            ],
        }
        pages = [{"page": 1, "text": "项目 货币资金", "raw": "项目 货币资金",
                  "words": [], "method": "pdf-text", "confidence": 0.9}]

        def fake_batch(document, batch_targets, *, language, psm):
            target = batch_targets[0]
            return [OcrResult(target["target_id"], target["page"], target["bbox"],
                              "1,000", 0.9, "ocr-batch",
                              [{"text": "1,000", "bbox": [400, 100, 470, 112]}])]

        events = []
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            document = fitz.open()
            document.new_page()
            document.save(path)
            document.close()
            with patch("audit_core.extraction.ocr_executor._run_tesseract_batch",
                       side_effect=fake_batch):
                execute_ocr_graph(
                    path, pages, graph,
                    policy={"ocr_batch": {"max_workers": 1}},
                    progress=events.append,
                )
        self.assertEqual(1, events[-1]["completed_batches"])
        self.assertEqual(1, events[-1]["completed_targets"])

    def test_timeout_retries_smaller_batches_once(self):
        targets = [
            {"target_id": f"t{i}", "page": i, "bbox": [0, 0, 100, 100],
             "region_kind": "table_band", "source": "coverage", "priority": 2,
             "reason": "gap", "estimated_cost": 1000, "language": "chi_sim+eng",
             "psm": 6, "resolution_scale": 2.0, "status": "planned"}
            for i in (1, 2)
        ]
        graph = {
            "targets": targets,
            "batches": [
                {"batch_id": f"b{i}", "target_ids": [target["target_id"]],
                 "targets": [target], "language": "chi_sim+eng", "psm": 6}
                for i, target in enumerate(targets, 1)
            ],
        }
        pages = [
            {"page": i, "text": "项目 货币资金", "raw": "项目 货币资金",
             "words": [], "method": "pdf-text", "confidence": 0.9}
            for i in (1, 2)
        ]
        calls = {"count": 0}

        def fake_batch(document, batch_targets, *, language, psm):
            calls["count"] += 1
            target = batch_targets[0]
            if calls["count"] % 2:
                return [OcrResult(target["target_id"], target["page"], target["bbox"],
                                  "", 0.0, "ocr-failed", [],
                                  error="Command timed out after 180.0 seconds")]
            return [OcrResult(target["target_id"], target["page"], target["bbox"],
                              "1,000", 0.9, "ocr-batch",
                              [{"text": "1,000", "bbox": [400, 100, 470, 112]}])]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            document = fitz.open()
            document.new_page()
            document.new_page()
            document.save(path)
            document.close()
            with patch("audit_core.extraction.ocr_executor._run_tesseract_batch",
                       side_effect=fake_batch):
                execute_ocr_graph(
                    path, pages, graph,
                    policy={"ocr_batch": {"max_workers": 1}},
                    retry_policy={
                        "timeout_retry_attempts": 1,
                        "timeout_backoff_seconds": [0],
                        "small_batch_max_targets": 1,
                    },
                )
        self.assertEqual(4, calls["count"])
        self.assertEqual(2, graph["execution"]["retry_count"])


if __name__ == "__main__":
    unittest.main()
