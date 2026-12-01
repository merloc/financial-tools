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
    """Compatibility view over the unified planner.

    Legacy callers receive the same target graph using ``requests`` as an alias.
    Page/section budgets intentionally do not remove valid targets; execution
    resources are controlled by :class:`OcrBatchScheduler`.
    """
    from audit_core.extraction.ocr_tasks import plan_ocr_graph

    graph = plan_ocr_graph(
        list(pages), list(coverage), navigation=navigation,
        candidate_regions=candidate_regions, policy=policy,
    )
    return {
        **graph,
        "requests": list(graph.get("targets") or []),
        "budget": {
            "semantics": "batch_schedule_only",
            "page_budget": None,
            "section_budget": None,
            "deferred_targets_must_resume": True,
        },
        "candidate_count": len(graph.get("targets") or []) + len(graph.get("skipped") or []),
    }


__all__ = ["OcrRequest", "plan_ocr_requests"]
