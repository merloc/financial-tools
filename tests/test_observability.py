import json
import tempfile
import unittest
from pathlib import Path

from observability import LogContext, LoggingFactory
from observability.contracts import LogEvent, LogLevel
from observability.resource import sample_resources
from observability.session import LogSession
from observability.sinks import CompositeSink, MemorySink
from observability.contracts import emit_safely


class ObservabilityTests(unittest.TestCase):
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
