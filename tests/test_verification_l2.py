import unittest
from dataclasses import replace

from audit_core.facts import FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.verification.executor import VerificationExecutor
from audit_core.organizer.verification.plan import create_plan
from audit_core.organizer.verification.projection import summarize_level
from audit_core.organizer.verification.structure import build_structural_evaluation
from verification_fixtures import fact


def run_l2(facts):
    evaluation = build_structural_evaluation(
        FactBook(FactCollection(facts)), source_id="s", source_name="sample.pdf",
    )
    return VerificationExecutor(create_plan("l2", ("L2",))).execute(evaluation)


class L2ProducerTests(unittest.TestCase):
    def test_l2_unique_target_passes(self):
        run = run_l2([
            fact("m", "货币资金", 50, row=1, note_reference="7"),
            fact(
                "n", "货币资金", 50, statement="附注", row=1,
                measure_role="note_total", note_reference="7",
                table_title="货币资金", source_type="CITED_NOTE",
            ),
        ])
        check = run.checks[0]
        self.assertEqual("L2", check.check_level)
        self.assertEqual("一致", check.conclusion)
        self.assertEqual("exact_key", check.metadata["match_basis"])
        self.assertEqual(1, run.level_metrics["L2"]["matched"])

    def test_l2_multiple_targets_is_not_verifiable(self):
        run = run_l2([
            fact("m", "货币资金", 50, row=1, note_reference="7"),
            fact(
                "n1", "货币资金", 50, statement="附注", row=1,
                measure_role="note_total", note_reference="7",
                table_title="货币资金", source_type="CITED_NOTE",
            ),
            fact(
                "n2", "货币资金", 51, statement="附注", row=2,
                measure_role="note_total", note_reference="7",
                table_title="货币资金", source_type="CITED_NOTE",
            ),
        ])
        self.assertEqual("无法核对", run.checks[0].conclusion)
        self.assertEqual("MULTIPLE_TARGETS", run.checks[0].resolution_status)
        self.assertEqual(1, len(run.gaps))

    def test_l2_every_need_has_one_check_and_prebound_is_deduped(self):
        run = run_l2([
            fact("m", "货币资金", 50, row=1, note_reference="7"),
            fact(
                "n", "货币资金", 50, statement="附注", row=1,
                measure_role="note_total", note_reference="7",
                table_title="货币资金", source_type="CITED_NOTE",
                note_links=[{"main_fact_id": "m"}],
            ),
        ])
        self.assertEqual(1, len(run.checks))
        self.assertEqual(1, run.level_metrics["L2"]["reference_needs"])
        self.assertEqual(
            run.level_metrics["L2"]["generated"],
            run.level_metrics["L2"]["reference_needs"],
        )

    def test_l2_quality_metrics_expose_period_and_ref_coverage(self):
        main_resolved = fact(
            "m-resolved", "货币资金", 50, row=1, note_reference="7",
        )
        note_resolved = fact(
            "n-resolved", "货币资金", 50, statement="附注", row=1,
            measure_role="note_total", note_reference="7",
            table_title="货币资金", source_type="CITED_NOTE",
        )
        main_period = fact(
            "m-period", "货币资金", 50, row=2, note_reference="8",
        )
        note_period = replace(fact(
            "n-period", "货币资金", 50, statement="附注", row=1,
            measure_role="note_total", note_reference="8",
            table_title="货币资金", source_type="CITED_NOTE",
        ), period=Period("as_of", as_of="2024-12-31"))
        main_multi = fact(
            "m-multi", "货币资金", 50, row=3, note_reference="9",
        )
        note_multi_a = fact(
            "n-multi-a", "货币资金", 50, statement="附注", row=1,
            measure_role="note_total", note_reference="9",
            table_title="货币资金", source_type="CITED_NOTE",
        )
        note_multi_b = fact(
            "n-multi-b", "货币资金", 51, statement="附注", row=2,
            measure_role="note_total", note_reference="9",
            table_title="货币资金", source_type="CITED_NOTE",
        )
        main_title = fact(
            "m-title", "货币资金", 50, row=4, note_reference="11",
        )
        note_title = fact(
            "n-title", "其他项目", 50, statement="附注", row=1,
            measure_role="note_total", note_reference="11",
            table_title="其他应付款", source_type="CITED_NOTE",
        )
        main_missing = fact(
            "m-missing", "货币资金", 50, row=5, note_reference="10",
        )
        unbound_note = fact(
            "n-unbound", "无注号", 10, statement="附注", row=1,
            measure_role="note_detail", source_type="CITED_NOTE",
        )

        run = run_l2([
            main_resolved, note_resolved,
            main_period, note_period,
            main_multi, note_multi_a, note_multi_b,
            main_title, note_title,
            main_missing, unbound_note,
        ])
        metrics = run.level_metrics["L2"]

        self.assertEqual(5, metrics["main_note_ref_count"])
        self.assertAlmostEqual(5 / 6, metrics["note_fact_ref_coverage"])
        self.assertEqual(1, metrics["note_ref_missing_count"])
        self.assertEqual(4, metrics["note_target_candidate_count"])
        self.assertEqual(1, metrics["period_lane_missing_count"])
        self.assertEqual(1, metrics["title_identity_conflict_count"])
        self.assertEqual(1, metrics["multiple_target_count"])
        self.assertAlmostEqual(0.25, metrics["unique_target_resolution_rate"])

        summary = summarize_level(run.checks, "L2", metrics)
        for key in (
            "main_note_ref_count",
            "note_fact_ref_coverage",
            "note_ref_missing_count",
            "note_target_candidate_count",
            "period_lane_missing_count",
            "title_identity_conflict_count",
            "multiple_target_count",
            "unique_target_resolution_rate",
        ):
            self.assertIn(key, summary)
        self.assertAlmostEqual(0.25, summary["unique_target_resolution_rate"])


if __name__ == "__main__":
    unittest.main()
