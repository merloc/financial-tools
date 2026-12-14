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
    "pending_count", "error_code", "rss_bytes", "total_memory_bytes",
    "available_memory_bytes", "cpu_count", "cpu_load_1m_milli",
    "disk_free_bytes", "tesseract_processes", "queue_depth", "dropped_count",
    "write_failures", "acceptance", "reused", "mode", "duration_seconds",
    "page_count", "readable_pages", "ocr_pages", "unreadable_pages",
    "ocr_target_count", "ocr_executed_count", "ocr_failed_count", "ocr_batch_count",
    "ocr_accepted_count", "ocr_numeric_gain", "ocr_timeout_count",
    "ocr_retry_count", "target_type", "priority",
    "table_count", "amount_cell_count", "bound_cell_count", "main_fact_count",
    "pending_cell_count", "note_pending_count",
    "note_fact_count", "numeric_check_count", "note_check_count",
    "note_internal_check_count", "movement_check_count", "consistent_count",
    "inconsistent_count", "review_count", "unexecutable_count", "bound_rate",
    "coverage_status", "relation_gap_count", "note_link_gap_count",
    "unique_note_need_unresolved_count", "main_fact_note_link_gap_count",
    "period_unbound_count", "scope_unbound_count", "unit_unbound_count",
    "source_conflict_count", "method", "page", "group", "reason_code",
    "substage", "completed", "total", "percent",
    "extracted_main_table_count", "known_main_table_count",
    "extracted_note_table_count", "linked_note_table_count",
    "main_note_reference_count", "main_note_resolved_count",
    "main_note_fact_need_count", "main_note_fact_need_unresolved_count",
    "main_note_ambiguous_count", "main_note_missing_count",
})

_VERIFICATION_DATA_KEYS = frozenset({
    "execution_profile", "plan_name", "producer_count", "semantic_catalog_loaded",
    "check_level", "candidates_count", "generated_count", "matched_count",
    "passed_count", "failed_count", "not_verifiable_count", "not_applicable_count",
    "reference_need_count", "component_source", "match_basis",
    "verification_unresolved_total",
    "l1_check_count", "l1_passed_count", "l1_failed_count", "l1_not_verifiable_count",
    "l2_reference_need_count", "l2_matched_count", "l2_check_count",
    "l2_passed_count", "l2_failed_count", "l2_not_verifiable_count",
    "l3_check_count", "l3_passed_count", "l3_failed_count", "l3_not_verifiable_count",
    "single_component_not_applicable_count",
})

_DATA_KEYS = _DATA_KEYS | _VERIFICATION_DATA_KEYS

_LIST_DATA_KEYS = frozenset({
    "main_table_locations", "known_main_table_locations",
    "note_table_locations", "linked_note_table_locations",
})


def safe_data(data: dict[str, Any] | None) -> dict[str, Any]:
    result = {}
    for key, value in (data or {}).items():
        if key not in _DATA_KEYS and key not in _LIST_DATA_KEYS:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            result[key] = value[:160] if isinstance(value, str) else value
        elif key in _LIST_DATA_KEYS and isinstance(value, (list, tuple)):
            result[key] = [
                str(item)[:160]
                for item in value[:100]
                if isinstance(item, (str, int, float))
            ]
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


def emit_safely(emitter: LogEmitter | None, event_type: str, *,
                data: dict[str, Any] | None = None, duration_seconds: float | None = None,
                level: LogLevel = LogLevel.INFO) -> None:
    if emitter is None:
        return
    try:
        emitter.emit(event_type, data=data, duration_seconds=duration_seconds, level=level)
    except Exception:
        pass
