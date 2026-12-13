"""Task log location and compact diagnostic projection."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from observability import LoggingFactory


def create_task_logging(tasks_dir: Path, task_id: str, version: str,
                        factory: LoggingFactory | None = None):
    state = (factory or LoggingFactory()).create(mode="web", output_dir=tasks_dir / task_id,
                                    run_id=task_id, task_id=task_id, version=version)
    return state


def task_log_summary(tasks_dir: Path, task_id: str) -> dict[str, Any]:
    directory = tasks_dir / task_id / "logs"
    names = ("events.jsonl", "runtime.log", "errors.jsonl", "metrics.jsonl")
    index = {name: str(Path(task_id) / "logs" / name)
             for name in names if (directory / name).is_file()}
    summary: dict[str, Any] = {
        "files": index, "last_completed_stage": None, "error_count": 0,
        "error_types": {}, "peak_rss_bytes": 0, "stage_durations": {},
        "quality_snapshots": {},
        "last_execution_profile": "",
        "verification_level_totals": {"L1": 0, "L2": 0, "L3": 0},
        "verification_unresolved_total": 0,
    }
    event_path = directory / "events.jsonl"
    if not event_path.is_file():
        return summary
    error_types: Counter[str] = Counter()
    try:
        with event_path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = event.get("event_type")
                context = event.get("context") or {}
                if kind == "stage.finished":
                    summary["last_completed_stage"] = context.get("stage")
                    if event.get("duration_seconds") is not None:
                        summary["stage_durations"][context.get("stage") or ""] = event["duration_seconds"]
                elif kind == "error.raised":
                    summary["error_count"] += 1
                    error_types[(event.get("error") or {}).get("type") or "unknown"] += 1
                elif kind == "resource.sample":
                    summary["peak_rss_bytes"] = max(
                        summary["peak_rss_bytes"], int((event.get("data") or {}).get("rss_bytes") or 0))
                elif kind == "analysis.summary":
                    data = event.get("data") or {}
                    summary["quality_snapshots"][context.get("file_id") or ""] = data
                    summary["last_execution_profile"] = (
                        data.get("execution_profile")
                        or summary["last_execution_profile"]
                    )
                    for level in ("L1", "L2", "L3"):
                        summary["verification_level_totals"][level] += int(
                            data.get(f"{level.lower()}_check_count") or 0
                        )
                    summary["verification_unresolved_total"] += int(
                        data.get("verification_unresolved_total") or 0
                    )
    except OSError:
        return summary
    summary["error_types"] = dict(error_types)
    return summary
