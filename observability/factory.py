"""Create a complete local log session without import-time side effects."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .contracts import LogContext
from .session import LogSession
from .sinks import BatchTextSink, CompositeSink, JsonlSink, MemorySink, NullSink, TextSink


@dataclass
class LoggingState:
    session: LogSession
    writable: bool
    error: str = ""


class LoggingFactory:
    def create(self, *, mode: str, output_dir: str | Path | None, run_id: str,
               version: str = "", task_id: str = "",
               memory_sink: MemorySink | None = None) -> LoggingState:
        context = LogContext(service=mode, run_id=run_id, task_id=task_id, version=version)
        if memory_sink is not None:
            return LoggingState(LogSession(context, memory_sink), True)
        if output_dir is None:
            return LoggingState(LogSession(context, NullSink()), False, "no output directory")
        directory = Path(output_dir) / "logs"
        sinks = []
        try:
            directory.mkdir(parents=True, exist_ok=True)
            for name, kind in (("events.jsonl", ""), ("errors.jsonl", "error"),
                               ("metrics.jsonl", "metric")):
                sinks.append(JsonlSink(directory / name, only=kind))
            sinks.append(TextSink(directory / "runtime.log"))
            if mode == "batch":
                sinks.append(BatchTextSink(directory / "batch.log"))
            return LoggingState(LogSession(context, CompositeSink(*sinks)), True)
        except OSError as exc:
            for sink in sinks:
                sink.close()
            return LoggingState(LogSession(context, NullSink()), False, str(exc))
