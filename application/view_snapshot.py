"""Lightweight persisted read models used by task-list and /view endpoints.

Full task files retain canonical result envelopes and extraction diagnostics.
GUI/API list and view traffic use compact sidecars to avoid transferring large
payloads.
"""
from __future__ import annotations

from typing import Any

TASK_INDEX_DIR = ".task-index"
VIEW_CACHE_DIR = ".view-cache"

_TASK_META_FIELDS = (
    "id", "created", "updated", "status", "stage", "generated_version",
    "terminology_version", "terminology_schema_version", "vocabulary_version",
    "terminology_digest", "terminology_path", "warnings", "note_rules",
    "presentation_rules", "parent_task_id", "previous_task_id", "closed",
    "pipeline_version", "extraction_stats", "diagnostic_runtime",
    "queue",
)

_SOURCE_VIEW_FIELDS = (
    "id", "name", "stored", "status", "company", "year", "pages", "ocr_pages",
    "unreadable_pages", "profile_currency", "profile_unit", "error",
    "analysis_warning", "sha256", "diagnostics", "coverage",
    "result_envelope", "review_decisions", "navigation", "quality_report",
    "progress", "analysis_completeness",
)


def task_summary(task: dict[str, Any]) -> dict[str, Any]:
    files = task.get("files") or []
    reviews = any(source.get("review_decisions") for source in files)
    if not reviews:
        for source in files:
            envelope = source.get("result_envelope") or {}
            if envelope.get("reviews"):
                reviews = True
                break
            if source.get("extraction_reviews"):
                reviews = True
                break
    return {
        "id": task.get("id"),
        "created": task.get("created"),
        "updated": task.get("updated"),
        "status": task.get("status"),
        "closed": bool(task.get("closed")),
        "warnings": list(task.get("warnings") or []),
        "terminology_version": task.get("terminology_version"),
        "has_reviews": reviews,
        "files": [{key: source.get(key) for key in ("id", "name", "status", "company", "year", "error", "progress")}
                  for source in files],
        "generated_version": task.get("generated_version") or "未知",
        "parent_task_id": task.get("parent_task_id"),
        "queue": dict(task.get("queue") or {}),
    }


def view_snapshot(task: dict[str, Any]) -> dict[str, Any] | None:
    """Return the minimal task shape needed to build Task/Result ViewModels."""
    from .query_service import build_analysis_completeness

    files = task.get("files") or []
    if not any(source.get("result_envelope") for source in files):
        return None
    payload = {key: task[key] for key in _TASK_META_FIELDS if key in task}
    payload["files"] = []
    for source in files:
        snapshot = {
            key: source[key] for key in _SOURCE_VIEW_FIELDS if key in source
        }
        generic_diagnostics = (
            (source.get("generic_extraction") or {}).get("diagnostics") or {}
        )
        has_extraction_structure = bool(
            source.get("generic_tables")
            or generic_diagnostics.get("grid")
            or generic_diagnostics.get("document_structure")
        )
        if (
            source.get("result_envelope")
            and has_extraction_structure
            and not snapshot.get("analysis_completeness")
        ):
            snapshot["analysis_completeness"] = build_analysis_completeness(
                source, source["result_envelope"],
            )
        payload["files"].append(snapshot)
    payload["view_snapshot"] = True
    return payload
