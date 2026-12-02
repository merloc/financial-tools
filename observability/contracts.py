"""Versioned, bounded log records shared by batch and task runners."""
from __future__ import annotations

import traceback
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from enum import IntEnum
from pathlib import Path
from typing import Any, Protocol


class LogLevel(IntEnum):
    DEBUG = 10
    INFO = 20
    WARNING = 30
    ERROR = 40


@dataclass(frozen=True)
class LogContext:
    service: str = ""
    run_id: str = ""
    task_id: str = ""
    file_id: str = ""
    file_sha256: str = ""
    relative_path: str = ""
    page: int | None = None
    component: str = ""
    stage: str = ""
    version: str = ""

    def child(self, **fields: Any) -> "LogContext":
        return replace(self, **fields)


_DATA_KEYS = frozenset({
    "status", "count", "file_count", "duplicate_count", "fact_count", "check_count",
    "pending_count", "error_code", "rss_bytes", "available_memory_bytes",
    "disk_free_bytes", "tesseract_processes", "queue_depth", "dropped_count",
    "write_failures", "acceptance", "reused", "mode", "duration_seconds",
})


def safe_data(data: dict[str, Any] | None) -> dict[str, Any]:
    result = {}
    for key, value in (data or {}).items():
        if key not in _DATA_KEYS:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            result[key] = value[:160] if isinstance(value, str) else value
    return result


def exception_details(exc: BaseException) -> dict[str, Any]:
    frames = traceback.extract_tb(exc.__traceback__)
    location = frames[-1] if frames else None
    return {
        "type": type(exc).__name__,
        "message": str(exc)[:500],
        "module": Path(location.filename).stem if location else "",
        "file": location.filename if location else "",
        "function": location.name if location else "",
        "line": location.lineno if location else None,
        "stack": "".join(traceback.format_exception(exc))[-8000:],
    }


@dataclass(frozen=True)
class LogEvent:
    event_type: str
    context: LogContext
    level: LogLevel = LogLevel.INFO
    message: str = ""
    duration_seconds: float | None = None
    data: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "timestamp": self.timestamp,
            "level": self.level.name.lower(),
            "event_type": self.event_type,
            "message": self.message[:300],
            "context": asdict(self.context),
            "duration_seconds": self.duration_seconds,
            "data": safe_data(self.data),
            "error": self.error,
        }


class LogSink(Protocol):
    def write(self, event: LogEvent) -> None: ...
    def close(self) -> None: ...


class LogEmitter(Protocol):
    def emit(self, event_type: str, message: str = "", *, level: LogLevel = LogLevel.INFO,
             data: dict[str, Any] | None = None, duration_seconds: float | None = None) -> None: ...
    def error(self, exc: BaseException, *, code: str = "UNEXPECTED_ERROR") -> None: ...
