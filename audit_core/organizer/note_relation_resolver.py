"""Resolve main-statement note paths, targets and gap classifications."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import AmountFact
from audit_core.note_refs import combine_reference, parse_reference

from .fact_book import normalize_raw_label, period_key
from .gap_taxonomy import (
    GapTaxonomyPolicy,
    MULTIPLE_TARGETS,
    NOT_VERIFIABLE_AMOUNT_ONLY,
    NOTE_CELL_BINDING_INCOMPLETE,
    NOTE_HEADING_MISSING,
    NOTE_PERIOD_NOT_PROVIDED,
    NOTE_TABLE_NOT_FOUND,
    TARGET_FACT_NOT_FOUND,
    TARGET_NOT_FOUND,
    TITLE_MISMATCH,
    binding_diagnosis,
    target_fact_diagnosis,
)
from .note_pending_index import heading_exists, pending_note_details
from .note_reference_index import (
    build_note_total_index,
    has_specific_note_title,
    main_label_matches_title,
    note_specific_titles,
    reference_parts,
)
from .note_relation_models import (
    NoteComparisonResult,
    NoteGapResult,
    NoteReferenceResolution,
    NoteTargetEvidence,
    NoteTargetSelection,
    NoteTargetValidation,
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


def _raw_label(fact: AmountFact) -> str:
    return normalize_raw_label(_evidence(fact).get("raw_label"))


def _reference_values(main: AmountFact, note: AmountFact) -> tuple[str, str, str, str]:
    main_parent, main_parsed_child = parse_reference(
        _evidence(main).get("note_reference")
    )
    main_child = str(
        _evidence(main).get("note_child_reference") or main_parsed_child
    ).strip()
    note_parent, note_parsed_child = parse_reference(
        _evidence(note).get("note_reference")
    )
    note_child = str(
        _evidence(note).get("note_child_reference") or note_parsed_child
    ).strip()
    return main_parent, main_child, note_parent, note_child


def _reference_status(main_parent: str, main_child: str,
                     note_parent: str, note_child: str) -> str:
    if not main_parent or not note_parent:
        return "unknown"
    if main_parent != note_parent:
        return "conflict"
    if main_child and note_child != main_child:
        return "conflict"
    return "matched"


def _value_status(left: object, right: object) -> str:
    left_value = str(left or "").strip()
    right_value = str(right or "").strip()
    if not left_value or not right_value:
        return "unknown"
    if left_value == "unknown" or right_value == "unknown":
        return "unknown"
    return "matched" if left_value == right_value else "conflict"


def _period_status(main: AmountFact, note: AmountFact) -> str:
    left = main.period
    right = note.period
    if not left.kind or not right.kind:
        return "unknown"
    if left.kind == "unknown" or right.kind == "unknown":
        return "unknown"
    if left.kind != right.kind:
        return "conflict"
    fields = ("as_of",) if left.kind == "as_of" else ("start_date", "end_date")
    missing = False
    for name in fields:
        left_value = str(getattr(left, name) or "")
        right_value = str(getattr(right, name) or "")
        if left_value and right_value:
            if left_value != right_value:
                return "conflict"
        else:
            missing = True
    left_restatement = str(left.restatement or "unknown")
    right_restatement = str(right.restatement or "unknown")
    if (
        left_restatement != "unknown" and right_restatement != "unknown"
        and left_restatement != right_restatement
    ):
        return "conflict"
    if (left_restatement == "unknown") != (right_restatement == "unknown"):
        missing = True
    return "unknown" if missing else "matched"


_NON_PERIOD_TARGET_DIMENSIONS = (
    "note_path", "scope", "currency", "unit", "measure_role",
)


def _bound_period_value(fact: AmountFact) -> tuple[str, ...]:
    period = fact.period
    if period.kind == "as_of" and period.as_of:
        return ("as_of", str(period.as_of))
    if period.kind == "flow" and period.end_date:
        return (
            "flow", str(period.start_date or ""), str(period.end_date),
        )
    return ()


def _known_period_conflict(main: AmountFact, note: AmountFact) -> bool:
    main_value = _bound_period_value(main)
    note_value = _bound_period_value(note)
    return bool(main_value and note_value and main_value != note_value)


def _dimension_statuses(validation: NoteTargetValidation) -> dict[str, str]:
    return {
        item.dimension: item.status for item in validation.evidence
    }


def _period_lane_missing(
    main: AmountFact,
    diagnostic_rows: list[tuple[AmountFact, NoteTargetValidation]],
) -> bool:
    """Return true only when every target candidate is an explicit
    other-period fact and no same-period or unknown-period candidate exists.

    Scope/currency/unit/role differences are never re-labelled as a period
    gap.  Identity conflicts are allowed because they do not create a period
    lane; same-period identity conflicts are caught before this helper.
    """
    if not diagnostic_rows:
        return False
    for fact, validation in diagnostic_rows:
        if not _known_period_conflict(main, fact):
            return False
        statuses = _dimension_statuses(validation)
        if any(
            statuses.get(dimension) != "matched"
            for dimension in _NON_PERIOD_TARGET_DIMENSIONS
        ):
            return False
    return True


def _period_lane_missing_for_facts(
    main: AmountFact,
    facts: list[AmountFact],
) -> bool:
    relevant = [
        fact for fact in facts
        if fact.measure_role in {"note_total", "note_subtotal"}
    ] or list(facts)
    if not relevant:
        return False
    main_concept = str(main.concept_id or "").strip()
    if main_concept and main_concept not in {"unknown", "note_raw"}:
        same_concept = [
            fact for fact in relevant
            if str(fact.concept_id or "").strip() == main_concept
        ]
        if same_concept:
            relevant = same_concept
    for fact in relevant:
        if not _known_period_conflict(main, fact):
            return False
        if str(fact.scope or "unknown") != str(main.scope or "unknown"):
            return False
        if str(fact.currency or "") != str(main.currency or ""):
            return False
        if str(fact.unit or "") != str(main.unit or ""):
            return False
    return True


def _validate_note_target(
    main: AmountFact,
    note: AmountFact,
) -> NoteTargetValidation:
    """Validate one final target without consulting either amount value."""
    main_parent, main_child, note_parent, note_child = _reference_values(main, note)
    path_status = _reference_status(main_parent, main_child, note_parent, note_child)
    dimension_rows = [
        NoteTargetEvidence(
            "note_path",
            path_status,
            f"{main_parent}({main_child})" if main_child else main_parent,
            f"{note_parent}({note_child})" if note_child else note_parent,
        ),
        NoteTargetEvidence(
            "period",
            _period_status(main, note),
            period_key(main.period),
            period_key(note.period),
        ),
        NoteTargetEvidence("scope", _value_status(main.scope, note.scope),
                           str(main.scope or ""), str(note.scope or "")),
        NoteTargetEvidence("currency", _value_status(main.currency, note.currency),
                           str(main.currency or ""), str(note.currency or "")),
        NoteTargetEvidence("unit", _value_status(main.unit, note.unit),
                           str(main.unit or ""), str(note.unit or "")),
    ]
    role_status = (
        "matched" if note.measure_role in {"note_total", "note_subtotal", "note_detail"}
        else "conflict"
    )
    dimension_rows.append(NoteTargetEvidence(
        "measure_role", role_status, main.measure_role, note.measure_role,
    ))

    main_label = _raw_label(main)
    note_label = _raw_label(note)
    specific_titles = note_specific_titles(note)
    title_match = has_specific_note_title(note) and any(
        main_label_matches_title(main, title) for title in specific_titles
    )
    label_match = bool(main_label and note_label and main_label == note_label)
    main_concept = str(main.concept_id or "").strip()
    note_concept = str(note.concept_id or "").strip()
    concept_match = bool(
        main_concept and note_concept
        and main_concept not in {"unknown", "note_raw"}
        and main_concept == note_concept
    )
    if specific_titles:
        identity_status = "matched" if title_match else "conflict"
        identity_basis = "title_exact" if title_match else ""
    elif label_match:
        identity_status = "matched"
        identity_basis = "raw_label_exact"
    elif concept_match:
        identity_status = "matched"
        identity_basis = "concept_exact"
    else:
        identity_status = "unknown"
        identity_basis = ""
    dimension_rows.append(NoteTargetEvidence(
        "identity", identity_status, main_label, "|".join(specific_titles or (note_label,)),
        identity_basis,
    ))

    conflict_dimensions = [
        row.dimension for row in dimension_rows
        if row.status == "conflict" and row.dimension != "identity"
    ]
    required_dimensions = {
        "note_path", "period", "scope", "currency", "unit", "measure_role",
    }
    unmatched_dimensions = [
        row.dimension for row in dimension_rows
        if row.dimension in required_dimensions and row.status != "matched"
    ]
    missing_reasons = [f"{name}_mismatch" for name in conflict_dimensions]
    missing_reasons.extend(
        f"{name}_unbound" for name in unmatched_dimensions
        if name not in conflict_dimensions
    )
    if identity_status == "conflict":
        missing_reasons.append("note_title_mismatch")
    elif identity_status == "unknown":
        missing_reasons.append("semantic_identity_missing")
    missing_reasons = list(dict.fromkeys(missing_reasons))

    if conflict_dimensions or unmatched_dimensions:
        reason_code = TARGET_NOT_FOUND
    elif identity_status == "conflict":
        reason_code = TITLE_MISMATCH
    elif identity_status == "unknown":
        reason_code = NOT_VERIFIABLE_AMOUNT_ONLY
    else:
        reason_code = ""
    return NoteTargetValidation(
        valid=(
            not unmatched_dimensions
            and not conflict_dimensions
            and identity_status == "matched"
        ),
        reason_code=reason_code,
        identity_basis=identity_basis,
        evidence=tuple(dimension_rows),
        missing_reasons=tuple(missing_reasons),
    )


def _dedupe_facts(facts: list[AmountFact]) -> list[AmountFact]:
    return list({fact.id: fact for fact in facts}.values())


def _family_candidates(
    facts: list[AmountFact],
    family_by_fact_id: dict[str, str],
    target_families: set[str],
) -> list[AmountFact]:
    return [
        fact for fact in _dedupe_facts(facts)
        if not target_families
        or family_by_fact_id.get(fact.id, "") in target_families
    ]


def _selection_basis(
    tier: str,
    validation: NoteTargetValidation,
    main: AmountFact,
    note: AmountFact,
) -> str:
    if tier == "prebound_link":
        return tier
    main_concept = str(main.concept_id or "")
    note_concept = str(note.concept_id or "")
    concept_known = bool(main_concept and main_concept != "unknown")
    concept_match = concept_known and main_concept == note_concept
    if tier == "exact_key" and concept_match:
        return tier
    if (
        tier in {"loose_key", "parent_loose_key"}
        and validation.identity_basis == "title_exact"
        and not concept_match
    ):
        return validation.identity_basis
    if tier in {"loose_key", "parent_loose_key"} and concept_known:
        return tier
    return validation.identity_basis or tier


def _selection_from_tier(
    main: AmountFact,
    facts: list[AmountFact],
    *,
    tier: str,
) -> tuple[NoteTargetSelection | None, list[tuple[AmountFact, NoteTargetValidation]]]:
    validations = [(fact, _validate_note_target(main, fact)) for fact in facts]
    valid = [fact for fact, validation in validations if validation.valid]
    invalid = [(fact, validation) for fact, validation in validations if not validation.valid]
    if not valid:
        return None, invalid
    preferred = _preferred_role_candidates(valid)
    by_id = {fact.id: validation for fact, validation in validations}
    if len(preferred) == 1:
        fact = preferred[0]
        validation = by_id[fact.id]
        return NoteTargetSelection(
            note_fact=fact,
            candidate_facts=(fact,),
            basis=_selection_basis(tier, validation, main, fact),
            evidence=validation.evidence,
            missing_reasons=validation.missing_reasons,
        ), invalid
    return NoteTargetSelection(
        note_fact=None,
        candidate_facts=tuple(preferred),
        basis=tier,
        reason_code=MULTIPLE_TARGETS,
        evidence=by_id[preferred[0].id].evidence,
        missing_reasons=("multiple_note_candidates",),
    ), invalid


def select_note_target(
    main: AmountFact,
    reference: NoteReferenceResolution,
    exact: dict[tuple[Any, ...], list[AmountFact]],
    loose: dict[tuple[Any, ...], list[AmountFact]],
    parent_loose: dict[tuple[Any, ...], list[AmountFact]],
    linked: dict[str, AmountFact],
    family_by_fact_id: dict[str, str],
    reference_index: dict[tuple[str, str], list[AmountFact]] | None = None,
    degraded: bool = False,
) -> NoteTargetSelection:
    target_families = set(reference.note_family_ids) if reference.note_family_ids else (
        {reference.note_family} if reference.note_family else set()
    )
    invalid: list[tuple[AmountFact, NoteTargetValidation]] = []
    linked_invalid: list[tuple[AmountFact, NoteTargetValidation]] = []
    if reference_index is not None and reference.parent_reference:
        path_key = (reference.parent_reference, reference.child_reference)
        path_candidates = list(reference_index.get(path_key, ()))
        if not reference.child_reference:
            path_candidates = list(reference_index.get(
                (reference.parent_reference, ""), (),
            ))
        path_candidates = _family_candidates(
            path_candidates, family_by_fact_id, target_families,
        )
        path_scope_selection, path_scope_invalid = _selection_from_tier(
            main, path_candidates, tier="reference_path",
        )
        invalid.extend(path_scope_invalid)
        if (
            path_scope_selection is not None
            and path_scope_selection.reason_code == MULTIPLE_TARGETS
        ):
            return path_scope_selection
    linked_note = linked.get(main.id)
    if linked_note is not None:
        linked_candidates = _family_candidates(
            [linked_note], family_by_fact_id, target_families,
        )
        selection, linked_invalid = _selection_from_tier(
            main, linked_candidates, tier="prebound_link",
        )
        if selection is not None and selection.note_fact is not None:
            return selection
        if selection is not None and selection.reason_code == MULTIPLE_TARGETS:
            return selection
        linked_invalid = list(linked_invalid)
        invalid.extend(linked_invalid)

    concept_known = bool(main.concept_id and main.concept_id != "unknown")
    exact_key = (
        reference.parent_reference,
        reference.child_reference,
        str(main.scope or "unknown"),
        period_key(main.period),
        main.concept_id,
        str(main.currency or ""),
        str(main.unit or ""),
    )
    loose_key = (
        reference.parent_reference,
        reference.child_reference,
        str(main.scope or "unknown"),
        period_key(main.period),
        str(main.currency or ""),
        str(main.unit or ""),
    )
    tiers: list[tuple[str, list[AmountFact]]] = [
        ("exact_key", list(exact.get(exact_key, [])) if concept_known else []),
        ("loose_key", list(loose.get(loose_key, [])) if concept_known else []),
    ]
    if not reference.child_reference:
        parent_key = (
            reference.parent_reference,
            str(main.scope or "unknown"),
            period_key(main.period),
            main.concept_id,
            str(main.currency or ""),
            str(main.unit or ""),
        )
        tiers.append(("parent_loose_key", list(parent_loose.get(parent_key, []))))

    for tier, candidates in tiers:
        filtered = _family_candidates(
            candidates, family_by_fact_id, target_families,
        )
        selection, tier_invalid = _selection_from_tier(main, filtered, tier=tier)
        invalid.extend(tier_invalid)
        if selection is not None:
            return selection

    if reference_index is not None and reference.parent_reference:
        path_key = (
            reference.parent_reference,
            reference.child_reference,
        )
        path_candidates = [
            fact for fact in reference_index.get(path_key, ())
        ]
        if not reference.child_reference:
            path_candidates = [
                fact for fact in reference_index.get(
                    (reference.parent_reference, ""), (),
                )
            ]
        filtered = _family_candidates(
            path_candidates, family_by_fact_id, target_families,
        )
        selection, tier_invalid = _selection_from_tier(
            main, filtered, tier="reference_path",
        )
        invalid.extend(tier_invalid)
        if selection is not None:
            return selection

    diagnostic_rows = list(linked_invalid) + list(invalid)
    diagnostics = _dedupe_facts([fact for fact, _ in diagnostic_rows])
    reason_codes = {
        validation.reason_code for _, validation in diagnostic_rows
    }
    if _period_lane_missing(main, diagnostic_rows):
        reason_code = NOTE_PERIOD_NOT_PROVIDED
    elif TITLE_MISMATCH in reason_codes:
        reason_code = TITLE_MISMATCH
    elif degraded and NOT_VERIFIABLE_AMOUNT_ONLY in reason_codes:
        reason_code = NOT_VERIFIABLE_AMOUNT_ONLY
    elif degraded:
        reason_code = TARGET_NOT_FOUND
    else:
        reason_code = ""
    evidence = next(
        (validation.evidence for _, validation in diagnostic_rows
         if validation.evidence),
        (),
    )
    if reason_code == NOTE_PERIOD_NOT_PROVIDED:
        missing_reasons = next(
            (validation.missing_reasons for fact, validation in diagnostic_rows
             if _known_period_conflict(main, fact)
             and validation.missing_reasons),
            ("period_mismatch",),
        )
    else:
        missing_reasons = next(
            (validation.missing_reasons for _, validation in diagnostic_rows
             if validation.reason_code == reason_code
             and validation.missing_reasons),
            (),
        )
    return NoteTargetSelection(
        note_fact=None,
        candidate_facts=tuple(diagnostics),
        reason_code=reason_code,
        evidence=evidence,
        missing_reasons=missing_reasons,
    )


def compare_note_target(
    main: AmountFact,
    selection: NoteTargetSelection,
) -> NoteComparisonResult:
    note_fact = selection.note_fact
    if note_fact is None or not _validate_note_target(main, note_fact).valid:
        return NoteComparisonResult("not_verifiable", None)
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
    if (
        subreason == "period_mismatch"
        and _period_lane_missing_for_facts(main, family_facts)
    ):
        return NoteGapResult(
            NOTE_PERIOD_NOT_PROVIDED,
            "note_period_not_provided",
            tuple(details),
            ("note_total_missing", NOTE_PERIOD_NOT_PROVIDED, *details),
            NOTE_PERIOD_NOT_PROVIDED,
        )
    if not subreason:
        subreason = "target_dimension_mismatch"
    if not details:
        details = [subreason]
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
    degraded: bool = False,
) -> NoteGapResult:
    if comparison.status in {"passed", "failed"}:
        return NoteGapResult("", "", (), (), "")
    if reference.status == "ambiguous":
        return NoteGapResult(
            MULTIPLE_TARGETS, "multiple_note_candidates",
            ("multiple_note_candidates",), ("multiple_note_candidates",),
            "NOTE_TABLE_BOUNDARY_AMBIGUOUS",
        )
    if selection.reason_code == NOTE_PERIOD_NOT_PROVIDED:
        details = selection.missing_reasons or ("note_period_not_provided",)
        return NoteGapResult(
            NOTE_PERIOD_NOT_PROVIDED,
            "note_period_not_provided",
            details,
            tuple(dict.fromkeys((NOTE_PERIOD_NOT_PROVIDED, *details))),
            NOTE_PERIOD_NOT_PROVIDED,
        )
    if selection.reason_code == MULTIPLE_TARGETS:
        return NoteGapResult(
            MULTIPLE_TARGETS, "multiple_note_candidates",
            ("multiple_note_candidates",), ("multiple_note_candidates",),
            "MULTIPLE_TARGET_TOTALS",
        )
    if selection.reason_code == NOT_VERIFIABLE_AMOUNT_ONLY:
        details = selection.missing_reasons or ("amount_only_without_semantic_identity",)
        return NoteGapResult(
            NOT_VERIFIABLE_AMOUNT_ONLY,
            "amount_only_without_semantic_identity",
            details,
            (NOT_VERIFIABLE_AMOUNT_ONLY, *details),
            NOT_VERIFIABLE_AMOUNT_ONLY,
        )
    if selection.reason_code == TITLE_MISMATCH:
        details = selection.missing_reasons or ("note_title_mismatch",)
        return NoteGapResult(
            TITLE_MISMATCH, "note_title_mismatch",
            details, tuple(dict.fromkeys(("note_title_mismatch", *details))),
            TITLE_MISMATCH,
        )
    if selection.reason_code == TARGET_NOT_FOUND:
        details = selection.missing_reasons or ("target_not_found",)
        return NoteGapResult(
            TARGET_NOT_FOUND, "target_not_found",
            details, tuple(dict.fromkeys((TARGET_NOT_FOUND, *details))),
            TARGET_NOT_FOUND,
        )
    if len(selection.candidate_facts) > 1:
        return NoteGapResult(
            MULTIPLE_TARGETS, "multiple_note_candidates",
            ("multiple_note_candidates",), ("multiple_note_candidates",),
            "MULTIPLE_TARGET_TOTALS",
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
    exact, loose, parent_loose, linked, reference_index = build_note_total_index(
        note_facts
    )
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
            reference_index=reference_index,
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
