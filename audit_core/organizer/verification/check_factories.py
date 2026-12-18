"""Project structural facts into canonical CheckResult rows."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any, Iterable

from audit_core.contracts.results import (
    NOTE_RECONCILIATION,
    NUMERIC_RECONCILIATION,
    CheckResult,
)
from audit_core.facts import AmountFact

from ..fact_book import period_label
from ..gap_taxonomy import (
    NOTE_PERIOD_NOT_PROVIDED,
    SOURCE_NOT_DISCLOSED,
)
from ..table_relation_common import decimal_text as _decimal_text, stable_id
from .models import (
    CHECK_DOMAIN_DATA_VERIFICATION,
    NoteResolution,
    StructuralTotalCheck,
    VerificationGap,
    VerificationLevel,
)

CONCLUSION_BY_STATUS = {
    "passed": "一致",
    "failed": "不一致",
    "not_verifiable": "无法核对",
    "candidate_ambiguous": "无法核对",
    "not_applicable": "不适用",
    "source_not_disclosed": "源文未披露",
}


def _fact_evidence(fact: AmountFact, role: str) -> dict[str, Any]:
    evidence = dict(fact.evidence or {})
    return {
        "fact_id": fact.id,
        "role": role,
        "page": fact.page,
        "text": str(
            evidence.get("source_text")
            or f"{evidence.get('raw_label', '')} {fact.raw_amount}"
        ).strip(),
        "value": fact.raw_amount,
        "normalized_value": _decimal_text(fact.value),
        "method": fact.method,
        "confidence": fact.confidence,
        "table": str(evidence.get("table_title") or evidence.get("table_id") or ""),
        "table_id": str(evidence.get("table_id") or ""),
        "label": str(evidence.get("raw_label") or fact.concept_id or ""),
        "period": period_label(fact.period),
        "row_index": evidence.get("row_index"),
        "source_row": evidence.get("source_row"),
        "source_column": evidence.get("source_column"),
        "source_span": evidence.get("source_span"),
        "note_reference": str(evidence.get("note_reference") or ""),
    }


def _check_key(source_id: str, level: str, fact_id: str) -> str:
    return stable_id("CHK", [source_id, level, fact_id])


def structural_total_to_check(
    row: StructuralTotalCheck,
    *,
    level: VerificationLevel,
    category: str,
    source_id: str,
    source_name: str,
) -> CheckResult:
    total = row.total
    conclusion = CONCLUSION_BY_STATUS.get(row.status, "无法核对")
    is_note = level == "L3"
    title = (
        f"附注 {row.note_reference} 明细合计与汇总值核对"
        if is_note and row.note_reference
        else f"主表「{row.total_label}」内部合计核对"
    )
    resolution_status = (
        "CONFIRMED"
        if row.status in {"passed", "failed"}
        else (row.missing_reasons[0] if row.missing_reasons else "not_verifiable")
    )
    scope = str(total.scope or "unknown")
    period = period_label(total.period)
    column_totals = row.column_totals or (total,)
    if len(column_totals) > 1:
        evidence = [
            _fact_evidence(
                fact,
                f"total:column{row.column_indices[index]}"
                if index < len(row.column_indices) else "total",
            )
            for index, fact in enumerate(column_totals)
        ]
    else:
        evidence = [_fact_evidence(total, "total")]
    evidence.extend(_fact_evidence(fact, "component") for fact in row.components)
    confidence = min(
        (fact.confidence for fact in (*column_totals, *row.components)),
        default=0.0,
    )
    metadata = {
        "table_family_id": row.family_id,
        "table_id": row.table_id,
        "total_fact_id": total.id,
        "component_fact_ids": [fact.id for fact in row.components],
        "component_coefficients": [
            _decimal_text(value) for value in row.component_coefficients
        ],
        "component_source": row.component_source,
        "formula_basis": row.inference_reason,
        "missing_reasons": list(row.missing_reasons),
        "tolerance": _decimal_text(row.tolerance),
        "check_domain": CHECK_DOMAIN_DATA_VERIFICATION,
        "column_index": row.column_index,
        "note_reference": row.note_reference,
        "role_basis": row.role_basis,
        "candidate_confidence": row.candidate_confidence,
        "block_start_row": row.block_start_row,
        "block_end_row": row.block_end_row,
        "total_row": row.total_row,
        "dimension_status": row.dimension_status,
        "dimension_unknown": list(row.dimension_unknown),
        "column_indexes": list(row.column_indices),
        "column_count": len(row.column_indices) or 1,
        "column_details": [dict(item) for item in row.column_details],
        "review_required": bool(
            row.dimension_unknown
            or row.status == "candidate_ambiguous"
        ),
    }
    display_id = f"{level}-{total.id}"
    if row.role_basis != "explicit_role":
        display_id += f"-{row.role_basis}-c{row.column_index}"
    formula = (
        row.inference_reason
        if row.component_source == "formula" and row.inference_reason
        else "sum(components)"
    )
    return CheckResult(
        key=_check_key(
            source_id,
            level,
            f"{total.id}:{row.role_basis}:{row.component_source}:{row.column_index}",
        ),
        kind=NOTE_RECONCILIATION if is_note else NUMERIC_RECONCILIATION,
        source_id=source_id,
        source_name=source_name,
        category=category,
        scope=f"{scope} {period}",
        period=period,
        title=title,
        description=(
            f"核对「{row.total_label}」是否等于本段明细项目之和"
        ),
        formula=formula,
        calculated=_decimal_text(row.calculated) if row.calculated is not None else None,
        disclosed=_decimal_text(total.value),
        difference=(
            _decimal_text(row.difference) if row.difference is not None else None
        ),
        conclusion=conclusion,
        severity="中" if conclusion == "不一致" else "—",
        confidence=confidence,
        evidence=evidence,
        section="reconciliation",
        currency=str(total.currency or ""),
        unit=str(total.unit or ""),
        resolution_status=resolution_status,
        display_id=display_id,
        metadata=metadata,
        check_level=level,
        check_domain=CHECK_DOMAIN_DATA_VERIFICATION,
    )


def structural_total_to_gap(
    row: StructuralTotalCheck, *, level: VerificationLevel,
) -> VerificationGap:
    reasons = row.missing_reasons or ("not_verifiable",)
    return VerificationGap(
        level=level,
        reason_code=reasons[0],
        reason=reasons[0],
        total_fact_id=row.total.id,
        details=tuple(reasons),
        table_id=row.table_id,
        column_index=row.column_index,
    )


def _source_multiplier(resolution: NoteResolution) -> Decimal:
    comparison = getattr(resolution, "comparison", None)
    value = getattr(comparison, "source_multiplier", None)
    if value is not None:
        try:
            return Decimal(str(value))
        except Exception:
            pass
    note_fact = resolution.selection.note_fact
    if note_fact is None:
        return Decimal("1")
    for link in dict(note_fact.evidence or {}).get("note_links") or []:
        if str(link.get("main_fact_id") or "") == resolution.main.id:
            try:
                return Decimal(str(link.get("source_multiplier") or "1"))
            except Exception:
                return Decimal("1")
    return Decimal("1")


def note_resolution_to_check(
    resolution: NoteResolution,
    *,
    source_id: str,
    source_name: str,
) -> CheckResult:
    main = resolution.main
    note_fact = resolution.selection.note_fact
    status = str(resolution.comparison.status or "not_verifiable")
    gap_reason = str(getattr(resolution.gap, "reason", "") or "")
    effective_status = (
        "source_not_disclosed"
        if status == "not_verifiable"
        and gap_reason in {
            NOTE_PERIOD_NOT_PROVIDED,
            SOURCE_NOT_DISCLOSED,
        }
        else status
    )
    conclusion = CONCLUSION_BY_STATUS.get(effective_status, "无法核对")
    multiplier = _source_multiplier(resolution)
    calculated = note_fact.value * multiplier if note_fact is not None else None
    difference = resolution.comparison.difference
    reason_code = (
        "" if status in {"passed", "failed"}
        else (gap_reason or "not_verifiable")
    )
    confirmed_target = status in {"passed", "failed"} and note_fact is not None
    resolution_status = "CONFIRMED" if confirmed_target else reason_code
    evidence = [_fact_evidence(main, "main")]
    if confirmed_target and note_fact is not None:
        evidence.append(_fact_evidence(note_fact, "note"))
    label = str(
        (main.evidence or {}).get("raw_label") or main.concept_id or ""
    )
    period = period_label(main.period)
    scope = str(main.scope or "unknown")
    candidates = [
        {
            "id": fact.id,
            "page": fact.page,
            "label": fact.evidence.get("raw_label", ""),
            "table": fact.evidence.get("table_title")
            or fact.evidence.get("table_id") or "",
            "table_id": fact.evidence.get("table_id") or "",
            "scope": fact.scope,
            "period": period_label(fact.period),
            "currency": fact.currency,
            "unit": fact.unit,
            "raw_amount": fact.raw_amount,
            "column_semantics": " / ".join(
                str(value) for value in fact.evidence.get("column_headers") or []
                if str(value or "")
            ),
            "headers": list(fact.evidence.get("column_headers") or []),
            "match_basis": fact.evidence.get("note_reference_source", ""),
            "rejection": "",
            "row_index": fact.evidence.get("row_index"),
            "source_column": fact.evidence.get("source_column"),
            "source_span": fact.evidence.get("source_span"),
        }
        for fact in resolution.selection.candidate_facts
    ]
    metadata = {
        "note_reference": resolution.note_reference,
        "note_family_id": resolution.note_family_id,
        "target_fact_id": note_fact.id if confirmed_target and note_fact is not None else "",
        "match_basis": resolution.match_basis,
        "reason_code": reason_code,
        "gap_code": reason_code,
        "missing_reasons": list(getattr(resolution.gap, "missing_reasons", ()) or ()),
        "candidate_fact_ids": [
            fact.id for fact in resolution.selection.candidate_facts
        ],
        "dimension_evidence": [
            item.to_dict() for item in resolution.selection.evidence
        ],
        "reference_status": getattr(resolution.reference, "status", ""),
        "main_fact_id": main.id,
        "source_multiplier": _decimal_text(multiplier),
        "presentation_rule": str(
            getattr(resolution.comparison, "presentation_rule", "") or ""
        ),
        "resolution_status": resolution_status,
        "reconciliation_status": effective_status,
        "requested_source": "CITED_NOTE",
        "actual_source": "CITED_NOTE" if confirmed_target else "",
        "scope_basis": (
            "same_scope"
            if note_fact is not None
            and (
                note_fact.scope == main.scope
                or str(main.scope or "") in {
                    str(value)
                    for value in (note_fact.evidence or {}).get("applicable_scopes") or []
                }
            )
            else ""
        ),
        "check_domain": CHECK_DOMAIN_DATA_VERIFICATION,
    }
    return CheckResult(
        key=_check_key(
            source_id,
            "L2",
            f"{main.id}:{resolution.note_reference}",
        ),
        kind=NOTE_RECONCILIATION,
        source_id=source_id,
        source_name=source_name,
        category="附注主表核对",
        scope=f"{scope} {period}",
        period=period,
        title=f"主表「{label}」与附注 {resolution.note_reference} 核对",
        description=(
            f"主表「{label}」与附注 {resolution.note_reference} 同口径金额核对"
        ),
        formula="note_value - main_value",
        calculated=_decimal_text(calculated) if calculated is not None else None,
        disclosed=_decimal_text(main.value),
        difference=_decimal_text(difference) if difference is not None else None,
        conclusion=conclusion,
        severity="中" if conclusion == "不一致" else "—",
        confidence=min(
            (fact.confidence for fact in (main, note_fact) if fact is not None),
            default=0.0,
        ),
        evidence=evidence,
        section="reconciliation",
        currency=str(main.currency or ""),
        unit=str(main.unit or ""),
        candidates=candidates,
        resolution_status=resolution_status,
        display_id=f"L2-{main.id}",
        metadata=metadata,
        check_level="L2",
        check_domain=CHECK_DOMAIN_DATA_VERIFICATION,
    )


def note_resolution_to_gap(
    resolution: NoteResolution, *, level: str = "L2",
) -> VerificationGap | None:
    if str(resolution.comparison.status) in {"passed", "failed"}:
        return None
    reason = str(getattr(resolution.gap, "reason", "") or "not_verifiable")
    details = tuple(dict.fromkeys((
        *(getattr(resolution.gap, "detail_reasons", ()) or ()),
        *(resolution.selection.missing_reasons or ()),
    )))
    return VerificationGap(
        level=level,  # type: ignore[arg-type]
        reason_code=reason,
        reason=reason,
        main_fact_id=resolution.main.id,
        note_reference=resolution.note_reference,
        candidate_fact_ids=tuple(
            fact.id for fact in resolution.selection.candidate_facts
        ),
        details=details,
    )


def level_metrics(
    checks: Iterable[CheckResult],
    candidates: int,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    checks = list(checks)
    conclusions = Counter(check.conclusion for check in checks)
    ambiguous = sum(
        str(getattr(check, "resolution_status", "") or "") == "candidate_ambiguous"
        or str((getattr(check, "metadata", None) or {}).get("status") or "")
        == "candidate_ambiguous"
        for check in checks
    )
    not_verifiable = max(0, conclusions.get("无法核对", 0) - ambiguous)
    metrics: dict[str, Any] = {
        "candidates": candidates,
        "generated": len(checks),
        "passed": conclusions.get("一致", 0),
        "failed": conclusions.get("不一致", 0),
        "not_verifiable": not_verifiable,
        "not_applicable": 0,
        "reference_not_applicable": conclusions.get("不适用", 0),
        "source_not_disclosed": conclusions.get("源文未披露", 0),
        "candidate_ambiguous": ambiguous,
    }
    if extra:
        metrics.update(extra)
    return metrics


__all__ = [
    "CONCLUSION_BY_STATUS",
    "level_metrics",
    "note_resolution_to_check",
    "note_resolution_to_gap",
    "structural_total_to_check",
    "structural_total_to_gap",
]
