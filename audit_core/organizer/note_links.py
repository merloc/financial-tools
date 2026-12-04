"""Deterministic main-statement to note links without amount selection."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Iterable

from audit_core.facts import AmountFact, MAIN_STATEMENTS


def _period_key(fact: AmountFact) -> tuple[str, str, str, str, str]:
    period = fact.period
    return (
        period.kind, period.as_of, period.start_date,
        period.end_date, period.restatement,
    )


def build_note_link_ledger(
    main_facts: Iterable[AmountFact],
    note_facts: Iterable[AmountFact],
    *,
    apply_links: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    """Link unique note totals by metadata; amounts never participate."""
    main_facts = list(main_facts)
    note_facts = list(note_facts)
    totals: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    for note in note_facts:
        if note.measure_role != "note_total":
            continue
        key = (
            str(note.evidence.get("note_reference") or ""),
            str(note.scope or "unknown"),
            str(note.concept_id or "unknown"),
            _period_key(note),
            str(note.currency or ""),
            str(note.unit or ""),
        )
        totals[key].append(note)
    ledger: list[dict[str, Any]] = []
    linked = 0
    for main in main_facts:
        statement = str(main.evidence.get("statement_type") or "")
        reference = str(main.evidence.get("note_reference") or "")
        if statement not in MAIN_STATEMENTS:
            state = "not_applicable"
        elif not reference:
            state = "data_missing"
        else:
            key = (
                reference,
                str(main.scope or "unknown"),
                str(main.concept_id or "unknown"),
                _period_key(main),
                str(main.currency or ""),
                str(main.unit or ""),
            )
            candidates = totals.get(key, [])
            if not candidates:
                state = "data_missing"
            elif len(candidates) > 1:
                state = "conflict"
            else:
                state = "linked"
                if apply_links:
                    note = candidates[0]
                    multiplier = Decimal("-1") if main.value * note.value < 0 else Decimal("1")
                    links = list(note.evidence.get("note_links") or [])
                    links.append({
                        "main_fact_id": main.id,
                        "basis": "note_reference_concept_scope_period_currency_unit",
                        "source_multiplier": str(multiplier),
                        "presentation_rule": "generic_opposite_sign" if multiplier != 1 else "",
                    })
                    note.evidence["note_links"] = links
                linked += 1
        ledger.append({
            "main_fact_id": main.id,
            "note_reference": reference,
            "statement_type": statement,
            "concept_id": main.concept_id,
            "scope": main.scope,
            "period": _period_key(main),
            "status": state,
        })
    return ledger, linked


__all__ = ["build_note_link_ledger"]
