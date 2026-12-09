"""Resolve main-statement note paths and select target note facts."""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import AmountFact
from audit_core.note_refs import combine_reference, parse_reference

from .fact_book import period_key
from .gap_taxonomy import (
    MULTIPLE_TARGETS,
    NOTE_CELL_BINDING_INCOMPLETE,
    NOTE_HEADING_MISSING,
    NOTE_TABLE_NOT_FOUND,
    TARGET_FACT_NOT_FOUND,
    TITLE_MISMATCH,
    binding_diagnosis,
    target_fact_diagnosis,
)
from .note_pending_index import heading_exists, pending_note_details
from .table_family_index import fact_family_key as _family_key, family_key_from_table as _family_key_from_table
from .table_relation_common import (
    DEFAULT_TOLERANCE,
    fact_column_index as _column_index,
    compact as _compact,
    decimal_text as _decimal_text,
    fact_evidence as _evidence,
    fact_period_label as _period_label,
    fact_row_index as _row_index,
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
    table_id = _table_id(fact)
    for family_id, family in families.items():
        if table_id and table_id in family.table_ids:
            return family_id
    key = _family_key(fact)
    family_id = _stable_id("TF", key)
    return family_id if family_id in families else ""

def build_main_note_rows(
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
    exact, loose, parent_loose, linked = build_note_total_index(note_facts)
    usage: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    for main in main_facts:
        evidence = _evidence(main)
        note_reference = str(evidence.get("note_reference") or "").strip()
        if not note_reference:
            continue
        main_family = family_by_fact_id.get(main.id, "")
        parent_reference, full_reference = reference_parts(note_reference)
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
                    main_label_matches_title(main, title)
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
        if note_fact is not None and note_title_matches(main, note_fact):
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
            pending_items = pending_note_details(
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
            elif heading_exists(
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


__all__ = [
    "build_note_total_index",
    "normalized_note_title",
    "reference_parts",
    "normalized_title",
    "main_label_matches_title",
    "note_title_matches",
    "build_note_reference_index",
    "family_by_fact_lookup",
    "build_main_note_rows",
]
