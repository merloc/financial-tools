import unittest
from unittest.mock import patch

from audit_core.contracts.results import ProcessingContext
from audit_core.facts import FactCollection
from audit_core.organizer import DataOrganizerProducer
from audit_core.organizer.verification.plan import (
    ACHIEVE_PLAN,
    create_plan,
)
from verification_fixtures import fact


def facts():
    return [
        fact("a", "甲", 60, row=1),
        fact("b", "乙", 40, row=2),
        fact("t", "合计", 100, row=3, role="total", components=["a", "b"]),
    ]


def produce(profile):
    return DataOrganizerProducer(profile=profile).produce(ProcessingContext(
        task_id="task",
        source={"id": "source", "name": "sample.pdf"},
        fact_collection=FactCollection(facts()),
    ))


class ExecutionStrategyTests(unittest.TestCase):
    def test_achieve_plan_has_exactly_three_producers(self):
        self.assertEqual(("L1", "L2", "L3"), ACHIEVE_PLAN.levels)

    def test_duplicate_and_unknown_levels_rejected(self):
        with self.assertRaises(ValueError):
            create_plan("dup", ("L1", "L1"))
        with self.assertRaises(ValueError):
            create_plan("unknown", ("REL",))

    def test_achieve_does_not_call_relations_or_load_catalog(self):
        with patch(
            "audit_core.organizer.rules.executor.evaluate_relations",
            side_effect=AssertionError("relations must not run"),
        ), patch(
            "audit_core.organizer.rules.executor.evaluate_movements",
            side_effect=AssertionError("movements must not run"),
        ), patch(
            "audit_core.organizer.verification.strategy.load_reconciliation_items",
            side_effect=AssertionError("semantic catalog must not load"),
        ):
            envelope = produce("achieve")
        self.assertEqual("achieve", envelope.metadata["execution_profile"])
        self.assertTrue(envelope.checks)
        self.assertTrue(all(check.check_level for check in envelope.checks))
        self.assertNotIn("reconciliation_items", envelope.coverage)
        levels = envelope.coverage["verification"]["levels"]
        self.assertEqual(1, levels["L1"]["generated"])
        self.assertEqual(0, levels["L1"]["not_verifiable"])

    def test_achieve_profile_is_default(self):
        envelope = produce(None)
        self.assertEqual("achieve", envelope.metadata["execution_profile"])
        self.assertNotIn("reconciliation_items", envelope.coverage)
        self.assertIn("verification", envelope.coverage)

    def test_legacy_profile_remains_explicitly_selectable(self):
        envelope = produce("legacy")
        self.assertEqual("legacy", envelope.metadata["execution_profile"])
        self.assertIn("reconciliation_items", envelope.coverage)

    def test_achieve_execution_plan_metadata(self):
        envelope = produce("achieve")
        organizer = envelope.diagnostics["organizer"]
        self.assertEqual("achieve", organizer["execution_profile"])
        self.assertEqual([], organizer["rule_ledger"])
        self.assertEqual(1, organizer["numeric_check_count"])
        self.assertEqual(0, organizer["note_check_count"])
        self.assertEqual(0, organizer["note_internal_check_count"])
        self.assertEqual(0, organizer["movement_check_count"])
        self.assertEqual(0, organizer["relation_gap_count"])

    def test_achieve_reports_l1_l2_l3_progress(self):
        events = []
        producer = DataOrganizerProducer(profile="achieve")
        producer.set_progress(events.append)
        producer.produce(ProcessingContext(
            task_id="task",
            source={"id": "source", "name": "sample.pdf"},
            fact_collection=FactCollection(facts()),
        ))
        self.assertEqual(
            ["L1", "L1", "L2", "L2", "L3", "L3"],
            [event["level"] for event in events],
        )
        self.assertEqual(
            ["start", "finish", "start", "finish", "start", "finish"],
            [event["phase"] for event in events],
        )


if __name__ == "__main__":
    unittest.main()
