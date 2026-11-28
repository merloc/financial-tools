"""Main-statement to note matching using AmountFacts and note references only."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from audit_core.contracts.results import CheckResult, NOTE_RECONCILIATION
from audit_core.facts import MAIN_STATEMENTS, AmountFact

from .fact_book import FactBook, FactKey, FactSelection, period_label
from .relations import _decimal, _fact_evidence, _result_key

NOTE_STATEMENT = "附注"


def _note_key(main_key: FactKey) -> FactKey:
    return FactKey(
        statement_type=NOTE_STATEMENT,
        scope=main_key.scope,
        period=main_key.period,
        currency=main_key.currency,
        unit=main_key.unit,
        concept_id=main_key.concept_id,
    )


def _note_check(main: FactSelection, note: FactSelection, note_reference: str, *,
                source_id: str, source_name: str, tolerance: Decimal) -> CheckResult:
    main_fact = main.fact
    note_fact = note.fact
    statement = str(main_fact.evidence.get("statement_type") or "") if main_fact else ""
    scope = main_fact.scope if main_fact else main.key.scope
    period = period_label(main_fact.period) if main_fact else "期间未知"
    label = (str(main_fact.evidence.get("raw_label") or main_fact.concept_id)
             if main_fact else main.key.concept_id)
    legacy_id = (f"GEN-NOTE-{main.key.concept_id}-{scope}-{main.key.period}-"
                 f"{main.key.currency}-{main.key.unit}")
    key = _result_key(source_id, legacy_id)
    evidence = []
    if main_fact is not None:
        evidence.append(_fact_evidence(main_fact, role="main", statement=statement))
    if note_fact is not None:
        evidence.append(_fact_evidence(note_fact, role="note", statement=NOTE_STATEMENT))
    difference = None
    if main_fact is not None and note_fact is not None:
        difference = note_fact.value - main_fact.value
        conclusion = "一致" if abs(difference) <= tolerance else "不一致"
        resolution_status = "CONFIRMED"
    else:
        conclusion = "无法核对"
        resolution_status = note.reason_code if note.reason_code != "CONFIRMED" else "NOT_FOUND_AMOUNT"
    candidates = [decision.to_dict() for selection in (main, note)
                  for decision in selection.decisions if not decision.selected]
    return CheckResult(
        key=key,
        kind=NOTE_RECONCILIATION,
        source_id=source_id,
        source_name=source_name,
        category="附注主表核对",
        scope=f"{scope} {period}",
        period=period,
        title=f"{label}主表与附注核对",
        description=f"主表{label}与附注 {note_reference} 同口径金额核对",
        formula="附注金额 - 主表金额",
        calculated=_decimal(note_fact.value) if note_fact is not None else None,
        disclosed=_decimal(main_fact.value) if main_fact is not None else None,
        difference=_decimal(difference) if difference is not None else None,
        conclusion=conclusion,
        severity="中" if conclusion == "不一致" else "—",
        confidence=min((fact.confidence for fact in (main_fact, note_fact) if fact is not None),
                       default=0.0),
        evidence=evidence,
        section="reconciliation",
        currency=main.key.currency,
        unit=main.key.unit,
        candidates=candidates,
        resolution_status=resolution_status,
        legacy_id=legacy_id,
        metadata={
            "note_reference": note_reference,
            "tolerance": _decimal(tolerance),
            "main_fact_id": main_fact.id if main_fact is not None else "",
            "note_fact_id": note_fact.id if note_fact is not None else "",
            "reason_code": resolution_status,
            "evidence_fact_ids": [fact.id for fact in (main_fact, note_fact) if fact is not None],
        },
    )


def evaluate_notes(book: FactBook, *, source_id: str, source_name: str,
                   tolerance: Decimal = Decimal("1")
                   ) -> tuple[list[CheckResult], list[Any]]:
    checks: list[CheckResult] = []
    candidate_decisions = []
    seen: set[FactKey] = set()
    for main_fact in book.facts:
        statement = str(main_fact.evidence.get("statement_type") or "")
        note_reference = str(main_fact.evidence.get("note_reference") or "").strip()
        if statement not in MAIN_STATEMENTS or not note_reference:
            continue
        main_key = book.key_for(main_fact)
        if main_key in seen:
            continue
        seen.add(main_key)
        main = book.unique(main_key)
        note = book.unique(_note_key(main_key), note_reference=note_reference)
        candidate_decisions.extend(decision for selection in (main, note)
                                   for decision in selection.decisions)
        checks.append(_note_check(main, note, note_reference,
                                  source_id=source_id, source_name=source_name,
                                  tolerance=tolerance))
    return checks, candidate_decisions

