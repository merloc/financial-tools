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


TOTAL_LABELS = {"合计", "合計", "总计", "總計", "总额", "總額"}
SUBTOTAL_LABELS = {"小计", "小計"}
NOTE_STATEMENT = "附注"
DEFAULT_TOLERANCE = Decimal("1")


def _compact(value: Any) -> str:
    return re.sub(r"[\s\u1160\uffa0\ufff0\u200b]+", "", str(value or ""))


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _decimal_text(value: Decimal | None) -> str:
    if value is None:
        return ""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _stable_id(prefix: str, payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return prefix + "-" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _evidence(fact: AmountFact) -> dict[str, Any]:
    return dict(fact.evidence or {})


def _statement(fact: AmountFact) -> str:
    return str(_evidence(fact).get("statement_type") or "")


def _table_id(fact: AmountFact) -> str:
    table_id = str(_evidence(fact).get("table_id") or "")
    if table_id:
        return table_id
    return str(fact.source_path[0]) if fact.source_path else ""


def _row_index(fact: AmountFact) -> int:
    return _int(_evidence(fact).get("row_index"), 10**9)


def _column_index(fact: AmountFact) -> int:
    return _int(_evidence(fact).get("column_index"), -1)


def _row_role(fact: AmountFact) -> str:
    evidence = _evidence(fact)
    role = str(evidence.get("row_role") or "")
    if role:
        return role
    if fact.measure_role == "note_total":
        return "total"
    if fact.measure_role == "note_subtotal":
        return "subtotal"
    label = _compact(evidence.get("raw_label") or fact.concept_id)
    if label in TOTAL_LABELS:
        return "total"
    if label in SUBTOTAL_LABELS:
        return "subtotal"
    return "item"


def _is_note_fact(fact: AmountFact) -> bool:
    return fact.source_type == "CITED_NOTE" or _statement(fact) == NOTE_STATEMENT


def _period_label(fact: AmountFact) -> str:
    return period_label(fact.period)


def _period_sort(fact: AmountFact) -> str:
    return period_key(fact.period)


def _page_ranges(pages: Iterable[int]) -> list[list[int]]:
    numbers = sorted({int(page) for page in pages if page is not None})
    if not numbers:
        return []
    ranges = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        ranges.append([start, previous])
        start = previous = number
    ranges.append([start, previous])
    return ranges


def _family_key(fact: AmountFact) -> tuple[Any, ...]:
    evidence = _evidence(fact)
    statement = _statement(fact) or "未识别表格"
    scope = str(fact.scope or "unknown")
    currency = str(fact.currency or "")
    unit = str(fact.unit or "")
    if _is_note_fact(fact):
        return (
            "note",
            str(evidence.get("note_reference") or ""),
            str(evidence.get("note_child_reference") or ""),
            scope,
            currency,
            unit,
        )
    if statement in MAIN_STATEMENTS:
        return ("main", statement, scope, currency, unit)
    title = _compact(evidence.get("table_title") or evidence.get("table_id") or "")
    return ("other", statement, title, scope, currency, unit)


def _family_role(fact: AmountFact) -> str:
    if _is_note_fact(fact):
        return "note"
    if _statement(fact) in MAIN_STATEMENTS:
        return "main_statement"
    return "other"


def _family_key_from_table(table: dict[str, Any]) -> tuple[Any, ...]:
    statement = str(table.get("statement_type") or "未识别表格")
    scope = str(table.get("scope") or "unknown")
    currency = str(table.get("currency") or "")
    unit = str(table.get("unit") or "")
    if (
        str(table.get("context_kind") or "") in {"note", "note_continuation"}
        or statement == NOTE_STATEMENT
    ):
        return (
            "note",
            str(table.get("note_reference") or ""),
            str(table.get("note_child_reference") or ""),
            scope,
            currency,
            unit,
        )
    if statement in MAIN_STATEMENTS:
        return ("main", statement, scope, currency, unit)
    title = _compact(table.get("title") or table.get("table_id") or "")
    return ("other", statement, title, scope, currency, unit)


def _build_families(
    facts: list[AmountFact],
    table_catalog: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, TableFamily], dict[str, list[AmountFact]], dict[str, str]]:
    groups: dict[str, dict[str, Any]] = {}
    family_by_table_id: dict[str, str] = {}
    for table in table_catalog or []:
        key = _family_key_from_table(table)
        family_id = _stable_id("TF", key)
        group = groups.setdefault(family_id, {
            "key": key, "tables": [], "facts": [],
        })
        group["tables"].append(dict(table))
        table_id = str(table.get("table_id") or "")
        if table_id:
            family_by_table_id[table_id] = family_id
    for fact in facts:
        table_id = _table_id(fact)
        family_id = family_by_table_id.get(table_id)
        if not family_id:
            key = _family_key(fact)
            family_id = _stable_id("TF", key)
            groups.setdefault(family_id, {
                "key": key, "tables": [], "facts": [],
            })
            if table_id:
                family_by_table_id[table_id] = family_id
        groups[family_id]["facts"].append(fact)

    families: dict[str, TableFamily] = {}
    facts_by_family: dict[str, list[AmountFact]] = {}
    family_by_fact_id: dict[str, str] = {}
    for family_id, group in groups.items():
        key = group["key"]
        members = list(group["facts"])
        table_records = list(group["tables"])
        statement_types = sorted({_statement(fact) for fact in members if _statement(fact)})
        statement_types.extend(sorted({
            str(table.get("statement_type") or "")
            for table in table_records
            if table.get("statement_type")
        }))
        statement_types = sorted(set(statement_types))
        statement_type = statement_types[0] if len(statement_types) == 1 else (
            NOTE_STATEMENT if key[0] == "note" else "未知表格"
        )
        role = (
            "note" if key[0] == "note"
            else "main_statement" if key[0] == "main"
            else "other"
        )
        if not members and table_records:
            context_kind = str(table_records[0].get("context_kind") or "")
            role = "note" if context_kind in {"note", "note_continuation"} else (
                "main_statement" if statement_type in MAIN_STATEMENTS else "other"
            )
        scopes = sorted({str(fact.scope or "unknown") for fact in members})
        scopes.extend(sorted({
            str(table.get("scope") or "unknown") for table in table_records
        }))
        scopes = sorted(set(scopes))
        currencies = sorted({str(fact.currency or "") for fact in members if fact.currency})
        currencies.extend(sorted({
            str(table.get("currency") or "") for table in table_records
            if table.get("currency")
        }))
        currencies = sorted(set(currencies))
        units = sorted({str(fact.unit or "") for fact in members if fact.unit})
        units.extend(sorted({
            str(table.get("unit") or "") for table in table_records
            if table.get("unit")
        }))
        units = sorted(set(units))
        periods = sorted(
            {_period_label(fact) for fact in members if _period_label(fact)},
            key=lambda value: min(
                (_period_sort(fact) for fact in members if _period_label(fact) == value),
                default=value,
            ),
        )
        periods.extend(sorted({
            str(period)
            for table in table_records
            for period in table.get("periods") or []
            if period
        }))
        periods = sorted(set(periods))
        table_ids = sorted({_table_id(fact) for fact in members if _table_id(fact)})
        table_ids.extend(sorted({
            str(table.get("table_id") or "") for table in table_records
            if table.get("table_id")
        }))
        table_ids = sorted(set(table_ids))
        pages = sorted({int(fact.page) for fact in members if fact.page is not None})
        pages.extend(sorted({
            int(page)
            for table in table_records
            for page in table.get("evidence_pages") or []
            if page is not None
        }))
        pages = sorted(set(pages))
        rows = {
            (_table_id(fact), _row_index(fact))
            for fact in members
        }
        note_rows = {
            (_table_id(fact), _row_index(fact))
            for fact in members
            if str(_evidence(fact).get("note_reference") or "").strip()
        }
        catalog_row_count = sum(int(table.get("row_count") or 0) for table in table_records)
        catalog_note_rows = sum(
            int(table.get("note_reference_row_count") or 0) for table in table_records
        )
        reasons = {
            str(reason)
            for table in table_records
            for reason in table.get("reasons") or []
            if reason
        }
        if statement_type in {"", "未知表格"}:
            reasons.add("statement_title_unbound")
        if scopes != ["合并"] and scopes != ["母公司"] and scopes != ["公司"]:
            if scopes == ["unknown"] or not scopes:
                reasons.add("scope_unbound")
        if not currencies:
            reasons.add("currency_unbound")
        if not units:
            reasons.add("unit_unbound")
        if not periods:
            reasons.add("period_unbound")
        status = "verified" if not reasons else "candidate"
        family = TableFamily(
            table_family_id=family_id,
            role=role,
            statement_type=statement_type,
            scope=scopes[0] if len(scopes) == 1 else "unknown",
            periods=periods,
            currency=currencies[0] if len(currencies) == 1 else "",
            unit=units[0] if len(units) == 1 else "",
            page_ranges=_page_ranges(pages),
            table_ids=table_ids,
            row_count=catalog_row_count or len(rows),
            fact_count=len(members),
            note_reference_row_count=catalog_note_rows or len(note_rows),
            status=status,
            identity_evidence_pages=pages[:20],
            missing_reasons=sorted(reasons),
        )
        families[family_id] = family
        facts_by_family[family_id] = members
        for fact in members:
            family_by_fact_id[fact.id] = family_id
    return families, facts_by_family, family_by_fact_id


