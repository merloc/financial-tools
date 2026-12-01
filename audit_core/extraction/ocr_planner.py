"""Budgeted OCR planning driven by page coverage and document structure."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from audit_core.extraction.coverage import PageCoverage, load_extraction_policy
from audit_core.extraction.amounts import amount_tokens


@dataclass
class OcrRequest:
    page: int
    region: list[float] | None
    priority: int
    reason: str
    mode: str
    expected_benefit: float
    budget_key: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "region": list(self.region) if self.region else None,
            "priority": self.priority,
            "reason": self.reason,
            "mode": self.mode,
            "expected_benefit": self.expected_benefit,
            "budget_key": self.budget_key,
            "evidence": dict(self.evidence),
        }


def _page_number(page: dict[str, Any]) -> int | None:
    return page.get("page", page.get("page_number"))


def _section_ranges(navigation: dict[str, Any] | None) -> list[tuple[str, int, int]]:
    ranges = []
    for target in (navigation or {}).get("targets") or []:
        start = target.get("pdf_start_page")
        end = target.get("pdf_end_page")
        if start is None or end is None:
            continue
        ranges.append((str(target.get("name") or ""), int(start), int(end)))
    return ranges


def _section_for_page(number: int, ranges: list[tuple[str, int, int]]) -> str:
    for name, start, end in ranges:
        if start <= number <= end:
            if name == "附注":
                return "notes"
            if name in {"资产负债表", "利润表", "股东权益变动表", "现金流量表"}:
                return "primary"
            if name == "补充资料":
                return "supplement"
    return "other"


def _table_signal(page: dict[str, Any], coverage: PageCoverage) -> bool:
    text = str(page.get("raw") or page.get("text") or "")
    numeric_lines = sum(bool(amount_tokens(line)) for line in text.splitlines())
    return bool(
        page.get("visual_table_evidence")
        or page.get("visual_tables")
        or coverage.table_region_count
        or numeric_lines >= 3
    )


def _already_attempted(navigation: dict[str, Any] | None) -> set[int]:
    attempted = set()
    ocr = (navigation or {}).get("ocr") or {}
    for page in ocr.get("attempted_pages") or []:
        if page is not None:
            attempted.add(int(page))
    for attempt in ocr.get("attempts") or []:
        if attempt.get("page") is not None:
            attempted.add(int(attempt["page"]))
    for target in (navigation or {}).get("targets") or []:
        for issue in target.get("ocr_issues") or []:
            if issue.get("page") is not None:
                attempted.add(int(issue["page"]))
    return attempted


def plan_ocr_requests(
    pages: Iterable[dict[str, Any]],
    coverage: Iterable[PageCoverage | dict[str, Any]],
    *,
    navigation: dict[str, Any] | None = None,
    candidate_regions: Iterable[dict[str, Any]] | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    policy = policy or load_extraction_policy()
    ocr_policy = policy.get("ocr") or {}
    page_budget = int(ocr_policy.get("page_budget", 40))
    section_budget = int(ocr_policy.get("section_budget", 20))
    budgets = {
        "primary": int(ocr_policy.get("primary_budget", section_budget)),
        "notes": int(ocr_policy.get("notes_budget", section_budget)),
        "supplement": int(ocr_policy.get("supplement_budget", section_budget)),
        "other": int(ocr_policy.get("other_budget", section_budget)),
    }
    page_by_number = {_page_number(page): page for page in pages}
    ranges = _section_ranges(navigation)
    attempted = _already_attempted(navigation)
    region_pages = set()
    for region in candidate_regions or []:
        for number in region.get("pages") or []:
            if number is not None:
                region_pages.add(int(number))
    requests: list[OcrRequest] = []
    skipped: list[dict[str, Any]] = []
    priorities = {
        "primary": 1,
        "notes": 2,
        "supplement": 3,
        "other": 4,
    }
    for item in coverage:
        page_coverage = item if isinstance(item, PageCoverage) else PageCoverage.from_dict(item)
        if page_coverage.status == "native_sufficient":
            continue
        number = page_coverage.page
        if number is None:
            continue
        page = page_by_number.get(number, {})
        section = _section_for_page(int(number), ranges)
        if section == "other" and not _table_signal(page, page_coverage):
            skipped.append({
                "page": number, "section": section,
                "reason": "no_financial_section_or_table_signal",
                "coverage_status": page_coverage.status,
            })
            continue
        if int(number) in attempted:
            skipped.append({
                "page": number, "section": section, "reason": "already_attempted",
                "coverage_status": page_coverage.status,
            })
            continue
        if not (ocr_policy.get("allow_full_page", True) or region_pages):
            skipped.append({"page": number, "section": section, "reason": "mode_disabled"})
            continue
        benefit = max(
            1.0,
            page_coverage.cjk_characters / 10.0
            + max(0, 4 - page_coverage.amount_tokens)
            + (2.0 if _table_signal(page, page_coverage) else 0.0),
        )
        requests.append(OcrRequest(
            page=int(number),
            region=None,
            priority=priorities.get(section, 5),
            reason=";".join(page_coverage.reasons) or page_coverage.status,
            mode="page",
            expected_benefit=round(benefit, 3),
            budget_key=section,
            evidence={
                "coverage_status": page_coverage.status,
                "cjk_characters": page_coverage.cjk_characters,
                "amount_tokens": page_coverage.amount_tokens,
                "table_region": int(number) in region_pages,
                "section": section,
            },
        ))
    requests.sort(key=lambda item: (item.priority, -item.expected_benefit, item.page))
    accepted: list[OcrRequest] = []
    used = {key: 0 for key in budgets}
    for request in requests:
        if len(accepted) >= page_budget:
            skipped.append({**request.to_dict(), "reason": "page_budget_exhausted"})
            continue
        if used[request.budget_key] >= budgets[request.budget_key]:
            skipped.append({**request.to_dict(), "reason": "section_budget_exhausted"})
            continue
        accepted.append(request)
        used[request.budget_key] += 1
    return {
        "schema_version": 1,
        "requests": [item.to_dict() for item in accepted],
        "skipped": skipped,
        "budget": {
            "page_budget": page_budget,
            "section_budget": section_budget,
            "per_section": budgets,
            "used": used,
        },
        "candidate_count": len(requests) + len([item for item in skipped if "page" in item and "coverage_status" in item]),
    }


__all__ = ["OcrRequest", "plan_ocr_requests"]
