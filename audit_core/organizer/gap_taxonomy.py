"""Stage-aware reconciliation gap taxonomy.

The top-level reason identifies where the pipeline failed. The subreason
retains the actionable cell or target-key diagnosis. Legacy reasons are kept
outside this module so historical artifacts remain comparable.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from audit_core.facts import AmountFact


NOTE_HEADING_MISSING = "NOTE_HEADING_MISSING"
NOTE_TABLE_NOT_FOUND = "NOTE_TABLE_NOT_FOUND"
NOTE_CELL_BINDING_INCOMPLETE = "NOTE_CELL_BINDING_INCOMPLETE"
TARGET_FACT_NOT_FOUND = "TARGET_FACT_NOT_FOUND"
MULTIPLE_TARGETS = "MULTIPLE_TARGETS"
TITLE_MISMATCH = "TITLE_MISMATCH"
INTERNAL_COMPONENT_MISSING = "INTERNAL_COMPONENT_MISSING"
FORMULA_NOT_DECLARED = "FORMULA_NOT_DECLARED"

CELL_BINDING_SUBREASONS = (
    "period_unbound",
    "scope_unbound",
    "currency_unbound",
    "unit_unbound",
    "invalid_amount",
    "concept_ambiguous",
)

CELL_BINDING_REASON_ALIASES = {
    "concept_candidate_review": "concept_ambiguous",
    "concept_unknown": "concept_ambiguous",
    "statement_title_unbound": "concept_ambiguous",
    "coordinate_unbound": "invalid_amount",
    "column_alignment_uncertain": "invalid_amount",
    "low_confidence": "invalid_amount",
    "source_conflict": "invalid_amount",
}

TARGET_FACT_SUBREASONS = (
    "no_total",
    "concept_mismatch",
    "period_mismatch",
    "restatement_mismatch",
)


def _unique(values: Iterable[Any]) -> list[str]:
    return list(dict.fromkeys(
        str(value) for value in values if str(value or "").strip()
    ))


def binding_diagnosis(reasons: Iterable[Any]) -> tuple[str, list[str]]:
    """Return the first actionable note-cell binding subreason."""
    details = _unique(reasons)
    normalized = {
        CELL_BINDING_REASON_ALIASES.get(reason, reason)
        for reason in details
    }
    for subreason in CELL_BINDING_SUBREASONS:
        if subreason in normalized:
            return subreason, details
    return "", details


def _period_without_restatement(fact: AmountFact) -> tuple[str, str, str, str]:
    period = fact.period
    return (
        str(period.kind or ""),
        str(period.as_of or ""),
        str(period.start_date or ""),
        str(period.end_date or ""),
    )


def _target_key_matches(main: AmountFact, note: AmountFact) -> bool:
    return (
        str(note.scope or "unknown") == str(main.scope or "unknown")
        and str(note.currency or "") == str(main.currency or "")
        and str(note.unit or "") == str(main.unit or "")
        and _period_without_restatement(note)
        == _period_without_restatement(main)
    )


def target_fact_diagnosis(
    main: AmountFact,
    target_facts: Iterable[AmountFact],
) -> tuple[str, list[str]]:
    """Classify why a resolved note path has no selectable target fact."""
    totals = [
        fact for fact in target_facts
        if fact.measure_role in {"note_total", "note_subtotal"}
    ]
    if not totals:
        return "no_total", ["note_total_missing"]

    same_concept = [
        fact for fact in totals
        if str(fact.concept_id or "") == str(main.concept_id or "")
    ]
    if not same_concept:
        return "concept_mismatch", [
            "target_concept_mismatch",
            *[
                f"target_concept:{fact.concept_id}"
                for fact in totals[:5]
                if fact.concept_id
            ],
        ]

    relaxed_matches = [
        fact for fact in same_concept
        if _target_key_matches(main, fact)
    ]
    if relaxed_matches:
        return "restatement_mismatch", [
            "target_restatement_mismatch",
            *[
                f"target_restatement:{fact.period.restatement}"
                for fact in relaxed_matches[:5]
                if fact.period.restatement
            ],
        ]
    return "period_mismatch", [
        "target_period_mismatch",
        *[
            f"target_period:{fact.period.kind}:{fact.period.as_of}:"
            f"{fact.period.start_date}:{fact.period.end_date}"
            for fact in same_concept[:5]
        ],
    ]


def internal_gap_diagnosis(reasons: Iterable[Any]) -> tuple[str, str, list[str]]:
    """Map internal table-check reasons to the shared top-level taxonomy."""
    details = _unique(reasons)
    counts = Counter(details)
    if counts["component_missing"] or counts["component_mapping_missing"]:
        return INTERNAL_COMPONENT_MISSING, "component_missing", details
    if counts["formula_not_declared"]:
        return FORMULA_NOT_DECLARED, "formula_not_declared", details
    return "", "", details


__all__ = [
    "CELL_BINDING_SUBREASONS",
    "FORMULA_NOT_DECLARED",
    "INTERNAL_COMPONENT_MISSING",
    "MULTIPLE_TARGETS",
    "NOTE_CELL_BINDING_INCOMPLETE",
    "NOTE_HEADING_MISSING",
    "NOTE_TABLE_NOT_FOUND",
    "TARGET_FACT_NOT_FOUND",
    "TARGET_FACT_SUBREASONS",
    "TITLE_MISMATCH",
    "binding_diagnosis",
    "internal_gap_diagnosis",
    "target_fact_diagnosis",
]
