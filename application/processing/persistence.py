"""Canonical envelope and compact diagnostics persistence."""
from __future__ import annotations

from typing import Any

from audit_core.contracts.results import UnifiedResultEnvelope


def persist_envelope(source: dict[str, Any], envelope: UnifiedResultEnvelope,
                     *, generated_version: str = "") -> None:
    source["result_envelope"] = envelope.to_dict()
    source["review_decisions"] = [review.to_dict() for review in envelope.reviews]
    if generated_version:
        source["generated_version"] = generated_version


class ResultPersistenceStage:
    def __init__(self, task_service: Any, application_version: str) -> None:
        self.task_service = task_service
        self.application_version = application_version

    def envelope(self, source: dict[str, Any], envelope: UnifiedResultEnvelope) -> None:
        persist_envelope(source, envelope, generated_version=self.application_version)

    def save(self, task: dict[str, Any]) -> None:
        self.task_service.save(task)

    def diagnostics(self, source: dict[str, Any], envelope: UnifiedResultEnvelope,
                    timings: dict[str, float]) -> None:
        source["diagnostics"]["recognized_statements"] = [
            {key: item.get(key) for key in (
                "name", "pages", "years", "periods", "scopes", "currency",
                "unit", "facts_count", "auto")}
            for item in envelope.catalog
        ]
        source["diagnostics"]["quality_report"] = source.get("quality_report", {})
        navigation = source.get("navigation") or {}
        source["diagnostics"]["navigation"] = {
            "status": navigation.get("status"),
            "toc_pages": list(navigation.get("toc_pages") or []),
            "targets": [{key: target.get(key) for key in (
                "name", "pdf_start_page", "pdf_end_page", "status", "mapping_method")}
                for target in navigation.get("targets", [])],
            "ocr": dict(navigation.get("ocr") or {}),
            "note_coverage": envelope.coverage.get("note_coverage", {}),
        }
        source["diagnostics"]["organizer"] = envelope.diagnostics.get("organizer", {})
        source["diagnostics"]["timings"] = timings
