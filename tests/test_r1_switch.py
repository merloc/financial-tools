import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

from audit_core.extraction.coverage import load_extraction_policy
from audit_core.extraction.preparation import prepare_document
from audit_core.extraction.r1_acceptance import compare_r1_runs
from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from decimal import Decimal


def text_page(number):
    text = "项目 2025年 2024年\n货币资金 1,000 900\n应收账款 500 400"
    return {
        "page": number, "text": text, "raw": text, "method": "pdf-text",
        "confidence": 0.95, "width": 600, "height": 800, "words": [],
    }


def blocked_fact():
    return AmountFact(
        id="blocked", document_sha256="sha", raw_amount="100",
        value=Decimal("100"), page=1, location="test", entity="issuer",
        scope="合并", concept_id="cash", period=Period("as_of", as_of="2024-12-31"),
        measure_role="reported_amount", currency="人民币", unit="百万元",
        source_type="TEST",
        evidence={
            "statement_type": "资产负债表", "note_reference": "",
            "context_kind": "unknown", "context_path": [],
        },
    )


class R1SwitchTests(unittest.TestCase):
    def test_r1_policy_exposes_rollback_flags(self):
        policy = load_extraction_policy()
        flags = policy["r1"]
        for name in (
            "structure_tree_enabled", "toc_anchor_calibration_enabled",
            "scan_run_detection_enabled", "ocr_wave_planner_enabled",
            "table_context_inheritance_enabled", "note_link_enabled",
        ):
            self.assertIsInstance(flags[name], bool)
        self.assertEqual(4, policy["ocr_planning"]["max_regular_ocr_waves"])

    def test_context_gate_can_be_disabled_for_rollback(self):
        collection = FactCollection(facts=[blocked_fact()])
        enabled = FactBook(collection, enforce_context_gate=True)
        disabled = FactBook(collection, enforce_context_gate=False)
        self.assertEqual(0, len(enabled.facts))
        self.assertEqual(1, len(disabled.facts))

    def test_switches_disable_structure_and_sparse_ocr(self):
        policy = load_extraction_policy()
        policy = {**policy, "r1": {
            **policy["r1"],
            "structure_tree_enabled": False,
            "toc_anchor_calibration_enabled": False,
            "scan_run_detection_enabled": False,
        }}
        pages = [text_page(number) for number in range(1, 21)]
        navigation_data = {
            "toc_pages": [], "targets": [{
                "name": "资产负债表", "pages": [10, 11, 12],
                "pdf_start_page": 10, "pdf_end_page": 12,
                "estimated_pdf_page": 10, "verified_pdf_page": 10,
                "status": "verified", "anchor_confidence": 0.9,
                "anchor_candidates": [],
            }],
            "ocr": {},
        }
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            document = fitz.open()
            document.new_page()
            document.save(path)
            document.close()
            with patch(
                "audit_core.extraction.preparation.load_extraction_policy",
                return_value=policy,
            ), patch(
                "audit_core.extraction.preparation.locate_report",
                return_value=navigation_data,
            ):
                prepared = prepare_document(
                    path,
                    extract_fn=lambda *args, **kwargs: [dict(item) for item in pages],
                    ocr_page=lambda number: calls.append(number) or ("", 0, "ocr", []),
                )
        self.assertEqual({}, prepared.structure)
        self.assertEqual([], prepared.scan_runs)
        self.assertEqual([], calls)

    def test_dual_run_approves_no_regression_and_zero_errors(self):
        decision = compare_r1_runs(
            {
                "fact_count": 100, "check_count": 20, "note_fact_count": 50,
                "ocr_process_starts": 20,
            },
            {
                "fact_count": 105, "check_count": 20, "note_fact_count": 53,
                "ocr_process_starts": 8, "high_confidence_error_count": 0,
                "structure_status": "final",
            },
            min_checks=20,
        )
        self.assertTrue(decision["approved"])
        self.assertEqual([], decision["reasons"])

    def test_dual_run_rejects_check_loss_and_errors(self):
        decision = compare_r1_runs(
            {"fact_count": 100, "check_count": 20, "note_fact_count": 50},
            {
                "fact_count": 100, "check_count": 19, "note_fact_count": 50,
                "high_confidence_error_count": 1, "structure_status": "provisional",
            },
            min_checks=20,
        )
        self.assertFalse(decision["approved"])
        self.assertIn("check_count_regressed", decision["reasons"])
        self.assertIn("minimum_checks_not_met", decision["reasons"])
        self.assertIn("high_confidence_errors", decision["reasons"])
        self.assertIn("structure_not_final", decision["reasons"])

    def test_dual_run_rejects_invalid_ranges_index_targets_and_pseudo_tables(self):
        decision = compare_r1_runs(
            {
                "fact_count": 100, "check_count": 20, "note_fact_count": 50,
                "note_period_binding_rate": 0.5,
            },
            {
                "fact_count": 110, "check_count": 22, "note_fact_count": 60,
                "invalid_range_count": 1,
                "financial_statement_index_false_target_count": 1,
                "note_range_truncation_count": 1,
                "pseudo_table_count": 2,
                "note_period_binding_rate": 0.4,
                "structure_status": "final",
            },
            min_checks=20,
        )
        self.assertFalse(decision["approved"])
        self.assertIn("invalid_ranges", decision["reasons"])
        self.assertIn("financial_statement_index_false_targets", decision["reasons"])
        self.assertIn("note_range_truncations", decision["reasons"])
        self.assertIn("pseudo_tables", decision["reasons"])
        self.assertIn("note_period_binding_regressed", decision["reasons"])


if __name__ == "__main__":
    unittest.main()
