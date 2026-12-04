"""Detect contiguous scan runs from page coverage without starting OCR."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from audit_core.contracts.structure import ScanRun
from audit_core.extraction.coverage import PageCoverage


SCAN_COVERAGE_STATUSES = frozenset({"unreadable", "image_dominated", "sparse_text"})


def _page_number(page: dict[str, Any]) -> int | None:
    return page.get("page", page.get("page_number"))


def _target_pages(target: dict[str, Any]) -> set[int]:
    pages = {
        int(number) for number in target.get("pages") or []
        if number is not None
    }
    start = target.get("pdf_start_page")
    end = target.get("pdf_end_page")
    if start is not None and end is not None:
        pages.update(range(int(start), int(end) + 1))
    estimated = target.get("estimated_pdf_page")
    if estimated is not None:
        pages.add(int(estimated))
    return pages


def _section_for_page(number: int, navigation: dict[str, Any] | None) -> str:
    for target in (navigation or {}).get("targets") or []:
        if number in _target_pages(target):
            return str(target.get("name") or "")
    return ""


def _run_id(start_page: int, end_page: int, section: str) -> str:
    payload = json.dumps(
        [start_page, end_page, section], ensure_ascii=False, separators=(",", ":"),
    )
    return "SCAN-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def detect_scan_runs(
    pages: Iterable[dict[str, Any]],
    coverage: Iterable[PageCoverage | dict[str, Any]],
    *,
    navigation: dict[str, Any] | None = None,
) -> list[ScanRun]:
    """Merge consecutive low-text pages into deterministic scan runs."""
    page_by_number = {
        int(_page_number(page)): page for page in pages if _page_number(page) is not None
    }
    coverage_by_page = {}
    for item in coverage:
        value = item if isinstance(item, PageCoverage) else PageCoverage.from_dict(item)
        if value.page is not None:
            coverage_by_page[int(value.page)] = value
    scan_pages = sorted(
        number for number, value in coverage_by_page.items()
        if value.status in SCAN_COVERAGE_STATUSES and number in page_by_number
    )
    if not scan_pages:
        return []
    probe_pages = sorted({
        int(number)
        for number in ((navigation or {}).get("ocr") or {}).get("sparse_probe_candidates") or []
        if number is not None
    })
    runs: list[ScanRun] = []
    group = [scan_pages[0]]
    for number in scan_pages[1:]:
        if number == group[-1] + 1:
            group.append(number)
        else:
            runs.append(_build_run(group, page_by_number, coverage_by_page, navigation, probe_pages))
            group = [number]
    runs.append(_build_run(group, page_by_number, coverage_by_page, navigation, probe_pages))
    return [run for run in runs if run is not None]


def _build_run(
    numbers: list[int],
    page_by_number: dict[int, dict[str, Any]],
    coverage_by_page: dict[int, PageCoverage],
    navigation: dict[str, Any] | None,
    probe_pages: list[int],
) -> ScanRun:
    start, end = numbers[0], numbers[-1]
    statuses = [coverage_by_page[number].status for number in numbers]
    confidence = sum(
        0.9 if status == "unreadable"
        else 0.8 if status == "image_dominated"
        else 0.6
        for status in statuses
    ) / len(statuses)
    section = _section_for_page(start, navigation) or _section_for_page(end, navigation)
    before = start - 1 if start > 1 and start - 1 in page_by_number else None
    after = end + 1 if end + 1 in page_by_number else None
    return ScanRun(
        run_id=_run_id(start, end, section),
        start_page=start,
        end_page=end,
        section=section,
        status="candidate",
        source="coverage",
        confidence=round(confidence, 4),
        probe_pages=[number for number in probe_pages if start <= number <= end],
        native_boundary_before=before,
        native_boundary_after=after,
        evidence=[
            {
                "page": number,
                "status": coverage_by_page[number].status,
                "reasons": list(coverage_by_page[number].reasons),
            }
            for number in numbers
        ],
    )


__all__ = ["SCAN_COVERAGE_STATUSES", "detect_scan_runs"]
