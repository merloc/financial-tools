"""Resolve main-statement note paths, targets and gap classifications."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import AmountFact
from audit_core.note_refs import combine_reference, parse_reference

from .fact_book import period_key
from .gap_taxonomy import (
    GapTaxonomyPolicy,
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
from .note_reference_index import (
    build_note_total_index,
    main_label_matches_title,
    note_title_matches,
    reference_parts,
)
from .note_relation_models import (
    NoteComparisonResult,
    NoteGapResult,
    NoteReferenceResolution,
    NoteTargetSelection,
)
from .note_relation_rows import build_check_row, build_usage_row
from .table_relation_common import (
    DEFAULT_TOLERANCE,
    fact_evidence as _evidence,
)


def resolve_note_reference(
    main: AmountFact,
    references: dict[str, set[str]],
    family_titles: dict[str, set[str]],
) -> NoteReferenceResolution:
    evidence = _evidence(main)
    note_reference = str(evidence.get("note_reference") or "").strip()
    parent_reference, full_reference = reference_parts(note_reference)
    _, parsed_child = parse_reference(note_reference)
    child_reference = str(
        evidence.get("note_child_reference") or parsed_child
    ).strip()
    if parent_reference and child_reference:
        full_reference = combine_reference(parent_reference, child_reference)
    if child_reference:
        referenced_families = set(references.get(full_reference, set()))
    else:
        referenced_families = set(references.get(parent_reference, set()))

    note_family = ""
    note_family_ids: list[str] = []
    status = "missing"
    basis = ""
    if len(referenced_families) == 1:
        note_family = next(iter(referenced_families))
        note_family_ids = [note_family]
        status = "resolved"
        basis = "note_path_unique" if child_reference else "parent_number_unique"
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
            status = "resolved"
            basis = (
                "note_path_and_title"
                if child_reference else "parent_number_and_title"
            )
        else:
            note_family_ids = sorted(referenced_families)
            status = "ambiguous"
            basis = (
                "note_path_multiple"
                if child_reference else "parent_number_multiple"
            )
    return NoteReferenceResolution(
        parent_reference=parent_reference,
        full_reference=full_reference,
        child_reference=child_reference,
        note_family=note_family,
        note_family_ids=tuple(note_family_ids),
        status=status,
        basis=basis,
    )

def _preferred_role_candidates(
    facts: list[AmountFact],
) -> list[AmountFact]:
    for role in ("note_total", "note_subtotal", "note_detail"):
        candidates = [fact for fact in facts if fact.measure_role == role]
        if candidates:
            return candidates
    return facts


def _select_unlinked_target(
    main: AmountFact,
    reference: NoteReferenceResolution,
    exact: dict[tuple[Any, ...], list[AmountFact]],
    loose: dict[tuple[Any, ...], list[AmountFact]],
    parent_loose: dict[tuple[Any, ...], list[AmountFact]],
    family_by_fact_id: dict[str, str],
    target_families: set[str],
) -> NoteTargetSelection:
    candidate_facts: list[AmountFact] = []
    note_fact: AmountFact | None = None
    basis = ""
    exact_key = (
        reference.parent_reference,
        reference.child_reference,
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
    candidate_facts = _preferred_role_candidates(candidate_facts)
    if len(candidate_facts) == 1:
        note_fact = candidate_facts[0]
        basis = "exact_key"
    else:
        loose_key = (
            reference.parent_reference,
            reference.child_reference,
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
        loose_candidates = _preferred_role_candidates(loose_candidates)
        if loose_candidates:
            candidate_facts = loose_candidates
            if len(loose_candidates) == 1:
                note_fact = loose_candidates[0]
                basis = "loose_key"
    if not candidate_facts and not reference.child_reference:
        parent_key = (
            reference.parent_reference,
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
        candidate_facts = _preferred_role_candidates(candidate_facts)
        if len(candidate_facts) == 1:
            note_fact = candidate_facts[0]
            basis = "parent_loose_key"
    return NoteTargetSelection(
        candidate_facts=tuple(candidate_facts),
        note_fact=note_fact,
        basis=basis,
    )


def select_note_target(
    main: AmountFact,
    reference: NoteReferenceResolution,
    exact: dict[tuple[Any, ...], list[AmountFact]],
    loose: dict[tuple[Any, ...], list[AmountFact]],
    parent_loose: dict[tuple[Any, ...], list[AmountFact]],
    linked: dict[str, AmountFact],
    family_by_fact_id: dict[str, str],
) -> NoteTargetSelection:
    linked_note = linked.get(main.id)
    target_families = set(reference.note_family_ids) if reference.note_family_ids else (
        {reference.note_family} if reference.note_family else set()
    )
    if linked_note is not None and (
        not target_families
        or family_by_fact_id.get(linked_note.id, "") in target_families
    ):
        return NoteTargetSelection(
            note_fact=linked_note,
            candidate_facts=(linked_note,),
            basis="prebound_link",
        )
    return _select_unlinked_target(
        main, reference, exact, loose, parent_loose,
        family_by_fact_id, target_families,
    )

def compare_note_target(
    main: AmountFact,
    selection: NoteTargetSelection,
) -> NoteComparisonResult:
    if selection.note_fact is None or not note_title_matches(main, selection.note_fact):
        return NoteComparisonResult("not_verifiable", None)
    note_fact = selection.note_fact
    multiplier = Decimal("1")
    for link in _evidence(note_fact).get("note_links") or []:
        if str(link.get("main_fact_id") or "") == main.id:
            multiplier = Decimal(str(link.get("source_multiplier") or "1"))
            break
    difference = note_fact.value * multiplier - main.value
    status = "passed" if abs(difference) <= DEFAULT_TOLERANCE else "failed"
    return NoteComparisonResult(status, difference)

def _binding_gap(subreason: str, details: list[str]) -> NoteGapResult:
    resolved_details = tuple(details)
    return NoteGapResult(
        NOTE_CELL_BINDING_INCOMPLETE, subreason, resolved_details,
        ("note_total_missing", "note_cell_binding_incomplete", *resolved_details),
        "NOTE_TABLE_NOT_RECOVERED",
    )


def _resolved_reference_gap(
    main: AmountFact,
    family_facts: list[AmountFact],
    binding_subreason: str,
    binding_details: list[str],
    gap_taxonomy_policy: GapTaxonomyPolicy | None,
) -> NoteGapResult:
    if not family_facts and binding_subreason:
        return _binding_gap(binding_subreason, binding_details)
    if not family_facts:
        return NoteGapResult(
            NOTE_TABLE_NOT_FOUND, "table_has_no_facts",
            ("note_table_not_found",),
            ("note_total_missing", "note_table_not_found"),
            "NOTE_TABLE_NOT_RECOVERED",
        )
    subreason, details = target_fact_diagnosis(
        main, family_facts, policy=gap_taxonomy_policy,
    )
    return NoteGapResult(
        TARGET_FACT_NOT_FOUND, subreason, tuple(details),
        ("note_total_missing", subreason, *details),
        "TARGET_TOTAL_MISSING",
    )


def _missing_reference_gap(
    main: AmountFact,
    reference: NoteReferenceResolution,
    heading_references: set[tuple[str, str]],
    binding_subreason: str,
    binding_details: list[str],
) -> NoteGapResult:
    if heading_exists(
        heading_references,
        str(main.scope or "unknown"),
        reference.full_reference,
        reference.parent_reference,
    ):
        if binding_subreason:
            return _binding_gap(binding_subreason, binding_details)
        return NoteGapResult(
            NOTE_TABLE_NOT_FOUND, "note_table_not_found",
            ("note_table_not_found",),
            ("note_total_missing", "note_table_not_found"),
            "NOTE_TABLE_NOT_RECOVERED",
        )
    return NoteGapResult(
        NOTE_HEADING_MISSING, "heading_not_found",
        ("note_heading_missing",),
        ("note_total_missing", "note_heading_missing"),
        NOTE_HEADING_MISSING,
    )


def diagnose_note_gap(
    main: AmountFact,
    reference: NoteReferenceResolution,
    selection: NoteTargetSelection,
    comparison: NoteComparisonResult,
    facts_by_family: dict[str, list[AmountFact]],
    heading_references: set[tuple[str, str]],
    pending_by_reference: dict[tuple[str, str, str], list[dict[str, Any]]],
    *,
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
) -> NoteGapResult:
    if comparison.status in {"passed", "failed"}:
        return NoteGapResult("", "", (), (), "")
    if reference.status == "ambiguous":
        return NoteGapResult(
            MULTIPLE_TARGETS, "multiple_note_candidates",
            ("multiple_note_candidates",), ("multiple_note_candidates",),
            "NOTE_TABLE_BOUNDARY_AMBIGUOUS",
        )
    if len(selection.candidate_facts) > 1:
        return NoteGapResult(
            MULTIPLE_TARGETS, "multiple_note_candidates",
            ("multiple_note_candidates",), ("multiple_note_candidates",),
            "MULTIPLE_TARGET_TOTALS",
        )
    if selection.candidate_facts:
        return NoteGapResult(
            TITLE_MISMATCH, "note_title_mismatch",
            ("note_title_mismatch",), ("note_title_mismatch",),
            TITLE_MISMATCH,
        )

    pending_items = pending_note_details(
        pending_by_reference,
        str(main.scope or "unknown"),
        reference.parent_reference,
        reference.child_reference,
    )
    pending_reasons = [
        str(reason)
        for item in pending_items
        for reason in (item.get("reasons") or [])
        if reason
    ]
    binding_subreason, binding_details = binding_diagnosis(
        pending_reasons, policy=gap_taxonomy_policy,
    )
    family_facts = list(facts_by_family.get(reference.note_family, []))
    if reference.status == "resolved":
        return _resolved_reference_gap(
            main, family_facts, binding_subreason, binding_details,
            gap_taxonomy_policy,
        )
    return _missing_reference_gap(
        main, reference, heading_references,
        binding_subreason, binding_details,
    )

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
    *,
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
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
        reference = resolve_note_reference(main, references, family_titles)
        selection = select_note_target(
            main, reference, exact, loose, parent_loose, linked, family_by_fact_id,
        )
        comparison = compare_note_target(main, selection)
        gap = diagnose_note_gap(
            main, reference, selection, comparison, facts_by_family,
            heading_references, pending_by_reference,
            gap_taxonomy_policy=gap_taxonomy_policy,
        )
        note_family = reference.note_family or (
            family_by_fact_id.get(selection.note_fact.id, "")
            if selection.note_fact is not None else ""
        )
        usage.append(build_usage_row(
            main, note_reference, reference, selection, comparison, gap,
            main_family, note_family, families, family_titles,
        ))
        if comparison.status in {"passed", "failed"} and selection.note_fact is not None:
            checks.append(build_check_row(
                main, note_reference, reference, selection, comparison, gap,
                main_family, note_family,
            ))
    return usage, checks

__all__ = [
    "build_main_note_rows",
    "compare_note_target",
    "diagnose_note_gap",
    "resolve_note_reference",
    "select_note_target",
]
