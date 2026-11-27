"""Explain structural candidate filtering without using the target amount."""
from __future__ import annotations

import re

from .facts import CONFLICT, MATCH, UNKNOWN
from .units import units_convertible


def candidate_decisions(candidates, *, scope, period, period_type, currency, unit):
    target_year = re.search(r"20\d{2}", str(period))
    decisions = []
    for item in candidates:
        checks = {}
        for name, target, actual in (("scope", scope, item.get("scope")),
                                     ("currency", currency, item.get("currency"))):
            checks[name] = UNKNOWN if not target or not actual or actual == "未知" or target == "未知" else (
                MATCH if target == actual else CONFLICT)
        actual_period = str(item.get("period") or "")
        checks["period"] = UNKNOWN if not target_year or not actual_period else (
            MATCH if actual_period == target_year.group() else CONFLICT)
        actual_type = item.get("period_type")
        checks["period_type"] = UNKNOWN if not period_type or not actual_type else (
            MATCH if actual_type == period_type else CONFLICT)
        actual_unit = item.get("unit")
        checks["unit"] = UNKNOWN if not unit or not actual_unit else (
            MATCH if units_convertible(unit, actual_unit) else CONFLICT)
        checks["concept"] = CONFLICT if item.get("rejection") else MATCH if item.get("match_basis") else UNKNOWN
        checks["source"] = MATCH if item.get("source_type") in ("CITED_NOTE", "NOTE_CHILD_TABLE") else (
            UNKNOWN if item.get("source_type") in ("RELATED_STATEMENT", "SEGMENT_DISCLOSURE") else CONFLICT)
        reasons = [f"{name}:{state}" for name, state in checks.items() if state != MATCH]
        if item.get("rejection"):
            reasons.append(item["rejection"])
        decisions.append({"candidate_id": item["id"], "constraints": checks,
                          "status": "excluded" if CONFLICT in checks.values() else
                                    "incomplete" if UNKNOWN in checks.values() else "complete",
                          "reasons": reasons})
    return decisions
