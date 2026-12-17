"""Profile-neutral counters and level summaries for logs and diagnostics."""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from audit_core.contracts.results import CheckResult


def legacy_check_counters(checks: Iterable[CheckResult]) -> dict[str, int]:
    """Compatibility counters: check_level first, legacy kind only when empty."""
    checks = list(checks)
    levels = Counter(check.check_level for check in checks if check.check_level)
    legacy_numeric = sum(
        1 for check in checks
        if not check.check_level and check.kind == "numeric_reconciliation"
    )
    legacy_note = sum(
        1 for check in checks
        if not check.check_level and check.kind == "note_reconciliation"
    )
    legacy_note_internal = sum(
        1 for check in checks
        if not check.check_level and check.category == "附注内部勾稽"
    )
    legacy_movement = sum(
        1 for check in checks
        if not check.check_level and check.kind == "reasonableness"
    )
    return {
        "numeric_check_count": levels.get("L1", 0) + legacy_numeric,
        "note_check_count": (
            levels.get("L2", 0) + levels.get("L3", 0) + legacy_note
        ),
        "note_internal_check_count": levels.get("L3", 0) + legacy_note_internal,
        "movement_check_count": legacy_movement,
    }


def formal_check_metrics(checks: Iterable[CheckResult]) -> dict[str, Any]:
    checks = list(checks)
    conclusions = Counter(
        str(check.effective_conclusion or check.conclusion or "未判定")
        for check in checks
    )
    passed = conclusions.get("一致", 0)
    failed = conclusions.get("不一致", 0)
    reference_not_applicable = conclusions.get("不适用", 0)
    source_not_disclosed = conclusions.get("源文未披露", 0)
    generated = len(checks)
    executed = passed + failed
    not_verifiable = conclusions.get("无法核对", 0)
    if generated == 0:
        status = "invalid"
    elif executed + reference_not_applicable + source_not_disclosed == 0:
        status = "incomplete"
    else:
        status = "ok"
    return {
        "contract_version": "R6.1.3-1",
        "generated": generated,
        "eligible": generated,
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "not_verifiable": not_verifiable,
        "not_applicable": 0,
        "reference_not_applicable": reference_not_applicable,
        "source_not_disclosed": source_not_disclosed,
        "status": status,
        "conclusion_counts": dict(conclusions.most_common()),
    }


def summarize_level(checks: Iterable[CheckResult], level: str,
                    metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    metrics = dict(metrics or {})
    level_checks = [check for check in checks if check.check_level == level]
    passed = int(metrics.get("passed") or 0)
    failed = int(metrics.get("failed") or 0)
    summary = {
        "candidates": int(
            metrics.get("candidates")
            or metrics.get("reference_needs")
            or len(level_checks)
        ),
        "generated": int(metrics.get("generated") or len(level_checks)),
        "checked": passed + failed,
        "passed": passed,
        "failed": failed,
        "not_verifiable": int(metrics.get("not_verifiable") or 0),
        "not_applicable": int(metrics.get("not_applicable") or 0),
        "reference_not_applicable": int(
            metrics.get("reference_not_applicable") or 0
        ),
        "source_not_disclosed": int(
            metrics.get("source_not_disclosed") or 0
        ),
    }
    if level == "L2":
        summary["reference_needs"] = int(
            metrics.get("reference_needs") or len(level_checks)
        )
        summary["matched"] = int(metrics.get("matched") or 0)
        summary["match_basis"] = dict(metrics.get("match_basis") or {})
        summary["main_note_ref_count"] = int(
            metrics.get("main_note_ref_count") or 0
        )
        summary["note_fact_ref_coverage"] = float(
            metrics.get("note_fact_ref_coverage") or 0.0
        )
        summary["note_ref_missing_count"] = int(
            metrics.get("note_ref_missing_count") or 0
        )
        summary["note_target_candidate_count"] = int(
            metrics.get("note_target_candidate_count") or 0
        )
        summary["period_lane_missing_count"] = int(
            metrics.get("period_lane_missing_count") or 0
        )
        summary["title_identity_conflict_count"] = int(
            metrics.get("title_identity_conflict_count") or 0
        )
        summary["multiple_target_count"] = int(
            metrics.get("multiple_target_count") or 0
        )
        summary["unique_target_resolution_rate"] = float(
            metrics.get("unique_target_resolution_rate") or 0.0
        )
    if level in {"L1", "L3"}:
        summary["component_sources"] = dict(
            metrics.get("component_sources") or {}
        )
        for name in (
            "candidate_not_found",
            "structure_incomplete",
            "numeric_closure_candidates",
            "candidate_ambiguous",
        ):
            summary[name] = int(metrics.get(name) or 0)
    if level == "L3":
        summary["single_component_not_applicable"] = int(
            metrics.get("single_component_not_applicable") or 0
        )
    summary["gaps_by_reason"] = dict(metrics.get("gaps_by_reason") or {})
    return summary


def merge_reason_histograms(levels: dict[str, dict[str, Any]]) -> dict[str, int]:
    merged: Counter[str] = Counter()
    for level in levels.values():
        merged.update(dict(level.get("gaps_by_reason") or {}))
    return dict(merged)


__all__ = [
    "formal_check_metrics",
    "legacy_check_counters",
    "merge_reason_histograms",
    "summarize_level",
]
