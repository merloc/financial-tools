"""Privacy-preserving diagnostics for structural verification."""
from __future__ import annotations

from collections import Counter
from typing import Any

from audit_core.facts import FactCollection

from .models import ExecutionRunResult
from .projection import legacy_check_counters, merge_reason_histograms


class VerificationDiagnosticsFactory:
    def build(self, collection: FactCollection, checks: list[Any],
              run: ExecutionRunResult, table_report: Any,
              stage: str) -> dict[str, Any]:
        levels = {}
        for level in ("L1", "L2", "L3"):
            metrics = dict(run.level_metrics.get(level) or {})
            levels[level] = {
                **metrics,
                "check_count": sum(
                    check.check_level == level for check in checks
                ),
                "conclusions": dict(Counter(
                    check.effective_conclusion or check.conclusion
                    for check in checks if check.check_level == level
                )),
            }
        counters = legacy_check_counters(checks)
        return {
            "producer": "data_organizer",
            "execution_profile": "achieve",
            "stage": stage,
            "fact_count": len(collection.facts),
            "pending_count": len(collection.pending),
            "check_count": len(checks),
            "numeric_check_count": counters["numeric_check_count"],
            "note_check_count": counters["note_check_count"],
            "note_internal_check_count": counters["note_internal_check_count"],
            "movement_check_count": counters["movement_check_count"],
            "relation_gap_count": 0,
            "relation_gaps": [],
            "verification": {
                "levels": levels,
                "gap_reasons": merge_reason_histograms(levels),
            },
            "rule_ledger": [],
            "table_relations": table_report.to_dict(),
            "boundary": "FACT_ONLY; structural verification only",
        }


__all__ = ["VerificationDiagnosticsFactory"]
