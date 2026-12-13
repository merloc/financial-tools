"""Build typed structural facts used by L1/L2/L3 producers."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from audit_core.facts import MAIN_STATEMENTS, AmountFact

from ..fact_book import FactBook
from ..gap_taxonomy import DEFAULT_GAP_TAXONOMY_POLICY, GapTaxonomyPolicy
from ..note_pending_index import (
    build_note_heading_reference_index,
    build_note_pending_index,
)
from ..note_reference_index import build_note_reference_index, build_note_total_index
from ..note_relation_resolver import (
    compare_note_target,
    diagnose_note_gap,
    resolve_note_reference,
    select_note_target,
)
from ..note_relation_rows import build_usage_row
from ..table_family_index import build_families as _build_families
from ..table_relation_checks import component_fact_ids
from ..table_relation_common import (
    DEFAULT_TOLERANCE,
    decimal_text as _decimal_text,
    fact_column_index as _column_index,
    fact_evidence as _evidence,
    fact_row_index as _row_index,
    fact_row_role as _row_role,
    fact_statement as _statement,
    fact_table_id as _table_id,
    is_note_fact as _is_note_fact,
)
from .models import NoteResolution, StructuralEvaluation, StructuralTotalCheck
from .note_needs import iter_note_needs


def _declared_component_ids(total: AmountFact) -> list[str]:
    return [
        str(value)
        for value in _evidence(total).get("component_fact_ids") or []
        if str(value)
    ]


def build_structural_total_checks(
    facts_by_family: dict[str, list[AmountFact]],
    fact_by_id: dict[str, AmountFact],
    *,
    main_only: bool = False,
    note_only: bool = False,
    allow_inference: bool = True,
) -> tuple[list[StructuralTotalCheck], int]:
    rows: list[StructuralTotalCheck] = []
    single_component = 0
    for family_id, family_facts in facts_by_family.items():
        for total in family_facts:
            if _row_role(total) not in {"total", "subtotal"}:
                continue
            note_fact = _is_note_fact(total)
            if note_only and not note_fact:
                continue
            if main_only and (note_fact or _statement(total) not in MAIN_STATEMENTS):
                continue
            declared = _declared_component_ids(total)
            if declared:
                component_ids, reason = declared, ""
                component_source = "declared"
            elif allow_inference:
                component_ids, reason = component_fact_ids(total, family_facts)
                component_source = "inferred"
            else:
                component_ids, reason = [], (
                    "formula_not_declared" if main_only else "component_mapping_missing"
                )
                component_source = "none"
            if note_only and len(component_ids) == 1:
                single_component += 1
                continue
            if not declared and allow_inference and len(component_ids) < 2:
                component_ids = []
                reason = "component_missing"
            if not component_ids:
                component_source = "none"
            components = tuple(
                fact_by_id[fact_id]
                for fact_id in component_ids
                if fact_id in fact_by_id
            )
            calculated = None
            difference = None
            status = "not_verifiable"
            if not component_ids:
                missing_reasons = (reason or "component_missing",)
            elif len(components) != len(component_ids):
                missing_reasons = ("component_fact_missing",)
            else:
                calculated = sum(
                    (fact.value for fact in components), Decimal(0)
                )
                difference = calculated - total.value
                status = (
                    "passed"
                    if abs(difference) <= DEFAULT_TOLERANCE
                    else "failed"
                )
                missing_reasons = ()
            evidence = _evidence(total)
            rows.append(StructuralTotalCheck(
                family_id=family_id,
                table_id=_table_id(total),
                total=total,
                components=components,
                component_source=component_source,
                inference_reason=reason,
                calculated=calculated,
                difference=difference,
                status=status,
                missing_reasons=missing_reasons,
                evidence_pages=tuple(sorted({
                    int(fact.page)
                    for fact in (total, *components)
                    if fact.page is not None
                })),
                total_label=str(
                    evidence.get("raw_label") or total.concept_id or ""
                ),
                note_reference=str(evidence.get("note_reference") or ""),
                column_index=_column_index(total),
            ))
    return rows, single_component


def _build_note_resolutions(
    book: FactBook,
    *,
    families: dict[str, Any],
    facts_by_family: dict[str, list[AmountFact]],
    family_by_fact_id: dict[str, str],
    catalog: list[dict[str, Any]],
    note_facts: list[AmountFact],
    gap_taxonomy_policy: GapTaxonomyPolicy,
) -> tuple[list[NoteResolution], list[dict[str, Any]]]:
    references, family_titles = build_note_reference_index(
        families, catalog, note_facts,
    )
    heading_references = build_note_heading_reference_index(book)
    pending_by_reference = build_note_pending_index(book)
    exact, loose, parent_loose, linked = build_note_total_index(note_facts)
    resolutions: list[NoteResolution] = []
    usage_rows: list[dict[str, Any]] = []
    for need in iter_note_needs(book):
        main = need.main
        reference = resolve_note_reference(main, references, family_titles)
        selection = select_note_target(
            main, reference, exact, loose, parent_loose, linked,
            family_by_fact_id,
        )
        comparison = compare_note_target(main, selection)
        gap = diagnose_note_gap(
            main, reference, selection, comparison, facts_by_family,
            heading_references, pending_by_reference,
            gap_taxonomy_policy=gap_taxonomy_policy,
        )
        main_family = family_by_fact_id.get(main.id, "")
        note_family = reference.note_family or (
            family_by_fact_id.get(selection.note_fact.id, "")
            if selection.note_fact is not None else ""
        )
        match_basis = str(
            getattr(selection, "basis", "") or reference.basis or ""
        )
        resolutions.append(NoteResolution(
            main=main,
            note_reference=need.note_reference or str(
                _evidence(main).get("note_reference") or ""
            ).strip(),
            reference=reference,
            selection=selection,
            comparison=comparison,
            gap=gap,
            main_family_id=main_family,
            note_family_id=note_family,
            match_basis=match_basis,
        ))
        usage_rows.append(build_usage_row(
            main, need.note_reference, reference, selection, comparison, gap,
            main_family, note_family, families, family_titles,
        ))
    return resolutions, usage_rows


class StructuralEvaluationBuilder:
    def __init__(self, *, gap_taxonomy_policy: GapTaxonomyPolicy | None = None):
        self.gap_taxonomy_policy = (
            gap_taxonomy_policy or DEFAULT_GAP_TAXONOMY_POLICY
        )

    def build(self, book: FactBook, *,
              table_catalog: Iterable[dict[str, Any]] | None = None,
              source_id: str = "",
              source_name: str = "",
              ) -> StructuralEvaluation:
        facts = list(book.facts)
        catalog = list(
            table_catalog
            if table_catalog is not None
            else book.collection.diagnostics.get("table_catalog") or []
        )
        families, facts_by_family, family_by_fact_id = _build_families(
            facts, catalog,
        )
        fact_by_id = {fact.id: fact for fact in facts}
        main_facts = [
            fact for fact in facts
            if _statement(fact) in MAIN_STATEMENTS and not _is_note_fact(fact)
        ]
        note_facts = [fact for fact in facts if _is_note_fact(fact)]
        main_total_checks, _ = build_structural_total_checks(
            facts_by_family, fact_by_id, main_only=True, allow_inference=True,
        )
        note_total_checks, single_component = build_structural_total_checks(
            facts_by_family, fact_by_id, note_only=True, allow_inference=True,
        )
        note_resolutions, usage_rows = _build_note_resolutions(
            book,
            families=families,
            facts_by_family=facts_by_family,
            family_by_fact_id=family_by_fact_id,
            catalog=catalog,
            note_facts=note_facts,
            gap_taxonomy_policy=self.gap_taxonomy_policy,
        )
        diagnostics = {
            "family_count": len(families),
            "main_fact_count": len(main_facts),
            "note_fact_count": len(note_facts),
            "main_total_candidates": len(main_total_checks),
            "note_total_candidates": len(note_total_checks),
            "note_single_component_not_applicable": single_component,
            "note_reference_needs": len(note_resolutions),
        }
        return StructuralEvaluation(
            book=book,
            families=families,
            facts_by_family=facts_by_family,
            fact_by_id=fact_by_id,
            main_facts=main_facts,
            note_facts=note_facts,
            main_total_checks=main_total_checks,
            note_total_checks=note_total_checks,
            note_resolutions=note_resolutions,
            usage_rows=usage_rows,
            table_catalog=catalog,
            diagnostics=diagnostics,
            note_single_component_count=single_component,
            source_id=source_id,
            source_name=source_name,
        )


def build_structural_evaluation(
    book: FactBook,
    *,
    table_catalog: Iterable[dict[str, Any]] | None = None,
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
    source_id: str = "",
    source_name: str = "",
) -> StructuralEvaluation:
    return StructuralEvaluationBuilder(
        gap_taxonomy_policy=gap_taxonomy_policy,
    ).build(
        book, table_catalog=table_catalog,
        source_id=source_id, source_name=source_name,
    )


def structural_total_to_row(row: StructuralTotalCheck) -> dict[str, Any]:
    evidence = _evidence(row.total)
    is_note = _is_note_fact(row.total)
    return {
        "table_family_id": row.family_id,
        "table_id": row.table_id,
        "statement_type": _statement(row.total),
        "table_role": "note" if is_note else "main_statement",
        "note_family_id": row.family_id if is_note else "",
        "note_reference": evidence.get("note_reference", ""),
        "note_child_reference": evidence.get("note_child_reference", ""),
        "page": row.total.page,
        "column_index": row.column_index,
        "total_fact_id": row.total.id,
        "total_label": row.total_label,
        "total_role": "note_total" if row.total.measure_role == "note_total" else (
            "note_subtotal" if row.total.measure_role == "note_subtotal" else _row_role(row.total)
        ),
        "component_fact_ids": [fact.id for fact in row.components],
        "component_source": row.component_source,
        "component_inference_reason": row.inference_reason,
        "formula": "sum(components)",
        "calculated": _decimal_text(row.calculated),
        "disclosed": _decimal_text(row.total.value),
        "difference": _decimal_text(row.difference),
        "tolerance": _decimal_text(DEFAULT_TOLERANCE),
        "status": row.status,
        "missing_reasons": list(row.missing_reasons),
        "evidence_pages": list(row.evidence_pages),
    }


__all__ = [
    "StructuralEvaluationBuilder",
    "build_structural_evaluation",
    "build_structural_total_checks",
    "structural_total_to_row",
]
