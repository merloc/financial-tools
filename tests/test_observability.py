import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from application.processing.analysis_stage import AnalysisStage
from audit_core.contracts.results import UnifiedResultEnvelope
from observability import LogContext, LoggingFactory
from observability.contracts import LogEvent, LogLevel, safe_data
from observability.resource import sample_resources
from observability.session import LogSession
from observability.sinks import CompositeSink, MemorySink
from observability.contracts import emit_safely


class ObservabilityTests(unittest.TestCase):
    def test_analysis_summary_logs_table_counts_and_locations(self):
        class CaptureEmitter:
            def __init__(self):
                self.data = {}

            def emit(self, event_type, message="", *, data=None, **kwargs):
                if event_type == "analysis.summary":
                    self.data = dict(data or {})

        emitter = CaptureEmitter()
        report = {
            "main_statement_tables": [
                {
                    "statement_type": "资产负债表",
                    "scope": "合并",
                    "page_ranges": [[10, 11]],
                    "identity_status": "verified",
                },
                {
                    "statement_type": "利润表",
                    "scope": "母公司",
                    "page_ranges": [[20, 20]],
                    "identity_status": "candidate",
                },
            ],
            "table_verification_summary": [
                {
                    "table_family_id": "NOTE-1",
                    "table_role": "note",
                    "statement_type": "附注",
                    "scope": "合并",
                    "page_ranges": [[30, 31]],
                },
                {
                    "table_family_id": "NOTE-2",
                    "table_role": "note",
                    "statement_type": "附注",
                    "scope": "合并",
                    "page_ranges": [[40, 40]],
                },
            ],
            "main_note_usage_ledger": [
                {
                    "note_family_id": "NOTE-1",
                    "resolution_status": "resolved",
                },
            ],
            "summary": {
                "main_note_reference_count": 0,
                "main_note_resolved_count": 0,
                "main_note_ambiguous_count": 0,
                "main_note_missing_count": 0,
                "main_note_fact_need_count": 2,
                "main_note_fact_need_unresolved_count": 1,
            },
        }
        envelope = UnifiedResultEnvelope(
            source={"id": "src", "name": "sample.pdf"},
            diagnostics={"organizer": {
                "table_relations": report,
                "unique_note_need_unresolved_count": 1,
                "main_fact_note_link_gap_count": 3,
                "note_link_gap_count": 3,
            }},
            coverage={"status": "COVERED"},
        )
        generic = SimpleNamespace(
            pages=[], amount_cells=[], pending_items=[], tables=[],
            diagnostics={"grid": {}},
        )
        collection = SimpleNamespace(
            pending=[], facts=[], diagnostics={"main_fact_count": 0},
        )

        AnalysisStage.emit_summary(
            {"id": "src"}, generic, collection, envelope, emitter,
        )
        data = safe_data(emitter.data)

        self.assertEqual(2, data["extracted_main_table_count"])
        self.assertEqual(1, data["known_main_table_count"])
        self.assertEqual(2, data["extracted_note_table_count"])
        self.assertEqual(1, data["linked_note_table_count"])
        self.assertEqual(0, data["main_note_reference_count"])
        self.assertEqual(1, data["unique_note_need_unresolved_count"])
        self.assertEqual(3, data["main_fact_note_link_gap_count"])
        self.assertEqual(3, data["note_link_gap_count"])
        self.assertEqual(2, data["main_note_fact_need_count"])
        self.assertEqual(1, data["main_note_fact_need_unresolved_count"])
        self.assertIn("资产负债表:合并:p.10-11", data["main_table_locations"])
        self.assertIn("附注:合并:p.30-31", data["note_table_locations"])
        self.assertIn("附注:合并:p.30-31", data["linked_note_table_locations"])

    def test_safe_emitter_failure_and_debug_filter(self):
        class FailingEmitter:
            def emit(self, *args, **kwargs):
                raise OSError("sink unavailable")

        emit_safely(FailingEmitter(), "analysis.summary", data={"fact_count": 1})
        sink = MemorySink()
        session = LogSession(LogContext(), sink)
        emit_safely(session, "extraction.page_sample", level=LogLevel.DEBUG,
                    data={"page": 1, "method": "ocr"})
        session.close()
        self.assertEqual([], sink.events)

    def test_context_schema_filter_and_error_location(self):
        sink = MemorySink()
        session = LogSession(LogContext(service="batch", run_id="run"), sink)
        child = session.child(file_id="file", relative_path="report.pdf")
        child.emit("run.file_started", data={"fact_count": 3, "body": "private report text"})
        child.emit("debug", level=LogLevel.DEBUG)
        try:
            raise ValueError("bad input")
        except ValueError as exc:
            child.error(exc, code="BAD_INPUT")
        session.close()
        self.assertEqual(2, len(sink.events))
        first = sink.events[0].to_dict()
        self.assertEqual(1, first["schema_version"])
        self.assertEqual("file", first["context"]["file_id"])
        self.assertNotIn("body", first["data"])
        error = sink.events[1].to_dict()["error"]
        self.assertEqual("test_observability", error["module"])
        self.assertEqual("test_context_schema_filter_and_error_location", error["function"])
        self.assertGreater(error["line"], 0)
        self.assertIn("ValueError", error["stack"])

    def test_sink_failure_isolated_and_queue_flushes(self):
        class BrokenSink:
            def write(self, event):
                raise OSError("disk failed")

            def close(self):
                pass

        memory = MemorySink()
        combined = CompositeSink(BrokenSink(), memory)
        session = LogSession(LogContext(), combined, capacity=2)
        for index in range(100):
            session.emit("metric", data={"count": index})
        session.close()
        self.assertGreater(session.status["dropped_count"], 0)
        self.assertEqual(len(memory.events), combined.failures)
        self.assertGreater(len(memory.events), 0)

    def test_factory_writes_all_files_and_reports_init_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = LoggingFactory().create(mode="batch", output_dir=root, run_id="run")
            self.assertTrue(state.writable)
            state.session.emit("run.started")
            state.session.emit("resource.sample", data=sample_resources(root))
            try:
                raise RuntimeError("failed")
            except RuntimeError as exc:
                state.session.error(exc)
            state.session.close()
            logs = root / "logs"
            for name in ("events.jsonl", "errors.jsonl", "metrics.jsonl",
                         "runtime.log", "batch.log"):
                self.assertTrue((logs / name).is_file())
            events = [json.loads(line) for line in (logs / "events.jsonl").read_text().splitlines()]
            self.assertEqual(["run.started", "resource.sample", "error.raised"],
                             [event["event_type"] for event in events])
            blocked = root / "blocked"
            blocked.write_text("x")
            failed = LoggingFactory().create(mode="batch", output_dir=blocked, run_id="run")
            self.assertFalse(failed.writable)
            failed.session.emit("run.started")
            failed.session.close()


if __name__ == "__main__":
    unittest.main()
