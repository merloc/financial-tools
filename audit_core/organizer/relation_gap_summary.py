"""Count relation gaps globally, by kind, and by report domain."""
from __future__ import annotations

from collections import Counter
from typing import Any


GAP_KIND_DOMAINS = {
    "main_note_relation": (
        "main_note_usage",
        "main_note_correspondence",
    ),
    "internal_check": (
        "table_total_sum",
        "note_internal_sum",
    ),
}

def _row_reason_counts(row: dict[str, Any]) -> Counter[str]:
    counts: Counter[str] = Counter()
    gap_reason = str(row.get("gap_reason") or "")
    if gap_reason:
        counts[gap_reason] += 1
        return counts
    for reason in row.get("reasons") or []:
        if reason:
            counts[str(reason)] += 1
    return counts

def build_gap_counts_by_kind(
    gap_rows: list[dict[str, Any]],
) -> tuple[
    dict[str, dict[str, int]],
    dict[str, dict[str, int]],
]:
    reason_counts_by_kind: dict[str, Counter[str]] = {}
    subreason_counts_by_kind: dict[str, Counter[str]] = {}
    for row in gap_rows:
        kind = str(row.get("kind") or "unknown")
        reason_counts_by_kind.setdefault(kind, Counter()).update(
            _row_reason_counts(row),
        )
        subreason = str(row.get("gap_subreason") or "")
        if subreason:
            subreason_counts_by_kind.setdefault(kind, Counter())[subreason] += 1
    reasons = {
        kind: dict(counts.most_common())
        for kind, counts in sorted(reason_counts_by_kind.items())
    }
    subreasons = {
        kind: dict(counts.most_common())
        for kind, counts in sorted(subreason_counts_by_kind.items())
    }
    return reasons, subreasons

def build_gap_domain_summary(
    gap_rows: list[dict[str, Any]],
    *,
    reason_by_kind: dict[str, dict[str, int]] | None = None,
    subreason_by_kind: dict[str, dict[str, int]] | None = None,
) -> dict[str, dict[str, Any]]:
    if reason_by_kind is None or subreason_by_kind is None:
        reason_by_kind, subreason_by_kind = build_gap_counts_by_kind(gap_rows)
    kind_counts = Counter(str(row.get("kind") or "unknown") for row in gap_rows)
    summary: dict[str, dict[str, Any]] = {}
    for domain, kinds in GAP_KIND_DOMAINS.items():
        reason_counts: Counter[str] = Counter()
        subreason_counts: Counter[str] = Counter()
        for kind in kinds:
            reason_counts.update(reason_by_kind.get(kind, {}))
            subreason_counts.update(subreason_by_kind.get(kind, {}))
        summary[domain] = {
            "kinds": list(kinds),
            "count": sum(kind_counts[kind] for kind in kinds),
            "kind_counts": {
                kind: kind_counts[kind] for kind in kinds if kind_counts[kind]
            },
            "reason_counts": dict(reason_counts.most_common()),
            "subreason_counts": dict(subreason_counts.most_common()),
        }
    return summary

def _gap_reason_counts(
    gap_rows: list[dict[str, Any]],
) -> tuple[Counter[str], Counter[str]]:
    reason_counts: Counter[str] = Counter()
    for row in gap_rows:
        gap_reason = str(row.get("gap_reason") or "")
        if gap_reason:
            reason_counts[gap_reason] += 1
            continue
        for reason in row.get("reasons") or []:
            if reason:
                reason_counts[str(reason)] += 1
    subreason_counts = Counter(
        str(row.get("gap_subreason") or "")
        for row in gap_rows
        if row.get("gap_subreason")
    )
    return reason_counts, subreason_counts

__all__ = [
    "GAP_KIND_DOMAINS",
    "build_gap_counts_by_kind",
    "build_gap_domain_summary",
]
