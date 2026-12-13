"""Coverage projection for structural verification."""
from __future__ import annotations

from typing import Any

from audit_core.facts import FactCollection

from ..coverage import build_coverage as build_fact_coverage
from .models import ExecutionRunResult
from .projection import merge_reason_histograms, summarize_level


class VerificationCoverageFactory:
    def build(self, collection: FactCollection, catalog: list[dict[str, Any]],
              checks: list[Any], table_report: Any,
              run: ExecutionRunResult) -> dict[str, Any]:
        base = build_fact_coverage(collection, catalog, checks)
        levels = {
            level: summarize_level(checks, level, run.level_metrics.get(level))
            for level in ("L1", "L2", "L3")
        }
        coverage = {
            **base,
            "status": "COVERED" if checks else "FACTS_ONLY",
            "verification": {
                "profile": "achieve",
                "levels": levels,
                "unresolved_total": sum(
                    int(item.get("not_verifiable") or 0)
                    for item in levels.values()
                ),
                "gap_reasons": merge_reason_histograms(levels),
            },
        }
        coverage["table_relations"] = dict(table_report.summary)
        coverage["relation_gap_count"] = 0
        coverage["relation_gaps"] = []
        return coverage


__all__ = ["VerificationCoverageFactory"]
