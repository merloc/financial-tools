"""Rule-level execution and gap ledger."""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from .models import RuleDefinition, RuleLedgerEntry, RuleOutcome


def build_rule_ledger(definitions: Iterable[RuleDefinition],
                      outcomes: Iterable[RuleOutcome],
                      gaps: Iterable[dict[str, Any]] | None = None
                      ) -> list[dict[str, Any]]:
    outcomes = list(outcomes)
    if gaps is not None:
        # Compatibility adapter for callers that still provide checks/gaps.
        # Production DataOrganizer passes RuleOutcome only.
        converted = []
        for outcome in outcomes:
            if isinstance(outcome, RuleOutcome):
                converted.append(outcome)
            else:
                reference_id = str(
                    (getattr(outcome, "metadata", {}) or {}).get("reference_id") or ""
                )
                converted.append(RuleOutcome(
                    reference_id=reference_id,
                    rule_id=str(getattr(outcome, "display_id", "") or getattr(outcome, "key", "")),
                    family="legacy",
                    applicability_status="applicable",
                    execution_status="executed",
                    evidence_status="complete",
                    check=outcome,
                    tracked=bool(reference_id),
                ))
        for gap in gaps:
            reference_id = str(gap.get("reference_id") or "")
            converted.append(RuleOutcome(
                reference_id=reference_id,
                rule_id=str(gap.get("rule_id") or ""),
                family="legacy",
                applicability_status="applicable",
                execution_status="data_missing",
                evidence_status="missing",
                gap=dict(gap),
                missing_reasons=list(gap.get("reasons") or (gap.get("reason"),)),
                tracked=bool(reference_id),
            ))
        outcomes = converted
    outcomes_by_reference: dict[str, list[RuleOutcome]] = {}
    for outcome in outcomes:
        if outcome.tracked and outcome.reference_id:
            outcomes_by_reference.setdefault(outcome.reference_id, []).append(outcome)

    ledger = []
    for definition in definitions:
        matching_outcomes = outcomes_by_reference.get(definition.reference_id, [])
        matching_checks = [
            outcome.check for outcome in matching_outcomes
            if outcome.check is not None
        ]
        missing_outcomes = [
            outcome for outcome in matching_outcomes
            if outcome.execution_status in {"data_missing", "review_required", "implementation_error"}
        ]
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
        elif missing_outcomes:
            reasons = sorted({
                str(reason)
                for outcome in missing_outcomes
                for reason in outcome.missing_reasons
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
            for outcome in missing_outcomes:
                entry.roles.extend(outcome.roles)
        elif any(outcome.execution_status == "not_applicable" for outcome in matching_outcomes):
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


def compact_rule_ledger(ledger: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = (
        "reference_id", "category", "implementation_status", "applicability_status",
        "execution_status", "evidence_status", "missing_reasons", "check_keys",
        "legacy_rule_ids",
    )
    return [
        {key: item.get(key) for key in keys}
        for item in ledger
    ]
