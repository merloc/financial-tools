"""Build note-reference, title and total-fact indexes."""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import AmountFact
from audit_core.note_refs import combine_reference, parse_reference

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
    dict[tuple[str, str], list[AmountFact]],
]:
    exact: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    loose: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    parent_loose: dict[tuple[Any, ...], list[AmountFact]] = defaultdict(list)
    linked: dict[str, AmountFact] = {}
    reference_index: dict[tuple[str, str], list[AmountFact]] = defaultdict(list)
    for fact in note_facts:
        evidence = _evidence(fact)
        if (
            fact.measure_role not in {"note_total", "note_subtotal", "note_detail"}
            and not evidence.get("note_links")
        ):
            continue
        note_reference = str(evidence.get("note_reference") or "")
        parent_reference, parsed_child = parse_reference(note_reference)
        child_reference = parse_reference(
            evidence.get("note_child_reference")
        )[0] or parsed_child
        parent_reference = parent_reference or note_reference
        if child_reference:
            reference_index[(parent_reference, child_reference)].append(fact)
        reference_index[(parent_reference, "")].append(fact)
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

def normalized_note_title(fact: AmountFact) -> str:
    title = _compact(_evidence(fact).get("table_title") or "")
    title = re.sub(r"^(?:附注|附註)?\d{1,2}(?:\(\d{1,2}\))?[.．、]?", "", title)
    return title.strip(":：-—_")

def reference_parts(value: Any) -> tuple[str, str]:
    text = _compact(value)
    parent, child = parse_reference(text)
    if not parent:
        return text, text
    return parent, combine_reference(parent, child)

def normalized_title(value: Any) -> str:
    title = _compact(value)
    title = re.sub(r"^(?:附注|附註)?\d{1,2}(?:\(\d{1,2}\))?[.．、]?", "", title)
    return title.strip(":：-—_")

def main_label_matches_title(main: AmountFact, title: str) -> bool:
    main_label = _compact(_evidence(main).get("raw_label") or main.concept_id)
    normalized = normalized_title(title)
    return bool(main_label and normalized and main_label == normalized)

def note_title_matches(main: AmountFact, note: AmountFact) -> bool:
    for link in _evidence(note).get("note_links") or []:
        if (
            str(link.get("main_fact_id") or "") == main.id
            and str(link.get("target_selection") or "")
            == "semantic_path_label_role"
        ):
            return True
    note_title = normalized_note_title(note)
    parent_title = _compact(
        (_evidence(note).get("note_identity") or {}).get("parent_title") or ""
    )
    return main_label_matches_title(main, note_title) or main_label_matches_title(
        main, parent_title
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
        reference = str(table.get("note_reference") or "")
        parent, parsed_child = parse_reference(reference)
        child = parse_reference(table.get("note_child_reference"))[0] or parsed_child
        if parent:
            full = combine_reference(parent, child)
        else:
            parent, full = reference_parts(reference)
        for value in {parent, full}:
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
        parent, full = reference_parts(evidence.get("note_reference"))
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
    "reference_parts",
    "normalized_title",
    "main_label_matches_title",
    "note_title_matches",
    "build_note_reference_index",
    "family_by_fact_lookup",
]
