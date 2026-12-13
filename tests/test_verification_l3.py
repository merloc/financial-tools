import unittest

from audit_core.facts import FactCollection
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.verification.executor import VerificationExecutor
from audit_core.organizer.verification.plan import create_plan
from audit_core.organizer.verification.structure import build_structural_evaluation
from verification_fixtures import fact


def run_l3(facts):
    evaluation = build_structural_evaluation(
        FactBook(FactCollection(facts)), source_id="s", source_name="sample.pdf",
    )
    return VerificationExecutor(create_plan("l3", ("L3",))).execute(evaluation)


class L3ProducerTests(unittest.TestCase):
    def test_l3_note_total_equals_details(self):
        run = run_l3([
            fact("n1", "明细甲", 60, statement="附注", row=1, measure_role="note_detail"),
            fact("n2", "明细乙", 40, statement="附注", row=2, measure_role="note_detail"),
            fact(
                "nt", "合计", 100, statement="附注", row=3, role="total",
                measure_role="note_total", components=["n1", "n2"],
                note_reference="7",
            ),
        ])
        check = run.checks[0]
        self.assertEqual("L3", check.check_level)
        self.assertEqual("附注内部勾稽", check.category)
        self.assertEqual("一致", check.conclusion)

    def test_l3_single_component_is_not_applicable(self):
        run = run_l3([
            fact("n1", "明细", 60, statement="附注", row=1, measure_role="note_detail"),
            fact(
                "nt", "合计", 60, statement="附注", row=2, role="total",
                measure_role="note_total", components=["n1"], note_reference="7",
            ),
        ])
        self.assertEqual([], run.checks)
        self.assertEqual(
            1, run.level_metrics["L3"]["single_component_not_applicable"],
        )


if __name__ == "__main__":
    unittest.main()
