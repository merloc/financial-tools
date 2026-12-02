"""Task result actions used by the HTTP adapter."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from audit_core.extraction.layout import region_name
from presentation.view_models import ReviewView


def decorate_export_regions(task: dict[str, Any]) -> None:
    for source in task.get("files", []):
        for region in source.get("candidate_regions", []):
            if "display_name" not in region:
                region["display_name"] = region_name(region)


def source_file(task: dict[str, Any], source_id: str, files_dir: Path) -> tuple[Path, str]:
    source = next((item for item in task.get("files", []) if item.get("id") == source_id), None)
    if source is None:
        raise FileNotFoundError("来源不存在")
    return files_dir / source["stored"], str(source["name"])


def save_extraction_confirmation(task: dict[str, Any], service: Any, *, record_id: str,
                                 request: dict[str, Any], changes: dict[str, str],
                                 save: Any, now: Any) -> dict[str, Any]:
    for source in task.get("files", []):
        try:
            record = service.save_confirmation(
                source, record_id=record_id,
                decision=request.get("decision", "confirmed"),
                reviewer=request.get("reviewer", ""),
                reason=request.get("reason", ""), changes=changes)
        except FileNotFoundError:
            continue
        task["updated"] = now()
        save(task)
        return record
    raise FileNotFoundError("提取记录不存在")


def save_review(task: dict[str, Any], service: Any, *, key: str,
                request: dict[str, Any], save: Any, now: Any) -> dict[str, Any]:
    for source in task.get("files", []):
        try:
            _, review = service.save(
                source, key=key, decision=request.get("decision", ""),
                reviewer=request.get("reviewer", ""),
                reason=request.get("reason", ""),
                candidate_id=request.get("candidate_id"))
        except KeyError:
            continue
        task["updated"] = now()
        save(task)
        return ReviewView.from_decision(review).to_dict()
    raise FileNotFoundError("检查项不存在")
