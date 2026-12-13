import unittest

from audit_core.facts import FactCollection
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.verification.executor import VerificationExecutor
from audit_core.organizer.verification.plan import create_plan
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


if __name__ == "__main__":
    unittest.main()
