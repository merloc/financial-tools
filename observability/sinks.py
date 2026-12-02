"""Minimal log destinations; every file is append-only during a run."""
from __future__ import annotations

import json
from pathlib import Path

from .contracts import LogEvent


class NullSink:
    def write(self, event: LogEvent) -> None:
        pass

    def close(self) -> None:
        pass


class MemorySink:
    def __init__(self) -> None:
        self.events: list[LogEvent] = []

    def write(self, event: LogEvent) -> None:
        self.events.append(event)

    def close(self) -> None:
        pass


class JsonlSink:
    def __init__(self, path: Path, *, only: str = "") -> None:
        self.stream = path.open("a", encoding="utf-8", buffering=1)
        self.only = only

    def write(self, event: LogEvent) -> None:
        if self.only == "error" and event.error is None:
            return
        if self.only == "metric" and event.event_type != "resource.sample":
            return
        self.stream.write(json.dumps(event.to_dict(), ensure_ascii=False, default=str) + "\n")
        self.stream.flush()

    def close(self) -> None:
        self.stream.close()


class TextSink:
    def __init__(self, path: Path) -> None:
        self.stream = path.open("a", encoding="utf-8", buffering=1)

    def write(self, event: LogEvent) -> None:
        ctx = event.context
        self.stream.write(f"{event.timestamp} {event.level.name} {event.event_type} "
                          f"run={ctx.run_id} file={ctx.relative_path} stage={ctx.stage} "
                          f"{event.message[:300]} {event.data.get('status', '')}\n")
        self.stream.flush()

    def close(self) -> None:
        self.stream.close()


class BatchTextSink(TextSink):
    def write(self, event: LogEvent) -> None:
        super().write(event)
        if event.event_type == "run.finished":
            self.stream.write(f"run_id={event.context.run_id}\n"
                              f"status={event.data.get('status', '')}\n"
                              f"acceptance={event.data.get('acceptance', '')}\n"
                              f"files={event.data.get('file_count', '')}\n")
        elif event.event_type == "run.file_finished":
            self.stream.write(f"{event.context.relative_path}\t{event.data.get('status', '')}"
                              f"\tpending={event.data.get('pending_count', '')}\n")


class CompositeSink:
    def __init__(self, *sinks) -> None:
        self.sinks = sinks
        self.failures = 0

    def write(self, event: LogEvent) -> None:
        for sink in self.sinks:
            try:
                sink.write(event)
            except Exception:
                self.failures += 1

    def close(self) -> None:
        for sink in self.sinks:
            try:
                sink.close()
            except Exception:
                self.failures += 1
