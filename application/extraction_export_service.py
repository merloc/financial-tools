"""Prepare extraction data before presentation serialization."""
from __future__ import annotations

from typing import Any

from application.extraction_service import ExtractionService
from presentation.extraction_export import export_extraction_json, export_extraction_workbook


def export_task_extraction(task: dict[str, Any], mode: str = "structured",
                           query: dict[str, Any] | None = None, *,
                           current_version: str = "",
                           service: ExtractionService | None = None) -> bytes:
    service = service or ExtractionService(current_version=current_version)
    pending = mode in ("pending", "pending-json")
    view = service.task_view(task)
    records = service.records(task, query or {}, pending=pending)
    if mode in ("json", "pending-json"):
        return export_extraction_json(view, records, task, mode)
    return export_extraction_workbook(view, records, task, mode)
