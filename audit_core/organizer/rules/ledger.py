"""Rule-level execution and gap ledger."""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from .models import RuleDefinition, RuleLedgerEntry


def build_rule_ledger(definitions: Iterable[RuleDefinition],
                      checks: Iterable[Any],
                      gaps: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    checks_by_reference: dict[str, list[Any]] = {}
    for check in checks:
        reference_id = str((getattr(check, "metadata", {}) or {}).get("reference_id") or "")
        if reference_id:
            checks_by_reference.setdefault(reference_id, []).append(check)
    gaps_by_reference: dict[str, list[dict[str, Any]]] = {}
    for gap in gaps:
        reference_id = str(gap.get("reference_id") or "")
        if reference_id:
            gaps_by_reference.setdefault(reference_id, []).append(dict(gap))

    ledger = []
    for definition in definitions:
        matching_checks = checks_by_reference.get(definition.reference_id, [])
        matching_gaps = gaps_by_reference.get(definition.reference_id, [])
        roles = [
            {
                "role": role.role,
                "concepts": list(role.concepts),
                "status": "required" if role.required else "optional",
            }
            for role in definition.roles
        ]
        if definition.implementation_status == "planned":
            entry = RuleLedgerEntry(
                reference_id=definition.reference_id,
                category=definition.category,
                implementation_status="planned",
                applicability_status="unknown",
                execution_status="data_missing",
                evidence_status="missing",
                roles=roles,
                missing_reasons=["implementation_planned"],
                legacy_rule_ids=list(definition.legacy_rule_ids),
            )
        elif matching_checks:
            evidence_ids = []
            for check in matching_checks:
                evidence_ids.extend(
                    str(item.get("fact_id") or "")
                    for item in getattr(check, "evidence", []) or []
                    if item.get("fact_id")
                )
            entry = RuleLedgerEntry(
                reference_id=definition.reference_id,
                category=definition.category,
                implementation_status="implemented",
                applicability_status="applicable",
                execution_status="executed",
                evidence_status="complete",
                roles=roles,
                check_keys=[str(check.key) for check in matching_checks],
                legacy_rule_ids=list(definition.legacy_rule_ids),
                missing_reasons=[],
            )
            entry.roles.append({
                "role": "evidence_fact_ids",
                "status": "bound",
                "fact_ids": sorted(set(evidence_ids)),
            })
        elif matching_gaps:
            reasons = sorted({
                str(reason)
                for gap in matching_gaps
                for reason in gap.get("reasons") or (gap.get("reason"),)
                if reason
            })
            entry = RuleLedgerEntry(
                reference_id=definition.reference_id,
                category=definition.category,
                implementation_status="implemented",
                applicability_status="applicable",
                execution_status="data_missing",
                evidence_status="missing",
                roles=roles,
                missing_reasons=reasons or ["evidence_incomplete"],
                check_keys=[],
                legacy_rule_ids=list(definition.legacy_rule_ids),
            )
        else:
            entry = RuleLedgerEntry(
                reference_id=definition.reference_id,
                category=definition.category,
                implementation_status="implemented",
                applicability_status="not_applicable",
                execution_status="not_applicable",
                evidence_status="missing",
                roles=roles,
                missing_reasons=["target_or_scope_not_observed"],
                legacy_rule_ids=list(definition.legacy_rule_ids),
            )
        ledger.append(entry.to_dict())
    return ledger


def summarize_rule_ledger(ledger: Iterable[dict[str, Any]]) -> dict[str, Any]:
    ledger = list(ledger)
    implementation = Counter(str(item.get("implementation_status") or "") for item in ledger)
    execution = Counter(str(item.get("execution_status") or "") for item in ledger)
    evidence = Counter(str(item.get("evidence_status") or "") for item in ledger)
    missing = Counter(
        str(reason)
        for item in ledger
        for reason in item.get("missing_reasons") or []
    )
    return {
        "item_count": len(ledger),
        "implementation_status_counts": dict(sorted(implementation.items())),
        "execution_status_counts": dict(sorted(execution.items())),
        "evidence_status_counts": dict(sorted(evidence.items())),
        "missing_reason_counts": dict(missing.most_common()),
    }
