"""Second-pass OCR refinement driven by resolved note pages."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable

from audit_core.extraction.coverage import analyze_document_coverage, load_extraction_policy
from audit_core.extraction.ocr_executor import execute_ocr_graph
from audit_core.extraction.ocr_tasks import plan_ocr_graph
from audit_core.extraction.tesseract_budget import (
    OcrBackpressureState,
    TesseractProcessBudget,
)


def _page_number(page: dict[str, Any]) -> int | None:
    value = page.get("page", page.get("page_number"))
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _requires_note_ocr(page: dict[str, Any]) -> bool:
    if page.get("ocr_alternative"):
        return False
    coverage = dict(page.get("coverage") or {})
    status = str(coverage.get("status") or "")
    if status and status != "native_sufficient":
        return True
    return bool(page.get("image_regions")) and not bool(page.get("ocr_alternative"))


def refine_note_ocr_pages(
    path: Path | str,
    pages: list[dict[str, Any]],
    *,
    note_pages: Iterable[int],
    heading_pages: Iterable[int] = (),
    ocr_page: Callable[[int], tuple[str, float, str, list[dict[str, Any]]]] | None = None,
    policy: dict[str, Any] | None = None,
    process_budget: TesseractProcessBudget | None = None,
    backpressure: OcrBackpressureState | None = None,
    cancel=None,
    stage_progress: Callable[[dict[str, Any]], None] | None = None,
    retry_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one bounded OCR pass for note candidates that still lack evidence."""
    policy = policy or load_extraction_policy()
    refinement_policy = policy.get("note_refinement") or {}
    if not bool(refinement_policy.get("enabled", True)):
        return {"status": "disabled", "selected_pages": [], "target_count": 0}
    allowed = {int(value) for value in note_pages if value is not None}
    headings = {int(value) for value in heading_pages if value is not None}
    max_pages = max(1, int(refinement_policy.get("max_pages_per_pass", 24)))
    page_by_number = {
        number: page for page in pages
        if (number := _page_number(page)) is not None
    }
    ordered = sorted(
        allowed,
        key=lambda number: (
            0 if number in headings else 1,
            number,
        ),
    )
    selected = [
        number for number in ordered
        if number in page_by_number and _requires_note_ocr(page_by_number[number])
    ][:max_pages]
    if not selected:
        return {
            "status": "no_candidate",
            "selected_pages": [],
            "heading_pages": sorted(headings),
            "target_count": 0,
        }
    selected_pages = [page_by_number[number] for number in selected]
    if stage_progress is not None:
        try:
            stage_progress({
                "stage": "note_ocr",
                "label": f"附注 OCR 候选 {len(selected)} 页",
                "completed": 0,
                "total": len(selected),
            })
        except Exception:
            pass
    regions = [{
        "id": f"NOTE-OCR-{number}",
        "kind": "note_ocr_candidate",
        "statement_type": "附注",
        "title": "",
        "page": number,
        "pages": [number],
        "page_range": [number, number],
        "status": "candidate_found",
        "mapping_method": "main_note_reference",
        "signals": ["note_reference_need"],
        "confidence": 0.8,
        "table_supported_pages": [number],
    } for number in selected]
    coverage = analyze_document_coverage(selected_pages, regions=regions, policy=policy)
    navigation = {
        "status": "located",
        "targets": [{
            "name": "附注",
            "pages": selected,
            "status": "fallback",
            "mapping_method": "main_note_reference",
        }],
        "ocr": {},
    }
    graph = plan_ocr_graph(
        selected_pages,
        coverage,
        navigation=navigation,
        candidate_regions=regions,
        policy=policy,
        round_number=1,
        sources={"coverage", "table_candidate", "image_table"},
    )
    if graph.get("targets"):
        execute_ocr_graph(
            Path(path),
            selected_pages,
            graph,
            ocr_page=ocr_page,
            policy=policy,
            process_budget=process_budget,
            backpressure=backpressure,
            cancel=cancel,
            progress=lambda event: stage_progress({
                "stage": "note_ocr",
                "label": f"附注 OCR 批次 {event.get('completed_batches', 0)}/"
                         f"{event.get('total_batches', 0)}",
                "completed": event.get("completed_targets"),
                "total": event.get("total_targets"),
            }) if stage_progress is not None else None,
            retry_policy=retry_policy,
        )
    return {
        "status": "executed" if graph.get("targets") else "no_target",
        "selected_pages": selected,
        "heading_pages": sorted(headings),
        "target_count": len(graph.get("targets") or []),
        "executed_count": len(graph.get("executed") or []),
        "failed_count": len(graph.get("failed") or []),
        "failures": [
            {
                "target_id": str(item.get("target_id") or ""),
                "page": item.get("page"),
                "reason": str(item.get("reason") or ""),
            }
            for item in graph.get("failed") or []
        ],
        "skipped_count": len(graph.get("skipped") or []),
        "decisions": dict(graph.get("decisions") or {}),
        "execution": dict(graph.get("execution") or {}),
    }


__all__ = ["refine_note_ocr_pages"]
