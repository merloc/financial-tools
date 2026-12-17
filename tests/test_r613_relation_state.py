import unittest

from audit_core.organizer.pipeline import _formal_check_metrics
from audit_core.organizer.relation_ledger_builder import build_table_relation_summary


class R613RelationStateTests(unittest.TestCase):
    def test_relation_states_separate_checks_from_fact_needs(self):
        summary = build_table_relation_summary(
            source_id="src",
            source_name="sample.pdf",
            family_count=1,
            main_tables=[],
            table_total_checks=[{"status": "passed"}, {"status": "not_verifiable"}],
            usage=[
                {
                    "reference_need_id": "path-1",
                    "fact_need_id": "fact-1",
                    "resolution_status": "resolved",
                    "comparison_status": "passed",
                    "note_family_ids": ["note-1"],
                },
                {
                    "reference_need_id": "path-2",
                    "fact_need_id": "fact-2",
                    "resolution_status": "resolved",
                    "comparison_status": "not_verifiable",
                    "note_family_ids": ["note-1"],
                },
            ],
            main_note_checks=[{"status": "passed"}],
            note_internal=[{"status": "failed"}, {"status": "not_verifiable"}],
            gap_rows=[],
        )

        self.assertEqual({
            "candidate": 2,
            "eligible": 2,
            "executed": 1,
            "passed": 1,
            "failed": 0,
            "not_verifiable": 1,
            "not_applicable": 0,
            "status": "ok",
        }, summary["main_note_check_state_counts"])
        self.assertEqual({
            "required": 2,
            "resolved": 1,
            "not_verifiable": 1,
            "resolution_rate": 0.5,
            "status": "ok",
        }, summary["main_note_fact_need_state_counts"])
        self.assertEqual(1, summary["main_note_not_verifiable_count"])
        self.assertEqual(1, summary["table_total_check_state_counts"]["executed"])
        self.assertEqual(1, summary["note_sum_check_state_counts"]["executed"])
        self.assertEqual("R6.1.3-1", summary["check_metric_contract_version"])
        self.assertEqual("R6.2.0-1", summary["state_domain_contract_version"])
        self.assertEqual(
            summary["main_note_check_state_counts"],
            summary["state_domains"]["main_note_relation_rows"],
        )
        self.assertEqual(
            summary["main_note_fact_need_state_counts"],
            summary["state_domains"]["main_note_fact_needs"],
        )
        self.assertEqual(
            summary["table_total_check_state_counts"],
            summary["state_domains"]["main_table_total_checks"],
        )
        self.assertEqual(
            summary["note_sum_check_state_counts"],
            summary["state_domains"]["note_internal_checks"],
        )

    def test_empty_relation_domains_are_invalid_not_ok(self):
        summary = build_table_relation_summary(
            source_id="src",
            source_name="empty.pdf",
            family_count=0,
            main_tables=[],
            table_total_checks=[],
            usage=[],
            main_note_checks=[],
            note_internal=[],
            gap_rows=[],
        )

        self.assertEqual("invalid", summary["main_note_check_state_counts"]["status"])
        self.assertEqual("invalid", summary["main_note_fact_need_state_counts"]["status"])
        self.assertEqual("invalid", summary["table_total_check_state_counts"]["status"])
        self.assertEqual("invalid", summary["note_sum_check_state_counts"]["status"])
        self.assertEqual("invalid", summary["state_domains"]["main_note_relation_rows"]["status"])
        self.assertEqual("invalid", summary["state_domains"]["main_note_fact_needs"]["status"])
        self.assertEqual("invalid", summary["state_domains"]["main_table_total_checks"]["status"])
        self.assertEqual("invalid", summary["state_domains"]["note_internal_checks"]["status"])

    def test_formal_checks_have_their_own_state_domain(self):
        self.assertEqual({
            "contract_version": "R6.1.3-1",
            "generated": 0,
            "eligible": 0,
            "executed": 0,
            "passed": 0,
            "failed": 0,
            "not_verifiable": 0,
            "not_applicable": 0,
            "reference_not_applicable": 0,
            "source_not_disclosed": 0,
            "status": "invalid",
            "conclusion_counts": {},
        }, _formal_check_metrics([]))


if __name__ == "__main__":
    unittest.main()
