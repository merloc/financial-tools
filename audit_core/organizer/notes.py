"""Main-statement to note matching using AmountFacts and note references only."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from audit_core.contracts.results import CheckResult, NOTE_RECONCILIATION
from audit_core.facts import fact_readiness, fact_is_rule_ready
from audit_core.note_refs import parse_reference

from .fact_book import FactBook, FactKey, FactSelection, period_label
from .relations import _decimal, _fact_evidence, _result_key
from .verification.note_needs import iter_note_needs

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
                source_id: str, source_name: str, tolerance: Decimal,
                link_id: str = "", source_multiplier: Decimal | None = None,
                presentation_rule: str = "") -> CheckResult:
    main_fact = main.fact
    note_fact = note.fact
    statement = str(main_fact.evidence.get("statement_type") or "") if main_fact else ""
    scope = main_fact.scope if main_fact else main.key.scope
    period = period_label(main_fact.period) if main_fact else "期间未知"
    label = (str(main_fact.evidence.get("raw_label") or main_fact.concept_id)
             if main_fact else main.key.concept_id)
    display_id = (
        f"GEN-NOTE-{main.key.concept_id}-{scope}-{main.key.period}-"
        f"{main.key.currency}-{main.key.unit}-"
        f"{main_fact.id if main_fact is not None else 'unknown'}"
    )
    if link_id:
        display_id += f"-{link_id}"
    key = _result_key(source_id, display_id)
    evidence = []
    if main_fact is not None:
        evidence.append(_fact_evidence(main_fact, role="main", statement=statement))
    if note_fact is not None:
        evidence.append(_fact_evidence(note_fact, role="note", statement=NOTE_STATEMENT))
    difference = None
    calculated_note = None
    if main_fact is not None and note_fact is not None:
        multiplier = source_multiplier if source_multiplier is not None else Decimal(
            str(note_fact.evidence.get("source_multiplier") or "1"))
        normalized_note = note_fact.value * multiplier
        calculated_note = normalized_note
        difference = normalized_note - main_fact.value
        if abs(difference) <= tolerance:
            conclusion = "一致"
            resolution_status = "CONFIRMED"
        elif abs(normalized_note + main_fact.value) <= tolerance and normalized_note * main_fact.value < 0:
            conclusion = "待人工复核"
            resolution_status = "PRESENTATION_REVIEW"
        else:
            conclusion = "不一致"
            resolution_status = "CONFIRMED"
    else:
        conclusion = "无法核对"
        resolution_status = note.reason_code if note.reason_code != "CONFIRMED" else "NOT_FOUND_AMOUNT"
    candidates = [decision.to_dict() for selection in (main, note)
                  for decision in selection.decisions if not decision.selected]
    candidate_fact_ids = _candidate_fact_ids(note)
    main_evidence = main_fact.evidence if main_fact is not None else {}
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
        calculated=_decimal(calculated_note) if calculated_note is not None else None,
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
        display_id=display_id,
        metadata={
            "note_reference": note_reference,
            "tolerance": _decimal(tolerance),
            "main_fact_id": main_fact.id if main_fact is not None else "",
            "note_fact_id": note_fact.id if note_fact is not None else "",
            "source_multiplier": _decimal(source_multiplier) if source_multiplier is not None else "1",
            "presentation_rule": presentation_rule,
            "reason_code": resolution_status,
            "target_fact_id": note_fact.id if note_fact is not None else "",
            "candidate_fact_ids": candidate_fact_ids,
            "missing_reasons": [resolution_status] if conclusion == "无法核对" else [],
            "reference_evidence": {
                "note_reference": note_reference,
                "source": str(main_evidence.get("note_reference_source") or ""),
                "confidence": str(
                    main_evidence.get("note_reference_confidence") or ""
                ),
            },
            "evidence_fact_ids": [fact.id for fact in (main_fact, note_fact) if fact is not None],
        },
    )


def _candidate_fact_ids(*selections: FactSelection) -> list[str]:
    values: dict[str, None] = {}
    for selection in selections:
        for fact in selection.candidates:
            values.setdefault(str(fact.id), None)
        for decision in selection.decisions:
            if not decision.selected:
                values.setdefault(str(decision.fact_id), None)
    return list(values)


def _unresolved_gap(
    main: FactSelection,
    note: FactSelection,
    note_reference: str,
) -> dict[str, Any]:
    reason = note.reason_code if note.reason_code != "CONFIRMED" else "NOT_FOUND_AMOUNT"
    return {
        "kind": "note_link",
        "note_reference": note_reference,
        "main_fact_id": main.fact.id if main.fact is not None else "",
        "reason": reason,
        "resolution_status": reason,
        "candidate_fact_ids": _candidate_fact_ids(note),
    }


def evaluate_notes(book: FactBook, *, source_id: str, source_name: str,
                   tolerance: Decimal = Decimal("1"),
                   include_unresolved: bool = False,
                   retain_unresolved_gaps: bool = True,
                   allow_inline_note_markers: bool = False
                   ) -> tuple[list[CheckResult], list[Any], list[dict[str, Any]]]:
    checks: list[CheckResult] = []
    candidate_decisions = []
    gaps: list[dict[str, Any]] = []
    linked_main_ids: set[str] = set()
    for note_fact in book.facts:
        if not fact_readiness(note_fact).structure_ready:
            continue
        links = list(note_fact.evidence.get("note_links") or [])
        if not links:
            links = [{"main_fact_id": main_id} for main_id in note_fact.evidence.get("linked_main_fact_ids") or []]
        if note_fact.measure_role != "note_total" and not links:
            continue
        note_reference = str(note_fact.evidence.get("note_reference") or "").strip()
        for link in links:
            main_id = str(link.get("main_fact_id") or "")
            main_fact = book.get(str(main_id))
            if main_fact is None or not fact_is_rule_ready(main_fact):
                gaps.append({
                    "kind": "note_link",
                    "note_reference": note_reference,
                    "main_fact_id": str(main_id),
                    "reason": "LINKED_MAIN_FACT_NOT_FOUND",
                    "resolution_status": "LINKED_MAIN_FACT_NOT_FOUND",
                    "candidate_fact_ids": [note_fact.id],
                })
                continue
            main = FactSelection(book.key_for(main_fact), main_fact, (main_fact,), "CONFIRMED", ())
            note = FactSelection(book.key_for(note_fact), note_fact, (note_fact,), "CONFIRMED", ())
            check = _note_check(
                main, note, note_reference,
                source_id=source_id, source_name=source_name,
                tolerance=tolerance,
                link_id=str(link.get("result_id") or ""),
                source_multiplier=Decimal(str(link.get("source_multiplier") or "1"))
                if link.get("source_multiplier") is not None else None,
                presentation_rule=str(link.get("presentation_rule") or ""),
            )
            checks.append(check)
            if check.conclusion == "无法核对" and retain_unresolved_gaps:
                gaps.append(_unresolved_gap(main, note, note_reference))
            linked_main_ids.add(str(main_fact.id))

    # Continue after pre-bound links so every remaining main-statement note
    # reference is either checked or represented as an explicit gap.
    for need in iter_note_needs(
        book,
        allow_inline_note_markers=allow_inline_note_markers,
    ):
        main_fact = need.main
        if str(main_fact.id) in linked_main_ids:
            continue
        main_key = book.key_for(main_fact)
        note_reference = need.note_reference
        if not note_reference:
            continue
        # The candidate loop already identifies one physical main-statement fact.
        # Re-querying by semantic key would turn continuation rows into ambiguity.
        main = FactSelection(main_key, main_fact, (main_fact,), "CONFIRMED", ())
        parent_reference, child_reference = parse_reference(note_reference)
        child_reference = child_reference or str(
            main_fact.evidence.get("note_child_reference") or ""
        )
        note = book.unique(
            _note_key(main_key),
            note_reference=parent_reference or note_reference,
            note_child_reference=child_reference,
            measure_role="note_total",
            structure_ready_only=True,
        )
        candidate_decisions.extend(decision for selection in (main, note)
                                   for decision in selection.decisions)
        check = _note_check(main, note, note_reference,
                            source_id=source_id, source_name=source_name,
                            tolerance=tolerance)
        if check.conclusion == "无法核对":
            if retain_unresolved_gaps:
                gaps.append(_unresolved_gap(main, note, note_reference))
            if not include_unresolved:
                continue
        checks.append(check)
    return checks, candidate_decisions, gaps


def evaluate_note_internal(book: FactBook, *, source_id: str, source_name: str,
                           tolerance: Decimal = Decimal("1")
                           ) -> tuple[list[CheckResult], list[Any]]:
    """Check structurally grouped note subtotals and totals from AmountFacts."""
    checks: list[CheckResult] = []
    candidate_decisions: list[Any] = []
    for total in book.facts:
        if not fact_readiness(total).structure_ready:
            continue
        if total.measure_role != "note_total":
            continue
        component_ids = [str(item) for item in total.evidence.get("component_fact_ids") or []]
        if len(component_ids) < 2:
            continue
        components = [book.get(fact_id) for fact_id in component_ids]
        if any(item is None for item in components):
            continue
        component_facts = [item for item in components if item is not None]
        if any(not fact_readiness(item).structure_ready for item in component_facts):
            continue
        if any(item.measure_role not in {"note_detail", "note_subtotal"} for item in component_facts):
            continue
        calculated = sum((item.value for item in component_facts), Decimal(0))
        difference = calculated - total.value
        confidence = min([total.confidence, *(item.confidence for item in component_facts)])
        conclusion = "待人工复核" if confidence < 0.75 else (
            "一致" if abs(difference) <= tolerance else "不一致")
        note_reference = str(total.evidence.get("note_reference") or "")
        period = period_label(total.period)
        display_id = (f"GEN-NOTE-SUM-{note_reference}-{total.scope}-{period}-"
                     f"{total.evidence.get('table_id', '')}-{total.evidence.get('column_index', '')}")
        key = _result_key(source_id, display_id)
        evidence = [
            _fact_evidence(item, role="component", statement=NOTE_STATEMENT) for item in component_facts
        ] + [_fact_evidence(total, role="total", statement=NOTE_STATEMENT)]
        checks.append(CheckResult(
            key=key,
            kind=NOTE_RECONCILIATION,
            source_id=source_id,
            source_name=source_name,
            category="附注内部勾稽",
            scope=f"{total.scope} {period}",
            period=period,
            title=f"附注 {note_reference} 明细合计与汇总值核对",
            description=str(total.evidence.get("table_title") or "附注明细合计"),
            formula="附注分项/小计之和",
            calculated=_decimal(calculated),
            disclosed=_decimal(total.value),
            difference=_decimal(difference),
            conclusion=conclusion,
            severity="中" if conclusion == "不一致" else "—",
            confidence=confidence,
            evidence=evidence,
            section="reconciliation",
            currency=total.currency,
            unit=total.unit,
            resolution_status="CONFIRMED",
            display_id=display_id,
            metadata={
                "note_reference": note_reference,
                "table_id": total.evidence.get("table_id", ""),
                "column_index": total.evidence.get("column_index"),
                "tolerance": _decimal(tolerance),
                "evidence_fact_ids": [item.id for item in component_facts] + [total.id],
            },
        ))
    return checks, candidate_decisions

