"""Project resolved note relation decisions into ledger rows."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import AmountFact

from .note_relation_models import NoteComparisonResult, NoteGapResult, NoteReferenceResolution, NoteTargetSelection
from .table_relation_common import (
    DEFAULT_TOLERANCE,
    fact_column_index as _column_index,
    decimal_text as _decimal_text,
    fact_evidence as _evidence,
    fact_period_label as _period_label,
    fact_row_index as _row_index,
)


def build_usage_row(
    main: AmountFact,
    note_reference: str,
    reference: NoteReferenceResolution,
    selection: NoteTargetSelection,
    comparison: NoteComparisonResult,
    gap: NoteGapResult,
    main_family: str,
    note_family: str,
    families: dict[str, TableFamily],
    family_titles: dict[str, set[str]],
) -> dict[str, Any]:
    evidence = _evidence(main)
    family = families.get(note_family)
    note_page_ranges = list(family.page_ranges) if family else []
    path_need_id = (
        f"{main_family}:{main.scope or 'unknown'}:"
        f"{reference.parent_reference}:{reference.child_reference}"
    )
    fact_need_id = (
        f"{path_need_id}:{main.concept_id}:"
        f"{_row_index(main)}:{_column_index(main)}"
    )
    note_fact = selection.note_fact
    return {
        "main_table_family_id": main_family,
        "main_fact_id": main.id,
        "main_page": main.page,
        "main_row_index": _row_index(main),
        "main_row_label": evidence.get("raw_label", main.concept_id),
        "main_concept_id": main.concept_id,
        "main_column_index": _column_index(main),
        "main_column_role": evidence.get("column_role", ""),
        "main_period": _period_label(main),
        "main_value": _decimal_text(main.value),
        "reference_need_id": (
            f"{main_family}:{reference.parent_reference}:"
            f"{reference.child_reference}"
        ),
        "path_need_id": path_need_id,
        "fact_need_id": fact_need_id,
        "note_reference": note_reference,
        "note_child_reference": reference.child_reference,
        "note_family_id": note_family,
        "note_family_ids": list(reference.note_family_ids),
        "note_title": (
            _evidence(note_fact).get("table_title", "") if note_fact
            else "；".join(sorted(family_titles.get(note_family, set())))
        ),
        "note_page": note_fact.page if note_fact else None,
        "note_page_ranges": note_page_ranges,
        "note_fact_id": note_fact.id if note_fact else "",
        "note_measure_role": note_fact.measure_role if note_fact else "",
        "note_value": _decimal_text(note_fact.value) if note_fact else "",
        "scope": str(main.scope or "unknown"),
        "period": _period_label(main),
        "currency": str(main.currency or ""),
        "unit": str(main.unit or ""),
        "resolution_status": reference.status,
        "reference_match_basis": reference.basis,
        "comparison_status": comparison.status,
        "gap_reason": gap.reason,
        "gap_subreason": gap.subreason,
        "gap_detail_reasons": list(gap.detail_reasons),
        "legacy_gap_reason": gap.legacy_reason,
        "legacy_missing_reasons": (
            ["note_total_missing"] if gap.legacy_reason else []
        ),
        "difference": _decimal_text(comparison.difference),
        "missing_reasons": list(gap.missing_reasons),
        "candidate_fact_ids": [fact.id for fact in selection.candidate_facts],
        "selection_reason_code": selection.reason_code,
        "selection_missing_reasons": list(selection.missing_reasons),
        "target_evidence": [item.to_dict() for item in selection.evidence],
        "evidence_pages": sorted({
            int(fact.page) for fact in [main, *selection.candidate_facts]
            if fact.page is not None
        }),
    }

def build_check_row(
    main: AmountFact,
    note_reference: str,
    reference: NoteReferenceResolution,
    selection: NoteTargetSelection,
    comparison: NoteComparisonResult,
    gap: NoteGapResult,
    main_family: str,
    note_family: str,
) -> dict[str, Any]:
    evidence = _evidence(main)
    note_fact = selection.note_fact
    assert note_fact is not None
    return {
        "main_table_family_id": main_family,
        "main_fact_id": main.id,
        "main_page": main.page,
        "main_row_label": evidence.get("raw_label", main.concept_id),
        "main_concept_id": main.concept_id,
        "main_column_index": _column_index(main),
        "main_column_role": evidence.get("column_role", ""),
        "main_value": _decimal_text(main.value),
        "note_reference": note_reference,
        "note_family_id": note_family,
        "note_fact_id": note_fact.id,
        "note_page": note_fact.page,
        "note_row_label": _evidence(note_fact).get("raw_label", note_fact.concept_id),
        "note_concept_id": note_fact.concept_id,
        "note_measure_role": note_fact.measure_role,
        "note_column_index": _column_index(note_fact),
        "note_value": _decimal_text(note_fact.value),
        "scope": str(main.scope or "unknown"),
        "period": _period_label(main),
        "currency": str(main.currency or ""),
        "unit": str(main.unit or ""),
        "formula": "note_value - main_value",
        "source_multiplier": _decimal_text(
            getattr(comparison, "source_multiplier", Decimal("1"))
        ),
        "presentation_rule": str(
            getattr(comparison, "presentation_rule", "") or ""
        ),
        "difference": _decimal_text(comparison.difference),
        "tolerance": _decimal_text(DEFAULT_TOLERANCE),
        "status": comparison.status,
        "missing_reasons": list(gap.missing_reasons),
        "target_evidence": [item.to_dict() for item in selection.evidence],
    }

__all__ = [
    "build_usage_row",
    "build_check_row",
]
