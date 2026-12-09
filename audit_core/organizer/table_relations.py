"""Stable facade for R2 table-family and note relationship evaluation."""
from __future__ import annotations

from typing import Any, Iterable

from audit_core.contracts.table_relations import TableRelationReport
from audit_core.facts import MAIN_STATEMENTS

from .fact_book import FactBook
from .gap_taxonomy import DEFAULT_GAP_TAXONOMY_POLICY, GapTaxonomyPolicy
from .note_pending_index import (
    build_note_heading_reference_index,
    build_note_pending_index,
)
from .note_reference_index import build_note_reference_index as _note_reference_index
from .note_relation_resolver import build_main_note_rows as _main_note_rows
from .relation_data_quality import (
    build_amount_binding_gap_rows,
    build_amount_binding_gap_summary,
    build_data_completeness,
)
from .relation_ledger_builder import (
    build_relation_gap_ledger,
    build_table_relation_summary,
)
from .table_family_index import (
    build_families as _build_families,
    table_row as _table_row,
)
from .table_relation_checks import (
    merge_table_total_checks as _merge_table_total_checks,
    build_relation_total_rows as _relation_total_rows,
    build_sum_check_rows as _sum_check_rows,
    build_table_summary as _table_summary,
)
from .table_relation_common import (
    DEFAULT_TOLERANCE,
    NOTE_STATEMENT,
    SUBTOTAL_LABELS,
    TOTAL_LABELS,
    is_note_fact as _is_note_fact,
    fact_statement as _statement,
)


def evaluate_table_relations(
    book: FactBook,
    *,
    source_id: str,
    source_name: str,
    table_catalog: Iterable[dict[str, Any]] | None = None,
    relation_checks: Iterable[Any] = (),
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
) -> TableRelationReport:
    """Build additive R2 ledgers without changing fact values or selection."""
    gap_taxonomy_policy = gap_taxonomy_policy or DEFAULT_GAP_TAXONOMY_POLICY
    facts = list(book.facts)
    pending = list(book.collection.pending)
    collection_diagnostics = dict(book.collection.diagnostics)
    fact_by_id = {fact.id: fact for fact in facts}
    catalog = list(
        table_catalog
        if table_catalog is not None
        else book.collection.diagnostics.get("table_catalog") or []
    )
    families, facts_by_family, family_by_fact_id = _build_families(facts, catalog)
    main_facts = [
        fact for fact in facts
        if _statement(fact) in MAIN_STATEMENTS and not _is_note_fact(fact)
    ]
    note_facts = [fact for fact in facts if _is_note_fact(fact)]
    explicit_table_total_checks = _sum_check_rows(
        facts_by_family, fact_by_id, main_only=True, allow_inference=True,
    )
    relation_total_checks = _relation_total_rows(
        relation_checks, fact_by_id, family_by_fact_id,
    )
    table_total_checks = _merge_table_total_checks(
        explicit_table_total_checks, relation_total_checks,
    )
    note_internal = _sum_check_rows(
        facts_by_family, fact_by_id, note_only=True, allow_inference=True,
    )
    note_references, family_titles = _note_reference_index(families, catalog, note_facts)
    heading_references = build_note_heading_reference_index(book)
    pending_by_reference = build_note_pending_index(book)
    usage, main_note_checks = _main_note_rows(
        main_facts, note_facts, family_by_fact_id,
        families, facts_by_family, note_references, family_titles,
        heading_references, pending_by_reference,
        gap_taxonomy_policy=gap_taxonomy_policy,
    )

    gap_rows = build_relation_gap_ledger(
        table_total_checks, usage, note_internal,
        gap_taxonomy_policy=gap_taxonomy_policy,
    )
    amount_binding_gap_rows = build_amount_binding_gap_rows(pending, families)
    amount_binding_gap_summary = build_amount_binding_gap_summary(
        facts, pending, families, collection_diagnostics,
    )
    data_completeness = build_data_completeness(
        facts=facts,
        families=families,
        usage=usage,
        table_total_checks=table_total_checks,
        note_internal=note_internal,
        amount_binding_gap_summary=amount_binding_gap_summary,
    )
    main_tables = [
        _table_row(family) for family in families.values()
        if family.role == "main_statement"
    ]
    table_summary = _table_summary(
        families, table_total_checks, usage, main_note_checks, note_internal,
    )
    summary = build_table_relation_summary(
        source_id=source_id,
        source_name=source_name,
        family_count=len(families),
        main_tables=main_tables,
        table_total_checks=table_total_checks,
        usage=usage,
        main_note_checks=main_note_checks,
        note_internal=note_internal,
        gap_rows=gap_rows,
        gap_taxonomy_policy=gap_taxonomy_policy,
        data_completeness=data_completeness,
        amount_binding_gap_summary=amount_binding_gap_summary,
    )
    return TableRelationReport(
        main_statement_tables=main_tables,
        main_note_usage_ledger=usage,
        table_total_checks=table_total_checks,
        main_note_checks=main_note_checks,
        note_internal_sum_checks=note_internal,
        table_verification_summary=table_summary,
        relation_gap_ledger=gap_rows,
        data_completeness=data_completeness,
        amount_binding_gaps=amount_binding_gap_rows,
        amount_binding_gap_summary=amount_binding_gap_summary,
        summary=summary,
    )


__all__ = [
    "DEFAULT_TOLERANCE",
    "NOTE_STATEMENT",
    "SUBTOTAL_LABELS",
    "TOTAL_LABELS",
    "evaluate_table_relations",
]