def _table_row(family: TableFamily) -> dict[str, Any]:
    return {
        "table_family_id": family.table_family_id,
        "statement_type": family.statement_type,
        "role": family.role,
        "scope": family.scope,
        "periods": list(family.periods),
        "currency": family.currency,
        "unit": family.unit,
        "page_ranges": list(family.page_ranges),
        "table_ids": list(family.table_ids),
        "row_count": family.row_count,
        "fact_count": family.fact_count,
        "note_reference_row_count": family.note_reference_row_count,
        "identity_status": family.status,
        "identity_evidence_pages": list(family.identity_evidence_pages),
        "missing_reasons": list(family.missing_reasons),
    }


def _column_key(fact: AmountFact) -> tuple[Any, ...]:
    return (
        _column_index(fact),
        _period_label(fact),
        str(fact.scope or "unknown"),
        str(fact.currency or ""),
        str(fact.unit or ""),
    )


def _parent_children(facts: list[AmountFact]) -> dict[int, set[int]]:
    result: dict[int, set[int]] = defaultdict(set)
    for fact in facts:
        parent = _evidence(fact).get("parent_row")
        if parent is None:
            continue
        result[_int(parent, -1)].add(_row_index(fact))
    return result


def _component_ids(total: AmountFact, family_facts: list[AmountFact]) -> tuple[list[str], str]:
    declared = [
        str(value) for value in _evidence(total).get("component_fact_ids") or []
        if str(value)
    ]
    if declared:
        return declared, ""
    total_row = _row_index(total)
    column = _column_key(total)
    candidates = [
        fact for fact in family_facts
        if fact.id != total.id
        and _table_id(fact) == _table_id(total)
        and _column_key(fact) == column
        and _row_index(fact) < total_row
    ]
    if not candidates:
        return [], "component_missing"
    previous_boundary = max(
        (
            _row_index(fact)
            for fact in candidates
            if _row_role(fact) in {"total", "subtotal"}
        ),
        default=-1,
    )
    block = [fact for fact in candidates if _row_index(fact) > previous_boundary]
    if not block:
        return [], "component_block_empty"
    block_ids = {fact.id for fact in block}
    rows = {_row_index(fact): fact for fact in block}
    parents = _parent_children(block)
    parent_rows_with_children = {
        row for row, children in parents.items()
        if row in rows and any(child in rows for child in children)
    }
    selected = [
        fact for fact in block
        if not (
            fact.id in block_ids
            and _row_index(fact) in parent_rows_with_children
        )
    ]
    if not selected:
        return [], "component_missing"
    non_parent_totals = [
        fact for fact in selected
        if _row_role(fact) in {"total", "subtotal"}
    ]
    if len(non_parent_totals) > 1:
        return [], "component_hierarchy_ambiguous"
    return [fact.id for fact in sorted(selected, key=lambda item: (_row_index(item), item.id))], ""


