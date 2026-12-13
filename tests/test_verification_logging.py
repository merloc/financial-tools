import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from application.task_logging import task_log_summary
from application.diagnostic_service import diagnostic_log
from audit_core.contracts.results import ProcessingContext
from audit_core.facts import FactCollection
from audit_core.organizer import DataOrganizerProducer
from observability.contracts import safe_data
from verification_fixtures import fact


class MemoryEmitter:
    def __init__(self):
        self.events = []

    def emit(self, event_type, message="", *, level=None, data=None,
             duration_seconds=None):
        self.events.append({"event_type": event_type, "data": dict(data or {})})

    def error(self, exc, *, code="UNEXPECTED_ERROR"):
        raise exc


def achieve_facts():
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


def achieve_envelope(emitter=None):
    return DataOrganizerProducer(profile="achieve").produce(ProcessingContext(
        task_id="task",
        source={"id": "source", "name": "sample.pdf"},
        fact_collection=FactCollection(achieve_facts()),
    ), emitter=emitter)


def achieve_gap_envelope(emitter):
    return DataOrganizerProducer(profile="achieve").produce(ProcessingContext(
        task_id="task",
        source={"id": "source", "name": "sample.pdf"},
        fact_collection=FactCollection([
            fact("a", "甲", 60, row=1),
            fact("t", "合计", 100, row=2, role="total"),
        ]),
    ), emitter=emitter)


class VerificationLoggingTests(unittest.TestCase):
    def test_achieve_logs_plan_and_exactly_three_levels(self):
        emitter = MemoryEmitter()
        achieve_envelope(emitter)
        kinds = [event["event_type"] for event in emitter.events]
        self.assertEqual(1, kinds.count("analysis.execution_plan_selected"))
        self.assertEqual(
            3, kinds.count("analysis.verification_level_completed"),
        )
        self.assertNotIn("analysis.check_group_completed", kinds)
        l2 = next(
            event["data"] for event in emitter.events
            if event["event_type"] == "analysis.verification_level_completed"
            and event["data"]["check_level"] == "L2"
        )
        self.assertEqual(1, l2["reference_need_count"])
        self.assertEqual(1, l2["matched_count"])

    def test_safe_data_keeps_new_verification_keys(self):
        data = safe_data({
            "execution_profile": "achieve",
            "check_level": "L2",
            "reference_need_count": 3,
            "matched_count": 2,
            "l1_check_count": 1,
            "verification_unresolved_total": 4,
            "unknown_private_field": "must be dropped",
        })
        self.assertEqual("achieve", data["execution_profile"])
        self.assertEqual(3, data["reference_need_count"])
        self.assertEqual(4, data["verification_unresolved_total"])
        self.assertNotIn("unknown_private_field", data)

    def test_achieve_diagnostics_keep_compat_counters(self):
        organizer = achieve_envelope().diagnostics["organizer"]
        self.assertEqual(1, organizer["numeric_check_count"])
        self.assertEqual(2, organizer["note_check_count"])
        self.assertEqual(1, organizer["note_internal_check_count"])
        self.assertEqual(0, organizer["movement_check_count"])
        self.assertEqual(0, organizer["relation_gap_count"])

    def test_achieve_source_basis_and_gap_events_are_aggregated(self):
        emitter = MemoryEmitter()
        envelope = achieve_gap_envelope(emitter)
        levels = envelope.coverage["verification"]["levels"]
        events = Counter(event["event_type"] for event in emitter.events)
        self.assertEqual(
            sum(len(levels[level]["component_sources"])
                for level in ("L1", "L3")),
            events["analysis.structural_source_summarized"],
        )
        self.assertEqual(
            len(levels["L2"]["match_basis"]),
            events["analysis.note_match_basis_summarized"],
        )
        self.assertEqual(
            sum(len(levels[level]["gaps_by_reason"]) for level in levels),
            events["analysis.verification_gap_summarized"],
        )
        self.assertLessEqual(len(emitter.events), 12)

    def test_diagnostic_log_includes_levels_and_profile(self):
        envelope = achieve_envelope()
        task = {
            "id": "task",
            "files": [{
                "id": "source", "name": "sample.pdf", "status": "done",
                "result_envelope": envelope.to_dict(),
            }],
        }
        text = diagnostic_log(task, current_version="v1", generated_at="now")
        payload = json.loads(text[text.index("{"):])
        item = payload["files"][0]
        self.assertEqual("achieve", item["execution_profile"])
        self.assertEqual({"L1": 1, "L2": 1, "L3": 1}, item["checks_by_level"])
        self.assertEqual(["L1", "L2", "L3"],
                         list(item["verification"]["levels"]))
        self.assertTrue(all(row["level"] for row in item["generated_checks"]))

    def test_task_log_summary_aggregates_levels(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "task" / "logs"
            directory.mkdir(parents=True)
            events = [
                {
                    "event_type": "analysis.summary",
                    "context": {"file_id": "f1"},
                    "data": {
                        "execution_profile": "achieve",
                        "l1_check_count": 2,
                        "l2_check_count": 3,
                        "l3_check_count": 1,
                        "verification_unresolved_total": 4,
                    },
                },
            ]
            (directory / "events.jsonl").write_text(
                "\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n",
                encoding="utf-8",
            )
            summary = task_log_summary(Path(tmp), "task")
        self.assertEqual("achieve", summary["last_execution_profile"])
        self.assertEqual({"L1": 2, "L2": 3, "L3": 1},
                         summary["verification_level_totals"])
        self.assertEqual(4, summary["verification_unresolved_total"])


if __name__ == "__main__":
    unittest.main()
