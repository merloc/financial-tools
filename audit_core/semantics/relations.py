"""Guard derived facts against incomplete groups and circular evidence."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from audit_core.facts import AmountFact


@dataclass(frozen=True)
class Derivation:
    id: str
    formula_id: str
    target_fact_id: str
    components: tuple[tuple[str, Decimal], ...]
    completeness_evidence: str
    mutually_exclusive: bool


def derive_amount(derivation: Derivation, facts: dict[str, AmountFact], existing: dict[str, Derivation] | None = None):
    existing = existing or {}
    if not derivation.completeness_evidence or not derivation.mutually_exclusive:
        return "INCOMPLETE_DERIVATION", None
    ids = [fact_id for fact_id, _ in derivation.components]
    if len(ids) != len(set(ids)) or any(fact_id not in facts for fact_id in ids):
        return "INCOMPLETE_DERIVATION", None
    if derivation.target_fact_id in ids:
        return "CIRCULAR_DERIVATION", None

    def reaches_target(fact_id, seen):
        if fact_id == derivation.target_fact_id:
            return True
        if fact_id in seen or fact_id not in existing:
            return False
        return any(reaches_target(child, seen | {fact_id}) for child, _ in existing[fact_id].components)

    if any(reaches_target(fact_id, set()) for fact_id in ids):
        return "CIRCULAR_DERIVATION", None
    first = facts[ids[0]]
    if any((facts[fact_id].document_sha256, facts[fact_id].entity, facts[fact_id].scope,
            facts[fact_id].period, facts[fact_id].currency, facts[fact_id].unit) !=
           (first.document_sha256, first.entity, first.scope, first.period, first.currency, first.unit)
           for fact_id in ids[1:]):
        return "INCOMPARABLE_COMPONENTS", None
    return "DERIVED", sum((facts[fact_id].value * coefficient for fact_id, coefficient in derivation.components),
                          Decimal(0))
