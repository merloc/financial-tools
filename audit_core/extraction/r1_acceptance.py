"""Compare legacy and R1 extraction metrics without reading source amounts."""
from __future__ import annotations

from typing import Any


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _metric(payload: dict[str, Any], *path: str) -> float:
    value: Any = payload
    for key in path:
        if not isinstance(value, dict):
            return 0.0
        value = value.get(key)
    return _number(value)


def compare_r1_runs(
    legacy: dict[str, Any],
    r1: dict[str, Any],
    *,
    min_checks: int = 0,
) -> dict[str, Any]:
    """Return an explicit switch decision from two diagnostic snapshots."""
    legacy_facts = _metric(legacy, "fact_count")
    r1_facts = _metric(r1, "fact_count")
    legacy_checks = _metric(legacy, "check_count")
    r1_checks = _metric(r1, "check_count")
    legacy_note_facts = _metric(legacy, "note_fact_count")
    r1_note_facts = _metric(r1, "note_fact_count")
    legacy_starts = _metric(legacy, "ocr_process_starts")
    r1_starts = _metric(r1, "ocr_process_starts")
    high_confidence_errors = _metric(r1, "high_confidence_error_count")
    reasons: list[str] = []
    if r1_facts < legacy_facts:
        reasons.append("fact_count_regressed")
    if r1_checks < legacy_checks:
        reasons.append("check_count_regressed")
    if r1_note_facts < legacy_note_facts:
        reasons.append("note_fact_count_regressed")
    if min_checks and r1_checks < min_checks:
        reasons.append("minimum_checks_not_met")
    if high_confidence_errors > 0:
        reasons.append("high_confidence_errors")
    if r1_starts > legacy_starts and legacy_starts > 0:
        reasons.append("ocr_process_starts_regressed")
    if r1.get("structure_status") not in (None, "", "final"):
        reasons.append("structure_not_final")
    return {
        "approved": not reasons,
        "reasons": reasons,
        "metrics": {
            "legacy": {
                "fact_count": int(legacy_facts),
                "check_count": int(legacy_checks),
                "note_fact_count": int(legacy_note_facts),
                "ocr_process_starts": int(legacy_starts),
            },
            "r1": {
                "fact_count": int(r1_facts),
                "check_count": int(r1_checks),
                "note_fact_count": int(r1_note_facts),
                "ocr_process_starts": int(r1_starts),
                "high_confidence_error_count": int(high_confidence_errors),
                "structure_status": str(r1.get("structure_status") or ""),
            },
        },
    }


__all__ = ["compare_r1_runs"]
