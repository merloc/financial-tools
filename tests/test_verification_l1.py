import unittest

from audit_core.facts import FactCollection
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.verification.executor import VerificationExecutor
from audit_core.organizer.verification.plan import create_plan
from audit_core.organizer.verification.structure import build_structural_evaluation
from verification_fixtures import fact


def run_l1(facts):
    evaluation = build_structural_evaluation(
        FactBook(FactCollection(facts)), source_id="s", source_name="sample.pdf",
    )
    return VerificationExecutor(create_plan("l1", ("L1",))).execute(evaluation)


class L1ProducerTests(unittest.TestCase):
    def test_l1_total_equals_leaf_details(self):
        run = run_l1([
            fact("a", "甲", 60, row=1),
            fact("b", "乙", 40, row=2),
            fact("t", "合计", 100, row=3, role="total", components=["a", "b"]),
        ])
        check = run.checks[0]
        self.assertEqual("L1", check.check_level)
        self.assertEqual("一致", check.conclusion)
        self.assertEqual("100", check.calculated)
        self.assertEqual(1, run.level_metrics["L1"]["generated"])
        self.assertEqual(1, run.level_metrics["L1"]["candidates"])

    def test_l1_missing_component_is_not_verifiable(self):
        run = run_l1([
            fact("a", "甲", 60, row=1),
            fact("t", "合计", 100, row=2, role="total"),
        ])
        self.assertEqual("无法核对", run.checks[0].conclusion)
        self.assertEqual("component_missing", run.checks[0].resolution_status)
        self.assertEqual(1, len(run.gaps))

    def test_l1_declared_and_inferred_sources(self):
        run = run_l1([
            fact("a", "甲", 60, row=1),
            fact("b", "乙", 40, row=2),
            fact("t", "合计", 100, row=3, role="total", components=["a", "b"]),
        ])
        self.assertEqual({"declared": 1}, run.level_metrics["L1"]["component_sources"])


if __name__ == "__main__":
    unittest.main()
