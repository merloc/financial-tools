import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

from audit_core.contracts import DocumentStructure
from audit_core.extraction.coverage import PageCoverage, analyze_document_coverage
from audit_core.extraction.ocr_probe_planner import plan_sparse_probes
from audit_core.extraction.ocr_tasks import plan_ocr_graph
from audit_core.extraction.preparation import PreparedDocument, prepare_document
from audit_core.extraction.scan_runs import detect_scan_runs
from audit_core.extractor.structure_tree import build_provisional_structure


def coverage_page(number, status):
    return PageCoverage(
        page=number,
        text_characters=0 if status != "native_sufficient" else 40,
        cjk_characters=0 if status != "native_sufficient" else 20,
        amount_tokens=10 if status == "native_sufficient" else 0,
        numeric_rows=5 if status == "native_sufficient" else 0,
        table_region_count=1 if status == "native_sufficient" else 0,
        image_area_ratio=0.9 if status in {"image_dominated", "unreadable"} else 0.0,
        status=status,
        reasons=[status],
    )


def text_page(number):
    text = "项目 2025年 2024年\n货币资金 1,000 900\n应收账款 500 400\n合计 1,500 1,300"
    return {
        "page": number, "text": text, "raw": text, "method": "pdf-text",
        "confidence": 0.95, "width": 600, "height": 800, "words": [],
    }


def navigation(target_pages=None):
    pages = list(target_pages or [10, 11, 12])
    return {
        "toc_pages": [2],
        "targets": [{
            "name": "资产负债表", "entry_title": "合并资产负债表",
            "pages": pages, "pdf_start_page": pages[0], "pdf_end_page": pages[-1],
            "estimated_pdf_page": pages[0], "verified_pdf_page": pages[0],
            "status": "verified", "mapping_method": "near_toc_mapping",
            "anchor_confidence": 0.95, "anchor_candidates": [],
        }],
        "mapping": {"base_offset": 0},
        "ocr": {},
    }


class ScanRunTests(unittest.TestCase):
    def test_consecutive_low_text_pages_form_one_run(self):
        pages = [{"page": number} for number in range(1, 11)]
        coverage = [
            coverage_page(number, "unreadable" if number == 4 else
                          "image_dominated" if number == 5 else
                          "sparse_text" if number == 6 else "native_sufficient")
            for number in range(1, 11)
        ]
        runs = detect_scan_runs(pages, coverage, navigation=navigation([3, 4, 5, 6, 7]))
        self.assertEqual(1, len(runs))
        run = runs[0]
        self.assertEqual((4, 6), (run.start_page, run.end_page))
        self.assertEqual(3, run.native_boundary_before)
        self.assertEqual(7, run.native_boundary_after)
        self.assertEqual("资产负债表", run.section)
        self.assertEqual("candidate", run.status)

    def test_native_page_splits_scan_runs(self):
        pages = [{"page": number} for number in range(1, 9)]
        coverage = [
            coverage_page(number, "sparse_text" if number in {2, 3, 5, 6} else "native_sufficient")
            for number in range(1, 9)
        ]
        runs = detect_scan_runs(pages, coverage, navigation=navigation([1, 2, 3, 4, 5, 6]))
        self.assertEqual([(2, 3), (5, 6)], [(run.start_page, run.end_page) for run in runs])

    def test_sparse_probe_pattern_is_deduplicated_and_gap_bounded(self):
        pages = [text_page(number) for number in range(1, 31)]
        target = navigation([10, 20])["targets"][0]
        target["pdf_end_page"] = 20
        navigation_data = {"targets": [target], "ocr": {}}
        plan = plan_sparse_probes(
            pages, analyze_document_coverage(pages), navigation=navigation_data,
            previous_pages={10},
            policy={"scan_probe": {
                "offsets": [1, 2, 3, 5, 8], "max_gap": 10,
                "neighbor_expand": 2, "max_targets_per_section": 12,
            }},
        )
        self.assertEqual([11, 12, 13, 15, 18, 20], plan["candidate_pages"])
        self.assertNotIn(10, plan["candidate_pages"])
        adjacent = [right - left for left, right in zip(plan["candidate_pages"], plan["candidate_pages"][1:])]
        self.assertLessEqual(max(adjacent), 10)

    def test_sparse_probe_graph_uses_single_source(self):
        pages = [text_page(number) for number in range(1, 31)]
        nav = navigation([10, 20])
        nav["targets"][0]["pdf_end_page"] = 20
        plan = plan_sparse_probes(pages, analyze_document_coverage(pages), navigation=nav)
        nav["scan_probe"] = plan
        graph = plan_ocr_graph(
            pages, analyze_document_coverage(pages), navigation=nav,
            sources={"sparse_probe"},
        )
        self.assertGreater(graph["target_count"], 0)
        self.assertTrue(all(item["source"] == "sparse_probe" for item in graph["targets"]))
        self.assertEqual(len(graph["targets"]), len({item["page"] for item in graph["targets"]}))

    def test_provisional_structure_validates_and_keeps_scan_runs(self):
        nav = navigation([10, 11, 12])
        runs = detect_scan_runs(
            [{"page": number} for number in range(1, 15)],
            [
                coverage_page(number, "sparse_text" if number in {10, 11, 12} else "native_sufficient")
                for number in range(1, 15)
            ],
            navigation=nav,
        )
        structure = build_provisional_structure("DOC-TEST", navigation=nav, scan_runs=runs)
        self.assertEqual([], structure.validate())
        self.assertEqual("provisional", structure.status)
        self.assertEqual(1, len(structure.scan_runs))
        kinds = {node.kind for node in structure.nodes}
        self.assertIn("document", kinds)
        self.assertIn("main_statement", kinds)
        self.assertEqual([], DocumentStructure.from_dict(structure.to_dict()).validate())

    def test_preparation_runs_one_sparse_graph_and_builds_structure(self):
        pages = [text_page(number) for number in range(1, 21)]
        navigation_data = navigation([10, 11, 12])
        calls = []

        def fake_ocr(number):
            calls.append(number)
            text = pages[number - 1]["raw"]
            return text, 0.9, "ocr-sparse", []

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            document = fitz.open()
            document.new_page()
            document.save(path)
            document.close()
            with patch(
                "audit_core.extraction.preparation.locate_report",
                return_value=navigation_data,
            ):
                prepared = prepare_document(
                    path, extract_fn=lambda *args, **kwargs: [dict(item) for item in pages],
                    ocr_page=fake_ocr,
                )
        self.assertEqual([10, 11, 12], calls)
        self.assertIn("provisional", prepared.structure["status"])
        self.assertEqual([10, 11, 12], prepared.navigation["scan_probe"]["candidate_pages"])
        self.assertTrue(any(
            item.get("source") == "sparse_probe"
            for item in prepared.ocr_plan.get("requests") or []
        ))
        self.assertLessEqual(
            prepared.ocr_plan["waves"]["budget"]["regular_wave_count"], 4,
        )
        restored = PreparedDocument.from_dict(prepared.to_dict())
        self.assertEqual(prepared.structure["document_id"], restored.structure["document_id"])


if __name__ == "__main__":
    unittest.main()
