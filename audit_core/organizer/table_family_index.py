"""Build issuer-neutral table-family indexes from facts and catalog rows."""
from __future__ import annotations

import re
from typing import Any

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import MAIN_STATEMENTS, AmountFact

from .table_relation_common import (
    NOTE_STATEMENT,
    compact as _compact,
    fact_evidence as _evidence,
    fact_period_label as _period_label,
    fact_period_sort as _period_sort,
    fact_row_index as _row_index,
    fact_statement as _statement,
    fact_table_id as _table_id,
    is_note_fact as _is_note_fact,
    page_ranges as _page_ranges,
    stable_id as _stable_id,
)


_TITLE_YEAR_PREFIX = re.compile(
    r"^(?:截至)?(?:19|20)\d{2}年(?:12月31日)?(?:止年度|年度|度)?"
)
_TITLE_NUMBER_PREFIX = re.compile(
    r"^(?:[一二三四五六七八九十百]+|\d{1,3})[、.．]"
)
_TITLE_CONTINUATION_SUFFIX = re.compile(
    r"(?:[（(](?:续|續|continued)[）)]|-?continued)$",
    re.IGNORECASE,
)


def _statement_title_key(value: Any) -> str:
    compact = _compact(value)
    compact = _TITLE_YEAR_PREFIX.sub("", compact)
    compact = _TITLE_NUMBER_PREFIX.sub("", compact)
    compact = _TITLE_CONTINUATION_SUFFIX.sub("", compact)
    return compact.strip(":：-—_").casefold()


def fact_family_key(fact: AmountFact) -> tuple[Any, ...]:
    evidence = _evidence(fact)
    statement = _statement(fact) or "未识别表格"
    scope = str(fact.scope or "unknown")
    currency = str(fact.currency or "")
    unit = str(fact.unit or "")
    if _is_note_fact(fact):
        identity = dict(evidence.get("note_identity") or {})
        sequence = str(
            evidence.get("note_sequence_reference")
            or identity.get("sequence_reference")
            or ""
        ).strip()
        return (
            "note",
            str(evidence.get("note_reference") or ""),
            str(evidence.get("note_child_reference") or ""),
            sequence,
            scope,
            currency,
            unit,
        )
    if statement in MAIN_STATEMENTS:
        return (
            "main",
            statement,
            _statement_title_key(evidence.get("table_title") or evidence.get("table_id")),
            scope,
            currency,
            unit,
        )
    title = _compact(evidence.get("table_title") or evidence.get("table_id") or "")
    return ("other", statement, title, scope, currency, unit)

def fact_family_role(fact: AmountFact) -> str:
    if _is_note_fact(fact):
        return "note"
    if _statement(fact) in MAIN_STATEMENTS:
        return "main_statement"
    return "other"

def family_key_from_table(table: dict[str, Any]) -> tuple[Any, ...]:
    statement = str(table.get("statement_type") or "未识别表格")
    scope = str(table.get("scope") or "unknown")
    currency = str(table.get("currency") or "")
    unit = str(table.get("unit") or "")
    if (
        str(table.get("context_kind") or "") in {"note", "note_continuation"}
        or statement == NOTE_STATEMENT
    ):
        identity = dict(table.get("note_identity") or {})
        sequence = str(
            table.get("note_sequence_reference")
            or identity.get("sequence_reference")
            or ""
        ).strip()
        return (
            "note",
            str(table.get("note_reference") or ""),
            str(table.get("note_child_reference") or ""),
            sequence,
            scope,
            currency,
            unit,
        )
    if statement in MAIN_STATEMENTS:
        return (
            "main",
            statement,
            _statement_title_key(table.get("title") or table.get("table_id")),
            scope,
            currency,
            unit,
        )
    title = _compact(table.get("title") or table.get("table_id") or "")
    return ("other", statement, title, scope, currency, unit)

def build_families(
    facts: list[AmountFact],
    table_catalog: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, TableFamily], dict[str, list[AmountFact]], dict[str, str]]:
    groups: dict[str, dict[str, Any]] = {}
    family_by_table_id: dict[str, str] = {}
    for table in table_catalog or []:
        key = family_key_from_table(table)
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
        key = fact_family_key(fact)
        family_id = family_by_table_id.get(table_id)
        if family_id and groups.get(family_id, {}).get("key") != key:
            family_id = ""
        if not family_id:
            family_id = _stable_id("TF", key)
            groups.setdefault(family_id, {
                "key": key, "tables": [], "facts": [],
            })
            if table_id and table_id not in family_by_table_id:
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


def table_row(family: TableFamily) -> dict[str, Any]:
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


__all__ = [
    "fact_family_key",
    "fact_family_role",
    "family_key_from_table",
    "build_families",
    "table_row",
]
