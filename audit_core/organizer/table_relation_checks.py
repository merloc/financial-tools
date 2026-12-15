"""Build table-family sum checks and table verification summaries."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any, Iterable

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import MAIN_STATEMENTS, AmountFact

from .table_relation_common import (
    DEFAULT_TOLERANCE,
    compact as _compact,
    fact_column_index as _column_index,
    decimal_text as _decimal_text,
    fact_evidence as _evidence,
    is_note_fact as _is_note_fact,
    fact_period_label as _period_label,
    fact_row_index as _row_index,
    fact_row_role as _row_role,
    fact_statement as _statement,
    fact_table_id as _table_id,
    to_int as _int,
)


def fact_column_key(fact: AmountFact) -> tuple[Any, ...]:
    return (
        _column_index(fact),
        _period_label(fact),
        str(fact.scope or "unknown"),
        str(fact.currency or ""),
        str(fact.unit or ""),
    )

def fact_physical_column_key(fact: AmountFact) -> tuple[str, int]:
    return _table_id(fact), _column_index(fact)


def fact_dimension_state(
    facts: Iterable[AmountFact],
) -> tuple[str, tuple[str, ...]]:
    """Return matched/unknown/conflict and the dimensions that are not bound."""
    facts = list(facts)
    missing: list[str] = []
    conflict = False
    values = {
        "period": {_period_label(fact) for fact in facts if _period_label(fact) != "期间未知"},
        "scope": {
            str(fact.scope or "") for fact in facts
            if fact.scope and fact.scope != "unknown"
        },
        "currency": {
            str(fact.currency or "") for fact in facts if fact.currency
        },
        "unit": {
            str(fact.unit or "") for fact in facts if fact.unit
        },
    }
    for name, candidates in values.items():
        if len(candidates) > 1:
            conflict = True
        if any(
            (
                _period_label(fact) == "期间未知"
                if name == "period"
                else not str(getattr(fact, name) or "")
                or (name == "scope" and fact.scope == "unknown")
            )
            for fact in facts
        ):
            missing.append(name)
    if conflict:
        return "conflict", tuple(missing)
    if missing:
        return "unknown", tuple(dict.fromkeys(missing))
    return "matched", ()


def build_parent_children(facts: list[AmountFact]) -> dict[int, set[int]]:
    result: dict[int, set[int]] = defaultdict(set)
    for fact in facts:
        parent = _evidence(fact).get("parent_row")
        if parent is None:
            continue
        result[_int(parent, -1)].add(_row_index(fact))
    return result

def component_fact_ids(
    total: AmountFact,
    family_facts: list[AmountFact],
    *,
    physical_column_only: bool = False,
    stop_at_row_gaps: bool = False,
) -> tuple[list[str], str]:
    declared = [
        str(value) for value in _evidence(total).get("component_fact_ids") or []
        if str(value)
    ]
    if declared:
        return declared, ""

    parent_by_table: dict[str, str] = {}
    for fact in family_facts:
        table_id = _table_id(fact)
        parent_table = str(_evidence(fact).get("parent_table_id") or "")
        if table_id and parent_table and parent_table != table_id:
            parent_by_table.setdefault(table_id, parent_table)
    chain = [_table_id(total)]
    seen = set(chain)
    while parent_by_table.get(chain[0]) and parent_by_table[chain[0]] not in seen:
        parent_table = parent_by_table[chain[0]]
        seen.add(parent_table)
        chain.insert(0, parent_table)
    chain_position = {table_id: index for index, table_id in enumerate(chain)}
    total_table = _table_id(total)
    total_key = fact_column_key(total)
    total_position = (
        chain_position.get(total_table, 0),
        _row_index(total),
        total.id,
    )

    def same_column(fact: AmountFact) -> bool:
        return fact_column_key(fact) == total_key

    def is_subset_evidence(fact: AmountFact) -> bool:
        label = _compact(_evidence(fact).get("raw_label") or "")
        return label.casefold().startswith(("其中", "including", "ofwhich"))

    all_candidates = [
        fact for fact in family_facts
        if fact.id != total.id
        and _table_id(fact) in chain_position
        and same_column(fact)
        and not is_subset_evidence(fact)
    ]
    if not all_candidates:
        return [], "component_missing"

    def fact_order(fact: AmountFact) -> tuple[Any, ...]:
        return (
            chain_position.get(_table_id(fact), 0),
            _row_index(fact),
            fact.id,
        )

    all_candidates.sort(key=fact_order)
    sequence = sorted([*all_candidates, total], key=fact_order)
    sequence_positions = {fact.id: index for index, fact in enumerate(sequence)}
    total_position = sequence_positions[total.id]
    ordered = [
        fact for fact in all_candidates
        if sequence_positions[fact.id] < total_position
    ]
    following = [
        fact for fact in all_candidates
        if sequence_positions[fact.id] > total_position
    ]
    if not ordered:
        return [], "component_missing"

    parent_keys = set()
    for fact in all_candidates:
        parent_row = _evidence(fact).get("parent_row")
        if parent_row is not None:
            parent_keys.add((_table_id(fact), _int(parent_row, -1)))
    leaf = [
        fact for fact in all_candidates
        if (_table_id(fact), _row_index(fact)) not in parent_keys
        and _row_role(fact) not in {"total", "subtotal"}
    ]
    leaf_before = [
        fact for fact in leaf
        if sequence_positions[fact.id] < total_position
    ]
    leaf_after = [
        fact for fact in leaf
        if sequence_positions[fact.id] > total_position
    ]
    totals_before = [
        fact for fact in ordered
        if _row_role(fact) in {"total", "subtotal"}
    ]
    previous_total = totals_before[-1] if totals_before else None
    previous_index = (
        sequence_positions[previous_total.id] if previous_total is not None else -1
    )
    after_previous = [
        fact for fact in leaf_before
        if sequence_positions[fact.id] > previous_index
    ]
    all_leaves = list(leaf_before)
    recent_totals = totals_before[-2:]
    net_totals = [
        fact for fact in totals_before
        if (
            "净额" in _compact(_evidence(fact).get("raw_label") or "")
            or "netcashflows" in _compact(_evidence(fact).get("raw_label") or "").casefold()
        )
        and "小计" not in _compact(_evidence(fact).get("raw_label") or "")
    ]
    with_previous = (
        ([previous_total] if previous_total is not None else []) + after_previous
    )
    following_totals = [
        fact for fact in following
        if _row_role(fact) in {"total", "subtotal"}
    ]
    next_total_position = (
        sequence_positions[following_totals[0].id]
        if following_totals else len(sequence)
    )
    forward_leaves = [
        fact for fact in leaf_after
        if sequence_positions[fact.id] < next_total_position
    ]
    section_pattern = re.compile(
        r"^(?:[一二三四五六七八九十百]+[、.．]|[（(][一二三四五六七八九十\d]+[）)])"
    )
    section_positions = [
        sequence_positions[fact.id]
        for fact in sequence
        if section_pattern.match(
            _compact(_evidence(fact).get("raw_label") or "")
        )
    ]
    current_section_start = max(
        (position for position in section_positions if position <= total_position),
        default=-1,
    )
    prior_section_start = max(
        (
            position for position in section_positions
            if position < current_section_start
        ),
        default=-1,
    )
    totals_before_section = [
        fact for fact in totals_before
        if sequence_positions[fact.id] < current_section_start
    ]
    last_total_before_section = totals_before_section[-1] if totals_before_section else None
    leaves_in_current_section = [
        fact for fact in leaf_before
        if current_section_start <= sequence_positions[fact.id] <= total_position
    ]
    section_combined = (
        ([last_total_before_section] if last_total_before_section is not None else [])
        + leaves_in_current_section
    )
    candidates = [
        after_previous,
        forward_leaves,
        recent_totals,
        with_previous,
        section_combined,
        net_totals + after_previous,
        totals_before,
        all_leaves,
    ]
    allow_single = _row_role(total) == "subtotal"
    seen_sets = set()
    for candidate in candidates:
        if len(candidate) < 2 and not (allow_single and len(candidate) == 1):
            continue
        ids = tuple(sorted(
            {fact.id for fact in candidate},
            key=lambda fact_id: sequence_positions.get(fact_id, 10**9),
        ))
        if ids in seen_sets:
            continue
        seen_sets.add(ids)
        facts = [fact for fact in candidate if fact.id in set(ids)]
        if total.value is None or any(fact.value is None for fact in facts):
            continue
        calculated = sum((fact.value for fact in facts), Decimal(0))
        if abs(calculated - total.value) <= DEFAULT_TOLERANCE:
            return list(ids), ""
    if len(all_candidates) < 2 and not allow_single:
        return [], "component_missing"
    return [], "component_block_unconfirmed"

def build_sum_check_rows(
    facts_by_family: dict[str, list[AmountFact]],
    fact_by_id: dict[str, AmountFact],
    *,
    main_only: bool = False,
    note_only: bool = False,
    allow_inference: bool = True,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for family_id, family_facts in facts_by_family.items():
        candidates = [
            fact for fact in family_facts
            if _row_role(fact) in {"total", "subtotal"}
            and (_is_note_fact(fact) if note_only else True)
            and (
                not main_only
                or (
                    not _is_note_fact(fact)
                    and _statement(fact) in MAIN_STATEMENTS
                )
            )
        ]
        for total in candidates:
            declared = [
                str(value) for value in _evidence(total).get("component_fact_ids") or []
                if str(value)
            ]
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
            if note_only and len(component_ids) < 2:
                component_ids = []
                reason = "component_missing"
            elif not declared and allow_inference and len(component_ids) < 2:
                component_ids = []
                reason = "component_missing"
            if not component_ids:
                component_source = "none"
            component_facts = [
                fact_by_id[fact_id] for fact_id in component_ids
                if fact_id in fact_by_id
            ]
            calculated = None
            difference = None
            status = "not_verifiable"
            if not component_ids:
                missing_reasons = [reason or "component_missing"]
            elif len(component_facts) != len(component_ids):
                missing_reasons = ["component_fact_missing"]
            else:
                calculated = sum((fact.value for fact in component_facts), Decimal(0))
                difference = calculated - total.value
                if abs(difference) <= DEFAULT_TOLERANCE:
                    status = "passed"
                else:
                    status = "failed"
                missing_reasons = []
            evidence = _evidence(total)
            rows.append({
                "table_family_id": family_id,
                "table_id": evidence.get("table_id", ""),
                "statement_type": _statement(total),
                "table_role": (
                    "note" if _is_note_fact(total)
                    else "main_statement" if _statement(total) in MAIN_STATEMENTS
                    else "other"
                ),
                "note_family_id": family_id if _is_note_fact(total) else "",
                "note_reference": evidence.get("note_reference", ""),
                "note_child_reference": evidence.get("note_child_reference", ""),
                "page": total.page,
                "column_index": _column_index(total),
                "total_fact_id": total.id,
                "total_label": evidence.get("raw_label", total.concept_id),
                "total_role": "note_total" if total.measure_role == "note_total" else (
                    "note_subtotal" if total.measure_role == "note_subtotal" else _row_role(total)
                ),
                "component_fact_ids": list(component_ids),
                "component_source": component_source,
                "component_inference_reason": reason,
                "formula": "sum(components)",
                "calculated": _decimal_text(calculated),
                "disclosed": _decimal_text(total.value),
                "difference": _decimal_text(difference),
                "tolerance": _decimal_text(DEFAULT_TOLERANCE),
                "status": status,
                "missing_reasons": missing_reasons,
                "evidence_pages": sorted({
                    int(fact.page) for fact in [total, *component_facts]
                    if fact.page is not None
                }),
            })
    return rows

def merge_table_total_checks(
    explicit_checks: list[dict[str, Any]],
    relation_checks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_fact = {row["total_fact_id"]: row for row in explicit_checks}
    for row in relation_checks:
        by_fact[row["total_fact_id"]] = row
    return list(by_fact.values())


def build_relation_total_rows(
    checks: Iterable[Any],
    fact_by_id: dict[str, AmountFact],
    family_by_fact_id: dict[str, str],
) -> list[dict[str, Any]]:
    rows = []
    for check in checks:
        if str(getattr(check, "kind", "")) != "numeric_reconciliation":
            continue
        evidence = list(getattr(check, "evidence", []) or [])
        target_id = next(
            (
                str(item.get("fact_id") or "")
                for item in evidence
                if str(item.get("role") or "") == "target"
            ),
            "",
        )
        target = fact_by_id.get(target_id)
        if target is None or _is_note_fact(target) or _row_role(target) not in {"total", "subtotal"}:
            continue
        component_ids = [
            str(item.get("fact_id") or "")
            for item in evidence
            if str(item.get("role") or "").startswith(("operand:", "component"))
            and item.get("fact_id")
        ]
        conclusion = str(getattr(check, "conclusion", "") or "")
        status = "passed" if conclusion == "一致" else (
            "failed" if conclusion == "不一致" else "not_verifiable"
        )
        metadata = dict(getattr(check, "metadata", {}) or {})
        rows.append({
            "table_family_id": family_by_fact_id.get(target.id, ""),
            "table_id": _table_id(target),
            "statement_type": _statement(target),
            "table_role": "main_statement",
            "note_family_id": "",
            "note_reference": "",
            "note_child_reference": "",
            "page": target.page,
            "column_index": _column_index(target),
            "total_fact_id": target.id,
            "total_label": _evidence(target).get("raw_label", target.concept_id),
            "total_role": _row_role(target),
            "component_fact_ids": component_ids,
            "formula": str(getattr(check, "formula", "") or ""),
            "calculated": str(getattr(check, "calculated", "") or ""),
            "disclosed": str(getattr(check, "disclosed", "") or ""),
            "difference": str(getattr(check, "difference", "") or ""),
            "tolerance": str(metadata.get("tolerance") or ""),
            "status": status,
            "missing_reasons": list(metadata.get("missing_reasons") or []),
            "evidence_pages": sorted({
                int(item.get("page"))
                for item in evidence
                if item.get("page") is not None
            }),
            "formula_source": "registered_relation",
            "check_key": str(getattr(check, "key", "") or ""),
        })
    return rows

def build_table_summary(
    families: dict[str, TableFamily],
    total_checks: list[dict[str, Any]],
    usage: list[dict[str, Any]],
    note_checks: list[dict[str, Any]],
    note_internal: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    totals_by_family: dict[str, Counter] = defaultdict(Counter)
    for row in total_checks:
        counter = totals_by_family[row["table_family_id"]]
        counter["candidate"] += 1
        counter[row["status"]] += 1
    usage_needs_by_family: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in usage:
        family_id = row["main_table_family_id"]
        need_id = str(row.get("reference_need_id") or row.get("main_fact_id") or "")
        usage_needs_by_family[family_id].setdefault(need_id, row)
    usage_by_family: dict[str, Counter] = defaultdict(Counter)
    for family_id, needs in usage_needs_by_family.items():
        counter = usage_by_family[family_id]
        for row in needs.values():
            counter["reference"] += 1
            counter[row["resolution_status"]] += 1
    checks_by_family: dict[str, Counter] = defaultdict(Counter)
    for row in note_checks:
        counter = checks_by_family[row["main_table_family_id"]]
        counter["checked"] += 1
        counter[row["status"]] += 1
    note_by_family: dict[str, Counter] = defaultdict(Counter)
    for row in note_internal:
        counter = note_by_family[row["table_family_id"]]
        counter["candidate"] += 1
        counter[row["status"]] += 1
    rows = []
    for family_id, family in sorted(families.items()):
        total = totals_by_family[family_id]
        use = usage_by_family[family_id]
        check = checks_by_family[family_id]
        note = note_by_family[family_id]
        rows.append({
            "table_family_id": family_id,
            "table_role": family.role,
            "statement_type": family.statement_type,
            "scope": family.scope,
            "periods": list(family.periods),
            "currency": family.currency,
            "unit": family.unit,
            "page_ranges": list(family.page_ranges),
            "total_candidate_count": total["candidate"],
            "total_checked_count": total["passed"] + total["failed"],
            "total_passed_count": total["passed"],
            "total_failed_count": total["failed"],
            "main_note_reference_count": use["reference"],
            "main_note_resolved_count": use["resolved"],
            "main_note_checked_count": check["checked"],
            "main_note_passed_count": check["passed"],
            "note_sum_candidate_count": note["candidate"],
            "note_sum_checked_count": note["passed"] + note["failed"],
            "note_sum_passed_count": note["passed"],
            "status": family.status,
            "missing_reasons": list(family.missing_reasons),
        })
    return rows


__all__ = [
    "merge_table_total_checks",
    "fact_column_key",
    "fact_physical_column_key",
    "fact_dimension_state",
    "build_parent_children",
    "component_fact_ids",
    "build_sum_check_rows",
    "build_relation_total_rows",
    "build_table_summary",
]
