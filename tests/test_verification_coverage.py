import unittest

from audit_core.contracts.results import ProcessingContext
from audit_core.facts import FactCollection
from audit_core.organizer import DataOrganizerProducer
from verification_fixtures import fact


def facts():
    return [
        fact("a", "甲", 60, row=1),
        fact("b", "乙", 40, row=2),
        fact("t", "合计", 100, row=3, role="total", components=["a", "b"]),
        fact("m", "货币资金", 50, row=10, note_reference="7"),
        fact("n1", "明细甲", 60, statement="附注", row=1,
             measure_role="note_detail", note_reference="7"),
        fact("n2", "明细乙", 40, statement="附注", row=2,
             measure_role="note_detail", note_reference="7"),
        fact("nt", "货币资金", 100, statement="附注", row=3, role="total",
             measure_role="note_total", note_reference="7",
             table_title="货币资金", source_type="CITED_NOTE",
             components=["n1", "n2"]),
    ]


def envelope():
    return DataOrganizerProducer(profile="achieve").produce(ProcessingContext(
        task_id="task",
        source={"id": "source", "name": "sample.pdf"},
        fact_collection=FactCollection(facts()),
    ))


class VerificationCoverageTests(unittest.TestCase):
    def test_generated_equals_candidates_per_level(self):
        levels = envelope().coverage["verification"]["levels"]
        for level in ("L1", "L3"):
            self.assertEqual(levels[level]["candidates"],
                             levels[level]["generated"])
        self.assertEqual(levels["L2"]["reference_needs"],
                         levels["L2"]["generated"])

    def test_achieve_does_not_write_semantic_ledger(self):
        coverage = envelope().coverage
        self.assertNotIn("reconciliation_items", coverage)
        self.assertNotIn("reconciliation_summary", coverage)
        self.assertEqual("achieve", coverage["verification"]["profile"])

    def test_unresolved_total_matches_level_sum(self):
        verification = envelope().coverage["verification"]
        self.assertEqual(
            sum(level["not_verifiable"] for level in verification["levels"].values()),
            verification["unresolved_total"],
        )

    def test_diagnostics_carry_levels_and_gap_reasons(self):
        organizer = envelope().diagnostics["organizer"]
        self.assertEqual({"L1", "L2", "L3"},
                         set(organizer["verification"]["levels"]))
        self.assertIsInstance(organizer["verification"]["gap_reasons"], dict)
        self.assertEqual(0, organizer["relation_gap_count"])
        self.assertEqual(
            len(facts()), organizer["observed_fact_count"]
        )

    def test_fact_readiness_counts_and_candidate_gaps_are_exposed(self):
        coverage = envelope().coverage
        readiness = coverage["fact_readiness"]
        self.assertEqual(7, readiness["observed_fact_count"])
        self.assertEqual(7, readiness["structure_ready_fact_count"])
        self.assertEqual(7, readiness["semantic_ready_fact_count"])
        self.assertEqual(7, readiness["rule_ready_fact_count"])
        for level in ("L1", "L3"):
            metrics = coverage["verification"]["levels"][level]
            self.assertIn("candidate_not_found", metrics)
            self.assertIn("structure_incomplete", metrics)
            self.assertIn("not_applicable", metrics)


if __name__ == "__main__":
    unittest.main()
