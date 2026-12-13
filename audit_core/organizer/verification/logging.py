"""Bounded log projection for legacy and structural verification runs."""
from __future__ import annotations

from collections import Counter
from typing import Any, Protocol, Sequence

from audit_core.contracts.results import CheckResult
from observability.contracts import LogEmitter, emit_safely


class ExecutionLogReporter(Protocol):
    def report(self, checks: Sequence[CheckResult], coverage: dict[str, Any],
               emitter: LogEmitter | None) -> None: ...


class LegacyLogReporter:
    """Preserve legacy event names, order and payload."""

    def report(self, checks: Sequence[CheckResult], coverage: dict[str, Any],
               emitter: LogEmitter | None) -> None:
        for group, count in Counter(
            check.kind or "unknown" for check in checks
        ).items():
            emit_safely(emitter, "analysis.check_group_completed",
                        data={"group": group, "count": count})
        emit_safely(emitter, "analysis.coverage_computed", data={
            "coverage_status": str(coverage.get("status") or ""),
            "fact_count": int(coverage.get("fact_count") or 0),
            "check_count": len(checks),
        })


class VerificationLogReporter:
    def __init__(self, *, plan_name: str, producer_count: int,
                 semantic_catalog_loaded: bool = False):
        self.plan_name = plan_name
        self.producer_count = producer_count
        self.semantic_catalog_loaded = semantic_catalog_loaded

    def report(self, checks: Sequence[CheckResult], coverage: dict[str, Any],
               emitter: LogEmitter | None) -> None:
        verification = dict(coverage.get("verification") or {})
        levels = dict(verification.get("levels") or {})
        emit_safely(emitter, "analysis.execution_plan_selected", data={
            "execution_profile": "achieve",
            "plan_name": self.plan_name,
            "producer_count": self.producer_count,
            "semantic_catalog_loaded": self.semantic_catalog_loaded,
        })
        for level in ("L1", "L2", "L3"):
            item = dict(levels.get(level) or {})
            data = {
                "check_level": level,
                "candidates_count": int(
                    item.get("candidates")
                    or item.get("reference_needs")
                    or 0
                ),
                "generated_count": int(item.get("generated") or 0),
                "passed_count": int(item.get("passed") or 0),
                "failed_count": int(item.get("failed") or 0),
                "not_verifiable_count": int(item.get("not_verifiable") or 0),
                "not_applicable_count": int(
                    item.get("single_component_not_applicable") or 0
                ),
            }
            if level == "L2":
                data["reference_need_count"] = int(item.get("reference_needs") or 0)
                data["matched_count"] = int(item.get("matched") or 0)
            emit_safely(emitter, "analysis.verification_level_completed", data=data)
        for level in ("L1", "L3"):
            sources = dict((levels.get(level) or {}).get("component_sources") or {})
            for source, count in sources.items():
                emit_safely(emitter, "analysis.structural_source_summarized", data={
                    "check_level": level,
                    "component_source": str(source),
                    "count": int(count),
                })
        for basis, count in dict(
            (levels.get("L2") or {}).get("match_basis") or {}
        ).items():
            emit_safely(emitter, "analysis.note_match_basis_summarized", data={
                "check_level": "L2",
                "match_basis": str(basis),
                "count": int(count),
            })
        for level in ("L1", "L2", "L3"):
            gaps = dict((levels.get(level) or {}).get("gaps_by_reason") or {})
            for reason, count in gaps.items():
                emit_safely(emitter, "analysis.verification_gap_summarized", data={
                    "check_level": level,
                    "reason_code": str(reason),
                    "count": int(count),
                })
        emit_safely(emitter, "analysis.coverage_computed", data={
            "execution_profile": "achieve",
            "coverage_status": str(coverage.get("status") or ""),
            "fact_count": int(coverage.get("fact_count") or 0),
            "check_count": len(checks),
            "verification_unresolved_total": int(
                verification.get("unresolved_total") or 0
            ),
        })


__all__ = ["ExecutionLogReporter", "LegacyLogReporter", "VerificationLogReporter"]
