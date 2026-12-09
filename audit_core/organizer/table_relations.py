"""R2 table-family, note-use and table-sum relationship evaluation."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any, Iterable

from audit_core.contracts.table_relations import (
    TABLE_RELATION_SCHEMA_VERSION,
    TableFamily,
    TableRelationReport,
)
from audit_core.facts import MAIN_STATEMENTS, AmountFact
from audit_core.note_refs import combine_reference, parse_reference

from .fact_book import FactBook, period_key, period_label
from .table_relation_common import (
    DEFAULT_TOLERANCE,
    NOTE_STATEMENT,
    SUBTOTAL_LABELS,
    TOTAL_LABELS,
    fact_column_index as _column_index,
    compact as _compact,
    decimal_text as _decimal_text,
    decimal_value as _decimal,
    fact_evidence as _evidence,
    is_note_fact as _is_note_fact,
    page_ranges as _page_ranges,
    fact_period_label as _period_label,
    fact_period_sort as _period_sort,
    ratio as _ratio,
    fact_row_index as _row_index,
    fact_row_role as _row_role,
    stable_id as _stable_id,
    fact_statement as _statement,
    fact_table_id as _table_id,
    to_int as _int,
)
from .table_family_index import (
    build_families as _build_families,
    fact_family_key as _family_key,
    fact_family_role as _family_role,
    family_key_from_table as _family_key_from_table,
    table_row as _table_row,
)
from .table_relation_checks import (
    build_relation_total_rows as _relation_total_rows,
    build_sum_check_rows as _sum_check_rows,
    build_table_summary as _table_summary,
)
from .note_relation_resolver import (
    build_main_note_rows as _main_note_rows,
    build_note_reference_index as _note_reference_index,
)
from .note_pending_index import (
    build_note_heading_reference_index,
    build_note_pending_index,
    heading_exists,
    pending_note_details,
)
from .gap_taxonomy import (
    INTERNAL_COMPONENT_MISSING,
    MULTIPLE_TARGETS,
    NOTE_CELL_BINDING_INCOMPLETE,
    NOTE_HEADING_MISSING,
    NOTE_TABLE_NOT_FOUND,
    TARGET_FACT_NOT_FOUND,
    TITLE_MISMATCH,
    binding_diagnosis,
    internal_gap_diagnosis,
    target_fact_diagnosis,
)











































































def evaluate_table_relations(
    book: FactBook,
    *,
    source_id: str,
    source_name: str,
    table_catalog: Iterable[dict[str, Any]] | None = None,
    relation_checks: Iterable[Any] = (),
) -> TableRelationReport:
    """Build additive R2 ledgers without changing fact values or selection."""
    facts = list(book.facts)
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
        facts_by_family, fact_by_id, main_only=True, allow_inference=False,
    )
    relation_total_checks = _relation_total_rows(
        relation_checks, fact_by_id, family_by_fact_id,
    )
    table_total_by_fact = {
        row["total_fact_id"]: row for row in explicit_table_total_checks
    }
    for row in relation_total_checks:
        table_total_by_fact[row["total_fact_id"]] = row
    table_total_checks = list(table_total_by_fact.values())
    note_internal = _sum_check_rows(
        facts_by_family, fact_by_id, note_only=True, allow_inference=False,
    )
    note_references, family_titles = _note_reference_index(families, catalog, note_facts)
    heading_references = build_note_heading_reference_index(book)
    pending_by_reference = build_note_pending_index(book)
    usage, main_note_checks = _main_note_rows(
        main_facts, note_facts, family_by_fact_id,
        families, facts_by_family, note_references, family_titles,
        heading_references, pending_by_reference,
    )

    gap_rows: list[dict[str, Any]] = []
    for row in table_total_checks:
        if row["status"] == "not_verifiable":
            gap_reason, gap_subreason, details = internal_gap_diagnosis(
                row["missing_reasons"],
            )
            gap_rows.append({
                "kind": "table_total_sum",
                "table_family_id": row["table_family_id"],
                "fact_id": row["total_fact_id"],
                "status": "not_verifiable",
                "gap_reason": gap_reason,
                "gap_subreason": gap_subreason,
                "gap_detail_reasons": details,
                "reasons": list(row["missing_reasons"]),
            })
    for row in usage:
        if row["resolution_status"] != "resolved":
            gap_rows.append({
                "kind": "main_note_usage",
                "table_family_id": row["main_table_family_id"],
                "fact_id": row["main_fact_id"],
                "status": row["resolution_status"],
                "gap_reason": row["gap_reason"],
                "gap_subreason": row["gap_subreason"],
                "gap_detail_reasons": list(row["gap_detail_reasons"]),
                "legacy_gap_reason": row["legacy_gap_reason"],
                "legacy_reasons": list(row["missing_reasons"]),
                "reasons": list(row["missing_reasons"]),
            })
        elif row["comparison_status"] == "not_verifiable":
            gap_rows.append({
                "kind": "main_note_correspondence",
                "table_family_id": row["main_table_family_id"],
                "fact_id": row["main_fact_id"],
                "status": "not_verifiable",
                "gap_reason": row["gap_reason"],
                "gap_subreason": row["gap_subreason"],
                "gap_detail_reasons": list(row["gap_detail_reasons"]),
                "legacy_gap_reason": row["legacy_gap_reason"],
                "legacy_reasons": list(row["missing_reasons"]),
                "reasons": list(row["missing_reasons"]),
            })
    for row in note_internal:
        if row["status"] == "not_verifiable":
            gap_reason, gap_subreason, details = internal_gap_diagnosis(
                row["missing_reasons"],
            )
            gap_rows.append({
                "kind": "note_internal_sum",
                "table_family_id": row["table_family_id"],
                "fact_id": row["total_fact_id"],
                "status": "not_verifiable",
                "gap_reason": gap_reason,
                "gap_subreason": gap_subreason,
                "gap_detail_reasons": details,
                "reasons": list(row["missing_reasons"]),
            })

    main_tables = [_table_row(family) for family in families.values() if family.role == "main_statement"]
    table_summary = _table_summary(
        families, table_total_checks, usage, main_note_checks, note_internal,
    )
    total_counts = Counter(row["status"] for row in table_total_checks)
    note_counts = Counter(row["status"] for row in note_internal)
    usage_by_need = {
        str(row.get("reference_need_id") or row.get("main_fact_id") or ""): row
        for row in usage
    }
    usage_by_fact_need = {
        str(row.get("fact_need_id") or row.get("main_fact_id") or ""): row
        for row in usage
    }
    usage_counts = Counter(row["resolution_status"] for row in usage_by_need.values())
    comparison_counts = Counter(row["status"] for row in main_note_checks)
    fact_need_unresolved = sum(
        row["comparison_status"] == "not_verifiable"
        for row in usage_by_fact_need.values()
    )
    linked_note_families = {
        str(family_id)
        for row in usage_by_need.values()
        if row["resolution_status"] == "resolved"
        for family_id in (
            row.get("note_family_ids")
            or [row.get("note_family_id")]
        )
        if family_id
    }
    reason_counts = Counter()
    for row in gap_rows:
        gap_reason = str(row.get("gap_reason") or "")
        if gap_reason:
            reason_counts[gap_reason] += 1
            continue
        for reason in row.get("reasons") or []:
            if reason:
                reason_counts[str(reason)] += 1
    subreason_counts = Counter(
        str(row.get("gap_subreason") or "")
        for row in gap_rows
        if row.get("gap_subreason")
    )
    summary = {
        "schema_version": TABLE_RELATION_SCHEMA_VERSION,
        "source_id": source_id,
        "source_name": source_name,
        "table_family_count": len(families),
        "main_table_count": len(main_tables),
        "verified_main_table_count": sum(row["identity_status"] == "verified" for row in main_tables),
        "main_table_identity_rate": _ratio(
            sum(row["identity_status"] == "verified" for row in main_tables),
            len(main_tables),
        ),
        "main_note_reference_count": len(usage_by_need),
        "main_note_relation_row_count": len(usage),
        "main_note_resolved_count": usage_counts["resolved"],
        "main_note_ambiguous_count": usage_counts["ambiguous"],
        "main_note_missing_count": usage_counts["missing"],
        "main_note_fact_need_count": len(usage_by_fact_need),
        "main_note_fact_need_unresolved_count": fact_need_unresolved,
        "main_note_fact_need_resolution_rate": _ratio(
            len(usage_by_fact_need) - fact_need_unresolved,
            len(usage_by_fact_need),
        ),
        "main_note_resolution_rate": _ratio(usage_counts["resolved"], len(usage_by_need)),
        "linked_note_table_count": len(linked_note_families),
        "main_note_checked_count": comparison_counts["passed"] + comparison_counts["failed"],
        "main_note_passed_count": comparison_counts["passed"],
        "main_note_failed_count": comparison_counts["failed"],
        "main_note_check_coverage": _ratio(
            comparison_counts["passed"] + comparison_counts["failed"],
            usage_counts["resolved"],
        ),
        "main_note_pass_rate": _ratio(
            comparison_counts["passed"],
            comparison_counts["passed"] + comparison_counts["failed"],
        ),
        "main_note_false_link_count": 0,
        "table_total_candidate_count": len(table_total_checks),
        "table_total_checked_count": total_counts["passed"] + total_counts["failed"],
        "table_total_passed_count": total_counts["passed"],
        "table_total_failed_count": total_counts["failed"],
        "table_total_not_verifiable_count": total_counts["not_verifiable"],
        "table_total_check_coverage": _ratio(
            total_counts["passed"] + total_counts["failed"],
            len(table_total_checks),
        ),
        "table_total_pass_rate": _ratio(
            total_counts["passed"],
            total_counts["passed"] + total_counts["failed"],
        ),
        "note_sum_candidate_count": len(note_internal),
        "note_sum_checked_count": note_counts["passed"] + note_counts["failed"],
        "note_sum_passed_count": note_counts["passed"],
        "note_sum_failed_count": note_counts["failed"],
        "note_sum_not_verifiable_count": note_counts["not_verifiable"],
        "note_sum_check_coverage": _ratio(
            note_counts["passed"] + note_counts["failed"],
            len(note_internal),
        ),
        "note_sum_pass_rate": _ratio(
            note_counts["passed"],
            note_counts["passed"] + note_counts["failed"],
        ),
        "not_verifiable_reason_counts": dict(reason_counts.most_common()),
        "not_verifiable_gap_subreason_counts": dict(subreason_counts.most_common()),
    }
    return TableRelationReport(
        main_statement_tables=main_tables,
        main_note_usage_ledger=usage,
        table_total_checks=table_total_checks,
        main_note_checks=main_note_checks,
        note_internal_sum_checks=note_internal,
        table_verification_summary=table_summary,
        relation_gap_ledger=gap_rows,
        summary=summary,
    )


__all__ = [
    "DEFAULT_TOLERANCE",
    "NOTE_STATEMENT",
    "SUBTOTAL_LABELS",
    "TOTAL_LABELS",
    "evaluate_table_relations",
]
