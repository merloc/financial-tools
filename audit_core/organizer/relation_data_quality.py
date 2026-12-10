"""Build file-level completeness and amount-binding gap diagnostics."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from audit_core.facts import MAIN_STATEMENTS, AmountFact
from audit_core.contracts.document import PendingAmount

from .table_relation_common import (
    NOTE_STATEMENT,
    fact_statement as _statement,
    is_note_fact as _is_note_fact,
    ratio as _ratio,
)


def _pending_domain(
    item: PendingAmount,
    role_by_table_id: dict[str, str],
) -> str:
    evidence = dict(item.evidence or {})
    statement = str(evidence.get("statement_type") or "")
    context_kind = str(evidence.get("context_kind") or "")
    if statement == NOTE_STATEMENT or context_kind in {"note", "note_continuation"}:
        return "note"
    if statement in MAIN_STATEMENTS:
        return "main"
    role = role_by_table_id.get(str(item.table_id or ""))
    if role == "note":
        return "note"
    if role == "main_statement":
        return "main"
    return "unknown"


def build_amount_binding_gap_rows(
    pending: Iterable[PendingAmount],
    families: dict[str, Any],
) -> list[dict[str, Any]]:
    role_by_table_id = {
        str(table_id): str(getattr(family, "role", "") or "")
        for family in families.values()
        for table_id in getattr(family, "table_ids", []) or []
    }
    rows = []
    for item in pending:
        evidence = dict(item.evidence or {})
        rows.append({
            "domain": _pending_domain(item, role_by_table_id),
            "table_id": str(item.table_id or ""),
            "page": item.page,
            "row": item.row,
            "column": item.column,
            "label": str(item.label or ""),
            "raw_amount": str(item.raw_amount or ""),
            "reasons": list(item.reasons or []),
            "statement_type": str(evidence.get("statement_type") or ""),
            "note_reference": str(evidence.get("note_reference") or ""),
            "method": str(item.method or ""),
            "confidence": item.confidence,
        })
    return rows


def build_amount_binding_gap_summary(
    facts: Iterable[AmountFact],
    pending: Iterable[PendingAmount],
    families: dict[str, Any],
    diagnostics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fact_list = list(facts)
    pending_list = list(pending)
    role_by_table_id = {
        str(table_id): str(getattr(family, "role", "") or "")
        for family in families.values()
        for table_id in getattr(family, "table_ids", []) or []
    }
    domain_rows: dict[str, list[PendingAmount]] = defaultdict(list)
    for item in pending_list:
        domain_rows[_pending_domain(item, role_by_table_id)].append(item)

    reason_counts: Counter[str] = Counter()
    domain_summary: dict[str, dict[str, Any]] = {}
    for domain in ("main", "note", "unknown"):
        items = domain_rows.get(domain, [])
        domain_reasons: Counter[str] = Counter()
        pages: set[int] = set()
        table_ids: set[str] = set()
        for item in items:
            reasons = [str(value) for value in item.reasons or [] if value]
            if not reasons:
                reasons = ["binding_gap_without_reason"]
            domain_reasons.update(reasons)
            reason_counts.update(reasons)
            if item.page is not None:
                pages.add(int(item.page))
            if item.table_id:
                table_ids.add(str(item.table_id))
        domain_summary[domain] = {
            "count": len(items),
            "reason_counts": dict(domain_reasons.most_common()),
            "table_ids": sorted(table_ids),
            "pages": sorted(pages),
            "status": "ok" if not items else "incomplete",
        }

    worklist_count = len(fact_list) + len(pending_list)
    binding_gap_count = len(pending_list)
    evidence_projection = dict((diagnostics or {}).get("evidence_projection") or {})
    projected_amount_cells = []
    for domain in ("generic", "note"):
        raw_count = dict(evidence_projection.get(domain) or {}).get("amount_cell_count")
        if raw_count is not None:
            projected_amount_cells.append(int(raw_count))
    unique_amount_cell_count = (
        sum(projected_amount_cells) if projected_amount_cells else None
    )
    if worklist_count == 0:
        status = "invalid"
    elif binding_gap_count:
        status = "incomplete"
    else:
        status = "ok"
    return {
        "contract_version": "R6.1.3-1",
        "binding_worklist_count": worklist_count,
        "binding_worklist_bound_count": len(fact_list),
        "binding_worklist_gap_count": binding_gap_count,
        "binding_worklist_gap_rate": _ratio(binding_gap_count, worklist_count),
        "binding_worklist_denominator": "facts_plus_pending",
        "amount_cell_count": worklist_count,
        "amount_cell_count_scope": "binding_worklist_legacy_alias",
        "bound_amount_cell_count": len(fact_list),
        "binding_gap_count": binding_gap_count,
        "binding_gap_rate": _ratio(binding_gap_count, worklist_count),
        "unique_amount_cell_count": unique_amount_cell_count,
        "unique_amount_cell_count_source": "diagnostics.evidence_projection",
        "unique_amount_cell_count_status": (
            "ok" if unique_amount_cell_count is not None else "not_recorded"
        ),
        "main_binding_gap_count": domain_summary["main"]["count"],
        "note_binding_gap_count": domain_summary["note"]["count"],
        "unknown_binding_gap_count": domain_summary["unknown"]["count"],
        "reason_counts": dict(reason_counts.most_common()),
        "domain_summary": domain_summary,
        "evidence_source": [
            "FactCollection.pending",
            "diagnostics.evidence_projection.pending_reason_counts",
        ],
        "status": status,
    }


def _domain_status(
    *,
    present: bool,
    fact_count: int,
    candidate_count: int,
    executed_count: int,
    pending_count: int,
) -> str:
    if not present:
        return "not_applicable"
    if fact_count == 0 or candidate_count == 0 or executed_count == 0 or pending_count:
        return "incomplete"
    return "ok"


def build_data_completeness(
    *,
    facts: Iterable[AmountFact],
    families: dict[str, Any],
    usage: list[dict[str, Any]],
    table_total_checks: list[dict[str, Any]],
    note_internal: list[dict[str, Any]],
    amount_binding_gap_summary: dict[str, Any],
) -> dict[str, Any]:
    fact_list = list(facts)
    main_fact_count = sum(
        _statement(fact) in MAIN_STATEMENTS and not _is_note_fact(fact)
        for fact in fact_list
    )
    note_fact_count = sum(_is_note_fact(fact) for fact in fact_list)
    other_fact_count = len(fact_list) - main_fact_count - note_fact_count
    main_families = [
        family for family in families.values()
        if str(getattr(family, "role", "")) == "main_statement"
    ]
    note_families = [
        family for family in families.values()
        if str(getattr(family, "role", "")) == "note"
    ]
    main_total_candidates = sum(
        str(row.get("table_role") or "") == "main_statement"
        for row in table_total_checks
    )
    main_total_executed = sum(
        str(row.get("table_role") or "") == "main_statement"
        and str(row.get("status") or "") in {"passed", "failed"}
        for row in table_total_checks
    )
    note_total_candidates = len(note_internal)
    note_total_executed = sum(
        str(row.get("status") or "") in {"passed", "failed"}
        for row in note_internal
    )
    main_note_resolved = sum(
        str(row.get("resolution_status") or "") == "resolved" for row in usage
    )
    main_note_executed = sum(
        str(row.get("comparison_status") or "") in {"passed", "failed"}
        for row in usage
    )
    main_pending = int(amount_binding_gap_summary.get("main_binding_gap_count") or 0)
    note_pending = int(amount_binding_gap_summary.get("note_binding_gap_count") or 0)
    unknown_pending = int(amount_binding_gap_summary.get("unknown_binding_gap_count") or 0)
    total_pending = main_pending + note_pending + unknown_pending

    if not fact_list:
        fact_status = "invalid"
    elif (main_families and main_fact_count == 0) or (
        note_families and note_fact_count == 0
    ) or total_pending:
        fact_status = "incomplete"
    else:
        fact_status = "ok"
    main_hierarchy_status = _domain_status(
        present=bool(main_families),
        fact_count=main_fact_count,
        candidate_count=main_total_candidates,
        executed_count=main_total_executed,
        pending_count=main_pending,
    )
    main_note_status = _domain_status(
        present=bool(main_fact_count and usage),
        fact_count=main_fact_count,
        candidate_count=len(usage),
        executed_count=main_note_executed,
        pending_count=main_pending,
    )
    note_hierarchy_status = _domain_status(
        present=bool(note_families),
        fact_count=note_fact_count,
        candidate_count=note_total_candidates,
        executed_count=note_total_executed,
        pending_count=note_pending,
    )
    statuses = {
        fact_status, main_hierarchy_status, main_note_status, note_hierarchy_status,
    }
    if "invalid" in statuses:
        overall_status = "invalid"
    elif "incomplete" in statuses:
        overall_status = "incomplete"
    else:
        overall_status = "ok"
    return {
        "contract_version": "R6.1.3-1",
        "total_fact_count": len(fact_list),
        "main_fact_count": main_fact_count,
        "note_fact_count": note_fact_count,
        "other_fact_count": other_fact_count,
        "total_pending_count": total_pending,
        "main_pending_count": main_pending,
        "note_pending_count": note_pending,
        "unknown_pending_count": unknown_pending,
        "main_table_count": len(main_families),
        "main_table_with_facts_count": sum(
            int(getattr(family, "fact_count", 0) or 0) > 0 for family in main_families
        ),
        "note_table_count": len(note_families),
        "note_table_with_facts_count": sum(
            int(getattr(family, "fact_count", 0) or 0) > 0 for family in note_families
        ),
        "main_total_candidate_count": main_total_candidates,
        "main_total_executed_count": main_total_executed,
        "note_total_candidate_count": note_total_candidates,
        "note_total_executed_count": note_total_executed,
        "main_note_reference_count": len(usage),
        "main_note_resolved_count": main_note_resolved,
        "main_note_executed_count": main_note_executed,
        "fact_status": fact_status,
        "main_hierarchy_status": main_hierarchy_status,
        "main_note_status": main_note_status,
        "note_hierarchy_status": note_hierarchy_status,
        "overall_status": overall_status,
    }


__all__ = [
    "build_amount_binding_gap_rows",
    "build_amount_binding_gap_summary",
    "build_data_completeness",
]
