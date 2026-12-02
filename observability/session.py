"""Bounded asynchronous logging session with child contexts."""
from __future__ import annotations

from contextlib import contextmanager
from queue import Empty, Full, Queue
from threading import Thread
from time import perf_counter
from typing import Any, Iterator

from .contracts import LogContext, LogEvent, LogLevel, exception_details
from .sinks import NullSink


class LogSession:
    def __init__(self, context: LogContext, sink=None, *, capacity: int = 1024,
                 level: LogLevel = LogLevel.INFO, _owner: "LogSession | None" = None) -> None:
        self.context = context
        self.level = level
        self._owner = _owner or self
        if _owner is None:
            self.sink = sink or NullSink()
            self.queue: Queue[LogEvent | None] = Queue(maxsize=capacity)
            self.dropped_count = 0
            self.closed = False
            self.worker = Thread(target=self._drain, daemon=True, name="audit-log-writer")
            self.worker.start()

    def child(self, **fields: Any) -> "LogSession":
        return LogSession(self.context.child(**fields), level=self.level, _owner=self._owner)

    def emit(self, event_type: str, message: str = "", *, level: LogLevel = LogLevel.INFO,
             data: dict[str, Any] | None = None, duration_seconds: float | None = None) -> None:
        owner = self._owner
        if level < self.level or owner.closed:
            return
        event = LogEvent(event_type, self.context, level, message, duration_seconds, data or {})
        try:
            owner.queue.put_nowait(event)
        except Full:
            owner.dropped_count += 1

    def error(self, exc: BaseException, *, code: str = "UNEXPECTED_ERROR") -> None:
        owner = self._owner
        if owner.closed:
            return
        event = LogEvent("error.raised", self.context, LogLevel.ERROR, str(exc)[:300],
                         data={"error_code": code}, error=exception_details(exc))
        try:
            owner.queue.put_nowait(event)
        except Full:
            owner.dropped_count += 1

    @contextmanager
    def stage(self, name: str) -> Iterator["LogSession"]:
        child = self.child(stage=name)
        started = perf_counter()
        child.emit("stage.started")
        try:
            yield child
        except Exception as exc:
            child.error(exc)
            child.emit("stage.finished", level=LogLevel.ERROR,
                       data={"status": "failed"}, duration_seconds=perf_counter() - started)
            raise
        else:
            child.emit("stage.finished", data={"status": "completed"},
                       duration_seconds=perf_counter() - started)

    def _drain(self) -> None:
        while True:
            event = self.queue.get()
            try:
                if event is None:
                    return
                self.sink.write(event)
            except Exception:
                self.sink.failures = getattr(self.sink, "failures", 0) + 1
            finally:
                self.queue.task_done()

    def flush(self) -> None:
        self._owner.queue.join()

    def close(self) -> None:
        owner = self._owner
        if owner.closed:
            return
        owner.flush()
        owner.closed = True
        owner.queue.put(None)
        owner.worker.join()
        owner.sink.close()

    @property
    def status(self) -> dict[str, int]:
        owner = self._owner
        return {"queue_depth": owner.queue.qsize(), "dropped_count": owner.dropped_count,
                "write_failures": getattr(owner.sink, "failures", 0)}