def _sum_check_rows(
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
            elif allow_inference:
                component_ids, reason = _component_ids(total, family_facts)
            else:
                component_ids, reason = [], (
                    "formula_not_declared" if main_only else "component_mapping_missing"
                )
            if note_only and len(component_ids) < 2:
                component_ids = []
                reason = "component_missing"
            elif not declared and allow_inference and len(component_ids) < 2:
                component_ids = []
                reason = "component_missing"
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
                "table_role": "note" if _is_note_fact(total) else "main_statement",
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


def _relation_total_rows(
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


def _note_total_index(
    note_facts: list[AmountFact],
) -> tuple[
    dict[tuple[Any, ...], list[AmountFact]],
    dict[tuple[Any, ...], list[AmountFact]],
    dict[tuple[Any, ...], list[AmountFact]],
    dict[str, AmountFact],
]:
    exact: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    loose: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    parent_loose: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    linked: dict[str, AmountFact] = {}
    for fact in note_facts:
        evidence = _evidence(fact)
        if fact.measure_role != "note_total" and not evidence.get("note_links"):
            continue
        note_reference = str(evidence.get("note_reference") or "")
        parent_reference, parsed_child = parse_reference(note_reference)
        child_reference = parse_reference(
            evidence.get("note_child_reference")
        )[0] or parsed_child
        parent_reference = parent_reference or note_reference
        key_base = (
            parent_reference,
            child_reference,
            str(fact.scope or "unknown"),
            period_key(fact.period),
            fact.concept_id,
            str(fact.currency or ""),
            str(fact.unit or ""),
        )
        exact[key_base].append(fact)
        loose[key_base[:4] + (str(fact.currency or ""), str(fact.unit or ""))].append(fact)
        parent_loose[
            (parent_reference,)
            + key_base[2:4]
            + (fact.concept_id, str(fact.currency or ""), str(fact.unit or ""))
        ].append(fact)
        for link in evidence.get("note_links") or []:
            main_id = str(link.get("main_fact_id") or "")
            if main_id:
                linked[main_id] = fact
    return exact, loose, parent_loose, linked


def _normalized_note_title(fact: AmountFact) -> str:
    title = _compact(_evidence(fact).get("table_title") or "")
    title = re.sub(r"^(?:附注|附註)?\d{1,2}(?:\(\d{1,2}\))?[.．、]?", "", title)
    return title.strip(":：-—_")


def _reference_parts(value: Any) -> tuple[str, str]:
    text = _compact(value)
    parent, child = parse_reference(text)
    if not parent:
        return text, text
    return parent, combine_reference(parent, child)


def _normalized_title(value: Any) -> str:
    title = _compact(value)
    title = re.sub(r"^(?:附注|附註)?\d{1,2}(?:\(\d{1,2}\))?[.．、]?", "", title)
    return title.strip(":：-—_")


def _main_label_matches_title(main: AmountFact, title: str) -> bool:
    main_label = _compact(_evidence(main).get("raw_label") or main.concept_id)
    normalized = _normalized_title(title)
    return bool(main_label and normalized and main_label == normalized)


def _note_title_matches(main: AmountFact, note: AmountFact) -> bool:
    for link in _evidence(note).get("note_links") or []:
        if (
            str(link.get("main_fact_id") or "") == main.id
            and str(link.get("target_selection") or "")
            == "semantic_path_label_role"
        ):
            return True
    note_title = _normalized_note_title(note)
    parent_title = _compact(
        (_evidence(note).get("note_identity") or {}).get("parent_title") or ""
    )
    return _main_label_matches_title(main, note_title) or _main_label_matches_title(
        main, parent_title
    )


def _note_reference_index(
    families: dict[str, TableFamily],
    catalog: list[dict[str, Any]],
    note_facts: list[AmountFact],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    references: dict[str, set[str]] = defaultdict(set)
    titles: dict[str, set[str]] = defaultdict(set)
    for table in catalog:
        family_id = _stable_id("TF", _family_key_from_table(table))
        family = families.get(family_id)
        if family is None or family.role != "note":
            continue
        reference = str(table.get("note_reference") or "")
        parent, parsed_child = parse_reference(reference)
        child = parse_reference(table.get("note_child_reference"))[0] or parsed_child
        if parent:
            full = combine_reference(parent, child)
        else:
            parent, full = _reference_parts(reference)
        for value in {parent, full}:
            if value:
                references[value].add(family_id)
        for value in (table.get("note_title"), table.get("title")):
            if str(value or "").strip():
                titles[family_id].add(str(value))
    for fact in note_facts:
        family_id = _family_by_fact_lookup(fact, families)
        if not family_id:
            continue
        evidence = _evidence(fact)
        parent, full = _reference_parts(evidence.get("note_reference"))
        child_reference = parse_reference(
            evidence.get("note_child_reference")
        )[0] or parse_reference(evidence.get("note_reference"))[1]
        if parent and child_reference:
            full = combine_reference(parent, child_reference)
        for value in {parent, full}:
            if value:
                references[value].add(family_id)
        for value in (
            evidence.get("table_title"),
            evidence.get("note_title"),
            (evidence.get("note_identity") or {}).get("title"),
            (evidence.get("note_identity") or {}).get("parent_title"),
        ):
            if str(value or "").strip():
                titles[family_id].add(str(value))
    return references, titles


def _note_heading_reference_index(book: FactBook) -> set[tuple[str, str]]:
    diagnostics = dict(book.collection.diagnostics or {})
    note_diagnostics = dict(diagnostics.get("note_fact_producer") or {})
    records = list(note_diagnostics.get("identity_records") or [])
    references: set[tuple[str, str]] = set()
    for record in records:
        scope = str(record.get("chapter_scope") or "unknown")
        parent = str(record.get("explicit_reference") or "")
        child = str(record.get("child_reference") or "")
        values = {
            parent,
            str(record.get("sequence_reference") or ""),
        }
        if parent and child:
            values.add(combine_reference(parent, child))
        for value in values:
            if value:
                references.add((scope, value))
                if scope in {"", "unknown"}:
                    references.add(("*", value))
    return references


def _note_pending_index(
    book: FactBook,
) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    diagnostics = dict(book.collection.diagnostics or {})
    note_diagnostics = dict(diagnostics.get("note_fact_producer") or {})
    pending: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in note_diagnostics.get("pending_items") or []:
        evidence = dict(item.get("evidence") or {})
        identity = dict(evidence.get("note_identity") or {})
        parent = str(
            identity.get("explicit_reference")
            or identity.get("section_reference")
            or ""
        )
        child = str(identity.get("child_reference") or "")
        scope = str(identity.get("chapter_scope") or "unknown")
        if not parent:
            continue
        pending[(scope, parent, child)].append(dict(item))
    return pending


def _pending_note_details(
    pending: dict[tuple[str, str, str], list[dict[str, Any]]],
    scope: str,
    parent: str,
    child: str,
) -> list[dict[str, Any]]:
    normalized_scope = str(scope or "unknown")
    keys = [
        (normalized_scope, parent, child),
        ("*", parent, child),
    ]
    if normalized_scope != "unknown":
        keys.append(("unknown", parent, child))
    details: list[dict[str, Any]] = []
    for key in keys:
        details.extend(pending.get(key, []))
    return details


def _heading_exists(
    references: set[tuple[str, str]],
    scope: str,
    *values: str,
) -> bool:
    normalized_scope = str(scope or "unknown")
    return any(
        (normalized_scope, value) in references or ("*", value) in references
        for value in values
        if value
    )


def _family_by_fact_lookup(
    fact: AmountFact,
    families: dict[str, TableFamily],
) -> str:
    table_id = _table_id(fact)
    for family_id, family in families.items():
        if table_id and table_id in family.table_ids:
            return family_id
    key = _family_key(fact)
    family_id = _stable_id("TF", key)
    return family_id if family_id in families else ""


def _main_note_rows(
    main_facts: list[AmountFact],
    note_facts: list[AmountFact],
    family_by_fact_id: dict[str, str],
    families: dict[str, TableFamily],
    facts_by_family: dict[str, list[AmountFact]],
    references: dict[str, set[str]],
    family_titles: dict[str, set[str]],
    heading_references: set[tuple[str, str]],
    pending_by_reference: dict[tuple[str, str, str], list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    exact, loose, parent_loose, linked = _note_total_index(note_facts)
    usage: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    for main in main_facts:
        evidence = _evidence(main)
        note_reference = str(evidence.get("note_reference") or "").strip()
        if not note_reference:
            continue
        main_family = family_by_fact_id.get(main.id, "")
        parent_reference, full_reference = _reference_parts(note_reference)
        _, parsed_child = parse_reference(note_reference)
        main_child_reference = str(
            evidence.get("note_child_reference") or parsed_child
        ).strip()
        if parent_reference and main_child_reference:
            full_reference = combine_reference(parent_reference, main_child_reference)
        if main_child_reference:
            referenced_families = set(references.get(full_reference, set()))
        else:
            referenced_families = set(references.get(parent_reference, set()))
        note_family = ""
        note_family_ids: list[str] = []
        reference_status = "missing"
        reference_basis = ""
        if len(referenced_families) == 1:
            note_family = next(iter(referenced_families))
            note_family_ids = [note_family]
            reference_status = "resolved"
            reference_basis = (
                "note_path_unique"
                if main_child_reference else "parent_number_unique"
            )
        elif len(referenced_families) > 1:
            title_matches = [
                family_id for family_id in referenced_families
                if any(
                    _main_label_matches_title(main, title)
                    for title in family_titles.get(family_id, set())
                )
            ]
            if len(title_matches) == 1:
                note_family = title_matches[0]
                note_family_ids = [note_family]
                reference_status = "resolved"
                reference_basis = (
                    "note_path_and_title"
                    if main_child_reference else "parent_number_and_title"
                )
            else:
                note_family_ids = sorted(referenced_families)
                reference_status = "ambiguous"
                reference_basis = (
                    "note_path_multiple"
                    if main_child_reference else "parent_number_multiple"
                )

        linked_note = linked.get(main.id)
        candidate_facts: list[AmountFact] = []
        note_fact = None
        target_families = set(note_family_ids) if note_family_ids else (
            {note_family} if note_family else set()
        )
        if linked_note is not None and (
            not target_families
            or family_by_fact_id.get(linked_note.id, "") in target_families
        ):
            note_fact = linked_note
            candidate_facts = [linked_note]
        else:
            exact_key = (
                parent_reference,
                main_child_reference,
                str(main.scope or "unknown"),
                period_key(main.period),
                main.concept_id,
                str(main.currency or ""),
                str(main.unit or ""),
            )
            candidate_facts = exact.get(exact_key, [])
            if target_families:
                family_candidates = [
                    fact for fact in candidate_facts
                    if family_by_fact_id.get(fact.id, "") in target_families
                ]
                if family_candidates:
                    candidate_facts = family_candidates
            if len(candidate_facts) == 1:
                note_fact = candidate_facts[0]
            else:
                loose_key = (
                    parent_reference,
                    main_child_reference,
                    str(main.scope or "unknown"),
                    period_key(main.period),
                    str(main.currency or ""),
                    str(main.unit or ""),
                )
                loose_candidates = loose.get(loose_key, [])
                if target_families:
                    loose_candidates = [
                        fact for fact in loose_candidates
                        if family_by_fact_id.get(fact.id, "") in target_families
                    ]
                if loose_candidates:
                    candidate_facts = loose_candidates
                    if len(loose_candidates) == 1:
                        note_fact = loose_candidates[0]
            if not candidate_facts and not main_child_reference:
                parent_key = (
                    parent_reference,
                    str(main.scope or "unknown"),
                    period_key(main.period),
                    main.concept_id,
                    str(main.currency or ""),
                    str(main.unit or ""),
                )
                candidate_facts = parent_loose.get(parent_key, [])
                if target_families:
                    candidate_facts = [
                        fact for fact in candidate_facts
                        if family_by_fact_id.get(fact.id, "") in target_families
                    ]
                if len(candidate_facts) == 1:
                    note_fact = candidate_facts[0]
        comparison_status = "not_verifiable"
        missing_reasons: list[str] = []
        gap_reason = ""
        gap_subreason = ""
        gap_detail_reasons: list[str] = []
        legacy_gap_reason = ""
        difference = None
        if note_fact is not None and _note_title_matches(main, note_fact):
            multiplier = Decimal("1")
            for link in _evidence(note_fact).get("note_links") or []:
                if str(link.get("main_fact_id") or "") == main.id:
                    multiplier = Decimal(str(link.get("source_multiplier") or "1"))
                    break
            difference = note_fact.value * multiplier - main.value
            comparison_status = "passed" if abs(difference) <= DEFAULT_TOLERANCE else "failed"
        elif reference_status == "ambiguous":
            missing_reasons.append("multiple_note_candidates")
            gap_reason = MULTIPLE_TARGETS
            gap_subreason = "multiple_note_candidates"
            gap_detail_reasons = list(missing_reasons)
            legacy_gap_reason = "NOTE_TABLE_BOUNDARY_AMBIGUOUS"
        elif len(candidate_facts) > 1:
            missing_reasons.append("multiple_note_candidates")
            gap_reason = MULTIPLE_TARGETS
            gap_subreason = "multiple_note_candidates"
            gap_detail_reasons = list(missing_reasons)
            legacy_gap_reason = "MULTIPLE_TARGET_TOTALS"
        elif candidate_facts:
            missing_reasons.append("note_title_mismatch")
            gap_reason = TITLE_MISMATCH
            gap_subreason = "note_title_mismatch"
            gap_detail_reasons = list(missing_reasons)
            legacy_gap_reason = TITLE_MISMATCH
        else:
            pending_items = _pending_note_details(
                pending_by_reference,
                str(main.scope or "unknown"),
                parent_reference,
                main_child_reference,
            )
            pending_reasons = [
                str(reason)
                for item in pending_items
                for reason in (item.get("reasons") or [])
                if reason
            ]
            binding_subreason, binding_details = binding_diagnosis(pending_reasons)
            family_facts = list(facts_by_family.get(note_family, []))
            if reference_status == "resolved":
                if not family_facts and binding_subreason:
                    gap_reason = NOTE_CELL_BINDING_INCOMPLETE
                    gap_subreason = binding_subreason
                    gap_detail_reasons = binding_details
                    missing_reasons = [
                        "note_total_missing",
                        "note_cell_binding_incomplete",
                        *binding_details,
                    ]
                    legacy_gap_reason = "NOTE_TABLE_NOT_RECOVERED"
                elif not family_facts:
                    gap_reason = NOTE_TABLE_NOT_FOUND
                    gap_subreason = "table_has_no_facts"
                    gap_detail_reasons = ["note_table_not_found"]
                    missing_reasons = [
                        "note_total_missing",
                        "note_table_not_found",
                    ]
                    legacy_gap_reason = "NOTE_TABLE_NOT_RECOVERED"
                else:
                    gap_reason = TARGET_FACT_NOT_FOUND
                    gap_subreason, gap_detail_reasons = target_fact_diagnosis(
                        main, family_facts,
                    )
                    missing_reasons = [
                        "note_total_missing",
                        gap_subreason,
                        *gap_detail_reasons,
                    ]
                    legacy_gap_reason = "TARGET_TOTAL_MISSING"
            elif _heading_exists(
                heading_references,
                str(main.scope or "unknown"),
                full_reference,
                parent_reference,
            ):
                if binding_subreason:
                    gap_reason = NOTE_CELL_BINDING_INCOMPLETE
                    gap_subreason = binding_subreason
                    gap_detail_reasons = binding_details
                    missing_reasons = [
                        "note_total_missing",
                        "note_cell_binding_incomplete",
                        *binding_details,
                    ]
                else:
                    gap_reason = NOTE_TABLE_NOT_FOUND
                    gap_subreason = "note_table_not_found"
                    gap_detail_reasons = ["note_table_not_found"]
                    missing_reasons = [
                        "note_total_missing",
                        "note_table_not_found",
                    ]
                legacy_gap_reason = "NOTE_TABLE_NOT_RECOVERED"
            else:
                gap_reason = NOTE_HEADING_MISSING
                gap_subreason = "heading_not_found"
                gap_detail_reasons = ["note_heading_missing"]
                missing_reasons = [
                    "note_total_missing",
                    "note_heading_missing",
                ]
                legacy_gap_reason = NOTE_HEADING_MISSING
        note_family = note_family or (
            family_by_fact_id.get(note_fact.id, "") if note_fact is not None else ""
        )
        family = families.get(note_family)
        note_page_ranges = list(family.page_ranges) if family else []
        path_need_id = (
            f"{main_family}:{main.scope or 'unknown'}:"
            f"{parent_reference}:{main_child_reference}"
        )
        fact_need_id = (
            f"{path_need_id}:{main.concept_id}:"
            f"{_row_index(main)}:{_column_index(main)}"
        )
        usage.append({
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
                f"{main_family}:{parent_reference}:"
                f"{main_child_reference}"
            ),
            "path_need_id": path_need_id,
            "fact_need_id": fact_need_id,
            "note_reference": note_reference,
            "note_child_reference": main_child_reference,
            "note_family_id": note_family,
            "note_family_ids": note_family_ids,
            "note_title": (
                _evidence(note_fact).get("table_title", "") if note_fact
                else "；".join(sorted(family_titles.get(note_family, set())))
            ),
            "note_page": note_fact.page if note_fact else None,
            "note_page_ranges": note_page_ranges,
            "note_fact_id": note_fact.id if note_fact else "",
            "note_value": _decimal_text(note_fact.value) if note_fact else "",
            "scope": str(main.scope or "unknown"),
            "period": _period_label(main),
            "currency": str(main.currency or ""),
            "unit": str(main.unit or ""),
            "resolution_status": reference_status,
            "reference_match_basis": reference_basis,
            "comparison_status": comparison_status,
            "gap_reason": gap_reason,
            "gap_subreason": gap_subreason,
            "gap_detail_reasons": gap_detail_reasons,
            "legacy_gap_reason": legacy_gap_reason,
            "legacy_missing_reasons": (
                ["note_total_missing"] if legacy_gap_reason else []
            ),
            "difference": _decimal_text(difference),
            "missing_reasons": missing_reasons,
            "candidate_fact_ids": [fact.id for fact in candidate_facts],
            "evidence_pages": sorted({
                int(fact.page) for fact in [main, *candidate_facts]
                if fact.page is not None
            }),
        })
        if comparison_status in {"passed", "failed"} and note_fact is not None:
            checks.append({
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
                "note_column_index": _column_index(note_fact),
                "note_value": _decimal_text(note_fact.value),
                "scope": str(main.scope or "unknown"),
                "period": _period_label(main),
                "currency": str(main.currency or ""),
                "unit": str(main.unit or ""),
                "formula": "note_value - main_value",
                "difference": _decimal_text(difference),
                "tolerance": _decimal_text(DEFAULT_TOLERANCE),
                "status": comparison_status,
                "missing_reasons": missing_reasons,
            })
    return usage, checks


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6) if denominator else 0.0


def _table_summary(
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
    heading_references = _note_heading_reference_index(book)
    pending_by_reference = _note_pending_index(book)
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
