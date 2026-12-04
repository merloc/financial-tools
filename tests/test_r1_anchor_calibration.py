import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

from audit_core.extraction.coverage import analyze_document_coverage
from audit_core.extraction.navigation import NavigationPolicy, locate_report
from audit_core.extraction.ocr_tasks import plan_ocr_graph
from audit_core.extraction.preparation import prepare_document


def blank_page(number):
    return {
        "page": number,
        "text": "",
        "raw": "",
        "method": "pdf-text",
        "confidence": 0.9,
        "width": 600,
        "height": 800,
        "words": [],
    }


def toc_page():
    text = "目录\n财务报告 3\n合并资产负债表 119\n合并利润表 126\n财务报表附注 140"
    return {
        "page": 12,
        "text": text,
        "raw": text,
        "method": "pdf-text",
        "confidence": 0.95,
        "width": 600,
        "height": 800,
        "words": [
            {"text": "目录", "bbox": [260, 80, 320, 96]},
            {"text": "财务报告", "bbox": [40, 120, 120, 132]},
            {"text": "3", "bbox": [540, 120, 550, 132]},
            {"text": "合并资产负债表", "bbox": [40, 145, 170, 157]},
            {"text": "119", "bbox": [530, 145, 555, 157]},
            {"text": "合并利润表", "bbox": [40, 170, 140, 182]},
            {"text": "126", "bbox": [530, 170, 555, 182]},
            {"text": "财务报表附注", "bbox": [40, 195, 150, 207]},
            {"text": "140", "bbox": [530, 195, 555, 207]},
            {"text": "3", "bbox": [540, 760, 550, 772]},
        ],
    }


def navigation_document():
    pages = [blank_page(number) for number in range(1, 161)]
    pages[11] = toc_page()
    return pages


class AnchorCalibrationTests(unittest.TestCase):
    def test_toc_offset_emits_five_page_anchor_candidates(self):
        pages = navigation_document()
        navigation = locate_report(
            pages, policy=NavigationPolicy(), defer_ocr=True,
        )
        by_name = {item["name"]: item for item in navigation["targets"]}
        bs = by_name["资产负债表"]
        self.assertEqual(119, bs["printed_start_page"])
        self.assertEqual(128, bs["estimated_pdf_page"])
        self.assertIsNone(bs["verified_pdf_page"])
        self.assertEqual([126, 127, 128, 129, 130], bs["anchor_candidates"])
        self.assertEqual("not_found", bs["status"])
        self.assertEqual([126, 127, 128, 129, 130, 133, 134, 135, 136, 137],
                         navigation["ocr"]["anchor_candidates"][:10])

    def test_near_anchor_verifies_target_and_updates_offset(self):
        pages = navigation_document()
        pages[128]["raw"] = pages[128]["text"] = "合并资产负债表\n单位：人民币百万元"
        navigation = locate_report(
            pages, policy=NavigationPolicy(), defer_ocr=True,
        )
        bs = next(item for item in navigation["targets"] if item["name"] == "资产负债表")
        self.assertEqual("verified", bs["status"])
        self.assertEqual(129, bs["verified_pdf_page"])
        self.assertEqual(128, bs["estimated_pdf_page"])
        self.assertEqual(10, bs["page_offset"])
        self.assertEqual([], bs["anchor_candidates"])
        self.assertEqual("near_toc_mapping", bs["mapping_method"])

    def test_anchor_probe_plan_uses_full_page_and_excludes_coverage_targets(self):
        pages = navigation_document()
        navigation = locate_report(
            pages, policy=NavigationPolicy(), defer_ocr=True,
        )
        coverage = analyze_document_coverage(pages)
        graph = plan_ocr_graph(
            pages, coverage, navigation=navigation, sources={"anchor_probe"},
        )
        self.assertGreater(graph["target_count"], 0)
        self.assertTrue(all(item["source"] == "anchor_probe" for item in graph["targets"]))
        self.assertTrue(all(item["region_kind"] == "full_page" for item in graph["targets"]))
        self.assertEqual(len(graph["targets"]), len({
            (item["page"], item["region_kind"], item["psm"], item["resolution_scale"])
            for item in graph["targets"]
        }))

    def test_previous_anchor_target_is_not_replanned(self):
        pages = navigation_document()
        navigation = locate_report(
            pages, policy=NavigationPolicy(), defer_ocr=True,
        )
        coverage = analyze_document_coverage(pages)
        first = plan_ocr_graph(
            pages, coverage, navigation=navigation, sources={"anchor_probe"},
        )
        second = plan_ocr_graph(
            pages, coverage, navigation=navigation, sources={"anchor_probe"},
            previous_targets=first["targets"],
        )
        self.assertEqual(0, second["target_count"])
        self.assertTrue(any(item.get("reason") == "already_attempted"
                            for item in second["skipped"]))

    def test_preparation_runs_one_anchor_graph_after_toc_ocr(self):
        pages = [
            {**blank_page(1), "text": "目录", "raw": "目录"},
            {**blank_page(10), "text": "普通说明页 " * 12, "raw": "普通说明页 " * 12},
        ]
        initial = {
            "toc_pages": [1], "targets": [], "mapping": {},
            "ocr": {"toc_candidates": [1], "toc_attempted_pages": []},
        }
        with_anchor = {
            "toc_pages": [1],
            "targets": [{
                "name": "资产负债表", "pages": [], "pdf_start_page": None,
                "pdf_end_page": None, "status": "not_found",
            }],
            "mapping": {},
            "ocr": {"toc_candidates": [], "anchor_candidates": [10], "anchor_probes": [{
                "target": "资产负债表", "candidate_pages": [10],
                "estimated_pdf_page": 10, "confidence": 0.55,
            }]},
        }
        verified = {
            "toc_pages": [1],
            "targets": [{
                "name": "资产负债表", "pages": [10], "pdf_start_page": 10,
                "pdf_end_page": 10, "status": "verified",
            }],
            "mapping": {"base_offset": 0},
            "ocr": {"toc_candidates": [], "anchor_candidates": [], "anchor_probes": []},
        }
        calls = []

        def fake_ocr(number):
            calls.append(number)
            if number == 1:
                return "目录\n合并资产负债表 10", 0.9, "ocr-toc", []
            return "合并资产负债表", 0.9, "ocr-anchor", []

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            document = fitz.open()
            document.new_page()
            document.save(path)
            document.close()
            with patch(
                "audit_core.extraction.preparation.locate_report",
                side_effect=[initial, with_anchor, verified, verified],
            ):
                prepared = prepare_document(
                    path, extract_fn=lambda *args, **kwargs: [dict(item) for item in pages],
                    ocr_page=fake_ocr,
                )
        self.assertEqual([1, 10], calls)
        self.assertEqual("located", prepared.navigation["status"])
        self.assertEqual([10], prepared.navigation["targets"][0]["pages"])


if __name__ == "__main__":
    unittest.main()
