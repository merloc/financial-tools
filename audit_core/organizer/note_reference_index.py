"""Build note-reference, title and total-fact indexes."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Any

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import AmountFact
from audit_core.note_refs import (
    accounting_label_key,
    format_reference_path,
    identity_label,
    parse_reference_path,
)

from .fact_book import period_key
from .table_family_index import fact_family_key as _family_key, family_key_from_table as _family_key_from_table
from .table_relation_common import (
    compact as _compact,
    fact_evidence as _evidence,
    stable_id as _stable_id,
    fact_table_id as _table_id,
)


def build_note_total_index(
    note_facts: list[AmountFact],
) -> tuple[
    dict[tuple[Any, ...], list[AmountFact]],
    dict[tuple[Any, ...], list[AmountFact]],
    dict[tuple[Any, ...], list[AmountFact]],
    dict[str, AmountFact],
    dict[str, list[AmountFact]],
]:
    exact: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    loose: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    parent_loose: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    linked: dict[str, AmountFact] = {}
    reference_index: dict[str, list[AmountFact]] = defaultdict(list)
    for fact in note_facts:
        evidence = _evidence(fact)
        if (
            fact.measure_role not in {"note_total", "note_subtotal", "note_detail"}
            and not evidence.get("note_links")
        ):
            continue
        full_path = note_evidence_path(evidence)
        parent_reference, child_segments = parse_reference_path(full_path)
        child_reference = format_reference_path("", child_segments)
        parent_reference = parent_reference or full_path
        if full_path:
            reference_index[full_path].append(fact)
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
    return exact, loose, parent_loose, linked, reference_index

_GENERIC_NOTE_TITLES = {
    "", "附注", "附注表", "附注（续）", "续",
    "财务报表附注", "合并财务报表附注",
    "母公司财务报表附注", "公司财务报表附注",
    "财务报表主要项目注释",
    "合并财务报表主要项目注释",
    "母公司财务报表主要项目注释",
    "公司财务报表主要项目注释",
    "主要项目注释", "财务报表", "合并财务报表",
    "母公司财务报表", "公司财务报表",
    "合计", "小计", "期末余额", "年末余额",
    "账面价值", "账面净值", "净额",
}


def normalized_note_title(fact: AmountFact) -> str:
    return normalized_title(_evidence(fact).get("table_title") or "")


def reference_parts(value: Any) -> tuple[str, str]:
    text = _compact(value)
    parent, segments = parse_reference_path(text)
    if not parent:
        return text, text
    return parent, format_reference_path(parent, segments)


def note_evidence_path(evidence: dict[str, Any]) -> str:
    """Return the canonical full note path without flattening nested children."""
    identity = dict(evidence.get("note_identity") or {})
    sequence = str(
        evidence.get("note_sequence_reference")
        or identity.get("sequence_reference")
        or ""
    ).strip()
    if sequence:
        parent, segments = parse_reference_path(sequence)
        return format_reference_path(parent, segments) if parent else sequence

    raw_reference = str(evidence.get("note_reference") or "").strip()
    raw_child = str(evidence.get("note_child_reference") or "").strip()
    parent, segments = parse_reference_path(raw_reference)
    child_parent, child_segments = parse_reference_path(raw_child)
    if parent:
        if child_parent and not (
            segments
            and child_parent == segments[0]
            and not child_segments
        ):
            segments = segments + (child_parent,) + child_segments
        return format_reference_path(parent, segments)
    if child_parent:
        return format_reference_path(child_parent, child_segments)
    return ""

def normalized_title(value: Any) -> str:
    title = _compact(unicodedata.normalize("NFKC", str(value or "")))
    title = re.sub(
        r"^[（(][A-Za-z0-9一二三四五六七八九十百]{1,8}[）)]",
        "",
        title,
    )
    title = re.sub(
        r"^(?:附注|附註)?\d{1,3}(?:\.\d{1,3})*(?:[.．、])?",
        "",
        title,
    )
    title = re.sub(
        r"^(?:附注|附註)?[一二三四五六七八九十百]+[、.．]",
        "",
        title,
    )
    title = re.sub(
        r"(?:[（(](?:续|續|continued)[）)]|-?continued)$",
        "",
        title,
        flags=re.IGNORECASE,
    )
    return title.strip(":：-—_")


def note_identity_titles(fact: AmountFact) -> tuple[str, ...]:
    evidence = _evidence(fact)
    identity = evidence.get("note_identity") or {}
    values = (
        evidence.get("table_title"),
        evidence.get("note_title"),
        identity.get("title"),
        identity.get("parent_title"),
    )
    return tuple(dict.fromkeys(
        title for title in (normalized_title(value) for value in values) if title
    ))


def note_specific_titles(fact: AmountFact) -> tuple[str, ...]:
    return tuple(
        title for title in note_identity_titles(fact)
        if title not in _GENERIC_NOTE_TITLES
    )


def has_specific_note_title(fact: AmountFact) -> bool:
    return bool(note_specific_titles(fact))


def main_label_matches_title(main: AmountFact, title: str) -> bool:
    main_label = identity_label(
        _evidence(main).get("raw_label") or main.concept_id
    )
    normalized = normalized_title(title)
    left = accounting_label_key(main_label)
    right = accounting_label_key(normalized)
    return bool(
        left and right and left == right
    )

def note_title_matches(main: AmountFact, note: AmountFact) -> bool:
    return any(
        main_label_matches_title(main, title)
        for title in note_identity_titles(note)
    )


def build_note_reference_index(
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
        full = note_evidence_path({
            "note_reference": table.get("note_reference"),
            "note_child_reference": table.get("note_child_reference"),
            "note_sequence_reference": table.get("note_sequence_reference"),
            "note_identity": table.get("note_identity") or {},
        })
        if full:
            parent, _ = parse_reference_path(full)
            values = {parent, full}
        else:
            parent, full = reference_parts(table.get("note_reference"))
            values = {parent, full}
        for value in values:
            if value:
                references[value].add(family_id)
        for value in (table.get("note_title"), table.get("title")):
            if str(value or "").strip():
                titles[family_id].add(str(value))
    for fact in note_facts:
        family_id = family_by_fact_lookup(fact, families)
        if not family_id:
            continue
        evidence = _evidence(fact)
        full = note_evidence_path(evidence)
        if full:
            parent, _ = parse_reference_path(full)
            values = {parent, full}
        else:
            parent, full = reference_parts(evidence.get("note_reference"))
            values = {parent, full}
        for value in values:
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

def family_by_fact_lookup(
    fact: AmountFact,
    families: dict[str, TableFamily],
) -> str:
    key = _family_key(fact)
    key_family_id = _stable_id("TF", key)
    if key_family_id in families:
        return key_family_id
    table_id = _table_id(fact)
    for family_id, family in families.items():
        if table_id and table_id in family.table_ids:
            return family_id
    return ""

__all__ = [
    "build_note_total_index",
    "normalized_note_title",
    "note_evidence_path",
    "reference_parts",
    "normalized_title",
    "main_label_matches_title",
    "note_identity_titles",
    "note_specific_titles",
    "has_specific_note_title",
    "note_title_matches",
    "build_note_reference_index",
    "family_by_fact_lookup",
]
