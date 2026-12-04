import tempfile
import unittest
from pathlib import Path

from audit_core.contracts.structure import ScanRun
from audit_core.extraction.coverage import analyze_document_coverage
from audit_core.extraction.ocr_executor import clear_ocr_result_cache, execute_ocr_graph
from audit_core.extraction.ocr_tasks import OcrBatchScheduler, plan_ocr_graph
from audit_core.extraction.ocr_waves import OcrWaveBudget, annotate_graph


def page(number, text=None):
    value = text or (
        "项目 2025年 2024年\n"
        "货币资金 1,000 900\n"
        "应收账款 500 400\n"
        "合计 1,500 1,300"
    )
    return {
        "page": number, "text": value, "raw": value, "method": "pdf-text",
        "confidence": 0.95, "width": 600, "height": 800, "words": [],
    }


class OcrWaveTests(unittest.TestCase):
    def test_wave_budget_counts_distinct_regular_waves_only(self):
        budget = OcrWaveBudget(4)
        for wave in ("toc", "bootstrap", "scan_run", "numeric"):
            budget.record(wave)
        budget.record("numeric")
        self.assertEqual(4, budget.regular_wave_count)
        self.assertEqual(
            ["toc", "bootstrap", "scan_run", "numeric"],
            budget.summary()["used_waves"],
        )

    def test_wave_budget_rejects_unapproved_extra_wave(self):
        budget = OcrWaveBudget(1)
        budget.record("bootstrap")
        with self.assertRaises(ValueError):
            budget.record("scan_run")

    def test_annotate_graph_stamps_targets_batches_and_results(self):
        graph = {
            "targets": [{"target_id": "t"}],
            "skipped": [{"page": 1}],
            "batches": [{"batch_id": "b"}],
            "executed": [{"target_id": "t"}],
            "failed": [],
        }
        annotate_graph(graph, "scan_run")
        self.assertEqual("scan_run", graph["wave"])
        self.assertEqual("scan_run", graph["targets"][0]["wave"])
        self.assertEqual("scan_run", graph["batches"][0]["wave"])
        self.assertEqual("scan_run", graph["executed"][0]["wave"])

    def test_scheduler_profiles_change_batch_size(self):
        targets = [{
            "target_id": f"t{i}", "page": i, "bbox": None,
            "region_kind": "full_page", "source": "scan_run_fill",
            "priority": 1, "reason": "fill", "estimated_cost": 1000,
            "language": "chi_sim+eng", "psm": 6, "resolution_scale": 2.0,
            "status": "planned",
        } for i in range(1, 11)]
        policy = {
            "ocr_batch": {
                "max_tasks_per_batch": 4, "max_pixels_per_batch": 8_000_000,
                "profiles": {
                    "toc": {"max_tasks_per_batch": 4, "max_pixels_per_batch": 8_000_000},
                    "scan_run": {"max_tasks_per_batch": 8, "max_pixels_per_batch": 12_000_000},
                },
            },
        }
        scheduler = OcrBatchScheduler(policy)
        self.assertEqual(3, len(scheduler.schedule(targets, profile="toc")))
        self.assertEqual(2, len(scheduler.schedule(targets, profile="scan_run")))

    def test_scan_run_fill_is_one_full_page_graph(self):
        pages = [page(number, "扫描页") for number in range(1, 7)]
        coverage = analyze_document_coverage(pages)
        navigation = {
            "targets": [{
                "name": "附注", "pages": [3, 4, 5],
                "pdf_start_page": 3, "pdf_end_page": 5,
            }],
            "scan_runs": [ScanRun(
                run_id="SCAN-1", start_page=3, end_page=5,
                section="附注", status="confirmed", confidence=0.9,
            ).to_dict()],
        }
        graph = plan_ocr_graph(
            pages, coverage, navigation=navigation,
            sources={"scan_run_fill"}, wave="scan_run",
        )
        self.assertEqual([3, 4, 5], [item["page"] for item in graph["targets"]])
        self.assertTrue(all(item["region_kind"] == "full_page" for item in graph["targets"]))
        self.assertTrue(all(item["source"] == "scan_run_fill" for item in graph["targets"]))
        self.assertEqual("scan_run", graph["wave"])

    def test_previous_full_page_blocks_repeat_coverage_region(self):
        value = page(1, "资产负债表\n项目 2025年 2024年\n货币资金\n应收账款")
        coverage = analyze_document_coverage([value])
        previous = [{
            "target_id": "full", "page": 1, "bbox": None,
            "region_kind": "full_page", "source": "sparse_probe",
            "priority": 2, "reason": "probe", "estimated_cost": 1000,
            "language": "chi_sim+eng", "psm": 6, "resolution_scale": 2.0,
            "status": "executed",
        }]
        graph = plan_ocr_graph(
            [value], coverage, sources={"coverage"}, previous_targets=previous,
        )
        self.assertEqual(0, graph["target_count"])
        self.assertTrue(any(
            item.get("reason") == "page_already_fully_ocr_attempted"
            for item in graph["skipped"]
        ))

    def test_result_cache_prevents_repeat_ocr_for_same_target(self):
        clear_ocr_result_cache()
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            path.write_bytes(b"pdf")
            pages = [page(1)]
            coverage = analyze_document_coverage(pages)
            navigation = {"ocr": {"anchor_candidates": [1], "anchor_probes": [{
                "target": "资产负债表", "candidate_pages": [1], "confidence": 0.8,
            }]}}

            def fake_ocr(number):
                calls.append(number)
                return "合并资产负债表", 0.9, "ocr-test", []

            first = plan_ocr_graph(
                pages, coverage, navigation=navigation,
                sources={"anchor_probe"}, wave="bootstrap",
            )
            execute_ocr_graph(path, pages, first, ocr_page=fake_ocr)
            second = plan_ocr_graph(
                [page(1)], coverage, navigation=navigation,
                sources={"anchor_probe"}, wave="bootstrap",
            )
            execute_ocr_graph(path, [page(1)], second, ocr_page=fake_ocr)
        self.assertEqual([1], calls)
        self.assertEqual(1, second["execution"]["cache_hit_count"])


if __name__ == "__main__":
    unittest.main()
