"""Plan low-cost sparse OCR probes inside TOC-derived section ranges."""
from __future__ import annotations

from typing import Any, Iterable

from audit_core.extraction.coverage import PageCoverage, load_extraction_policy


def _page_number(page: dict[str, Any]) -> int | None:
    return page.get("page", page.get("page_number"))


def _probe_offsets(policy: dict[str, Any]) -> tuple[list[int], int]:
    configured = (policy.get("scan_probe") or {}).get("offsets") or [1, 2, 3, 5, 8]
    offsets = sorted({int(value) for value in configured if int(value) > 0})
    max_gap = max(1, int((policy.get("scan_probe") or {}).get("max_gap", 10)))
    return offsets, max_gap


def _range_for_target(
    target: dict[str, Any],
    next_target: dict[str, Any] | None,
    max_page: int,
) -> tuple[int | None, int | None]:
    start = target.get("pdf_start_page")
    if start is None:
        start = target.get("estimated_pdf_page")
    end = target.get("pdf_end_page")
    if end is None and next_target is not None:
        next_start = next_target.get("pdf_start_page") or next_target.get("estimated_pdf_page")
        end = int(next_start) - 1 if next_start is not None else None
    if start is None:
        return None, None
    start = max(1, int(start))
    end = min(max_page, int(end) if end is not None else max_page)
    if end < start:
        return None, None
    return start, end


def _probe_numbers(start: int, end: int, offsets: list[int], max_gap: int) -> list[tuple[int, str]]:
    selected: dict[int, str] = {start: "section_start"}
    for offset in offsets:
        number = start + offset
        if number <= end:
            selected[number] = f"offset_{offset}"
    cursor = start + (offsets[-1] if offsets else 1)
    while cursor + max_gap <= end:
        cursor += max_gap
        selected[cursor] = f"max_gap_{max_gap}"
    selected[end] = "section_end"
    return sorted(selected.items())


def plan_sparse_probes(
    pages: Iterable[dict[str, Any]],
    coverage: Iterable[PageCoverage | dict[str, Any]],
    *,
    navigation: dict[str, Any] | None = None,
    previous_pages: Iterable[int] = (),
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return one deduplicated sparse-probe graph payload for all sections."""
    policy = policy or load_extraction_policy()
    page_numbers = {
        int(_page_number(page)) for page in pages if _page_number(page) is not None
    }
    if not page_numbers:
        return {
            "schema_version": 1, "probes": [], "candidate_pages": [],
            "offsets": [], "max_gap": 0,
        }
    coverage_by_page = {}
    for item in coverage:
        value = item if isinstance(item, PageCoverage) else PageCoverage.from_dict(item)
        if value.page is not None:
            coverage_by_page[int(value.page)] = value
    offsets, max_gap = _probe_offsets(policy)
    attempt_limit = max(1, int((policy.get("scan_probe") or {}).get("max_targets_per_section", 12)))
    previous = {int(number) for number in previous_pages if number is not None}
    targets = list((navigation or {}).get("targets") or [])
    probes: list[dict[str, Any]] = []
    seen_pages: set[int] = set(previous)
    skipped: list[dict[str, Any]] = []
    for index, target in enumerate(targets):
        if target.get("name") not in {
            "资产负债表", "利润表", "股东权益变动表", "现金流量表", "附注", "补充资料",
        }:
            continue
        next_target = targets[index + 1] if index + 1 < len(targets) else None
        start, end = _range_for_target(target, next_target, max(page_numbers))
        if start is None or end is None:
            skipped.append({"target": target.get("name"), "reason": "range_unavailable"})
            continue
        emitted = 0
        for number, reason in _probe_numbers(start, end, offsets, max_gap):
            if number not in page_numbers:
                skipped.append({
                    "target": target.get("name"), "page": number, "reason": "page_missing",
                })
                continue
            if emitted >= attempt_limit:
                skipped.append({
                    "target": target.get("name"), "page": number,
                    "reason": "section_probe_limit",
                })
                continue
            if number in seen_pages:
                skipped.append({
                    "target": target.get("name"), "page": number,
                    "reason": "already_attempted_or_duplicate",
                })
                continue
            seen_pages.add(number)
            emitted += 1
            page_coverage = coverage_by_page.get(number)
            probes.append({
                "target": target.get("name") or "",
                "page": number,
                "reason": reason,
                "section_start": start,
                "section_end": end,
                "coverage_status": page_coverage.status if page_coverage else "unknown",
                "estimated_pdf_page": target.get("estimated_pdf_page"),
                "verified_pdf_page": target.get("verified_pdf_page"),
                "status": "planned",
            })
    return {
        "schema_version": 1,
        "offsets": offsets,
        "max_gap": max_gap,
        "probes": probes,
        "candidate_pages": sorted({item["page"] for item in probes}),
        "skipped": skipped,
    }


__all__ = ["plan_sparse_probes"]
