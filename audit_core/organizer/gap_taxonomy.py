"""Stage-aware reconciliation gap taxonomy.

The top-level reason identifies where the pipeline failed. The subreason
retains the actionable cell or target-key diagnosis. Legacy reasons are kept
outside this module so historical artifacts remain comparable.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from audit_core.facts import AmountFact


NOTE_HEADING_MISSING = "NOTE_HEADING_MISSING"
NOTE_TABLE_NOT_FOUND = "NOTE_TABLE_NOT_FOUND"
NOTE_CELL_BINDING_INCOMPLETE = "NOTE_CELL_BINDING_INCOMPLETE"
NOTE_PERIOD_NOT_PROVIDED = "NOTE_PERIOD_NOT_PROVIDED"
TARGET_FACT_NOT_FOUND = "TARGET_FACT_NOT_FOUND"
MULTIPLE_TARGETS = "MULTIPLE_TARGETS"
TITLE_MISMATCH = "TITLE_MISMATCH"
TARGET_NOT_FOUND = "TARGET_NOT_FOUND"
NOT_VERIFIABLE_AMOUNT_ONLY = "NOT_VERIFIABLE_AMOUNT_ONLY"
INTERNAL_COMPONENT_MISSING = "INTERNAL_COMPONENT_MISSING"
FORMULA_NOT_DECLARED = "FORMULA_NOT_DECLARED"
REFERENCE_NOT_APPLICABLE = "REFERENCE_NOT_APPLICABLE"
SOURCE_NOT_DISCLOSED = "SOURCE_NOT_DISCLOSED"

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
    "restatement_mismatch",
    "period_mismatch",
)

INTERNAL_SUBREASONS = (
    "component_missing",
    "formula_not_declared",
)


def _default_aliases() -> Mapping[str, str]:
    return MappingProxyType(dict(CELL_BINDING_REASON_ALIASES))


@dataclass(frozen=True)
class GapTaxonomyPolicy:
    taxonomy_version: str = "2026.12.09"
    cell_binding_subreason_priority: tuple[str, ...] = CELL_BINDING_SUBREASONS
    cell_binding_reason_aliases: Mapping[str, str] = field(
        default_factory=_default_aliases,
    )
    target_fact_subreason_priority: tuple[str, ...] = TARGET_FACT_SUBREASONS
    internal_subreason_priority: tuple[str, ...] = INTERNAL_SUBREASONS
    sha256: str = ""
    source_path: str = ""


DEFAULT_GAP_TAXONOMY_POLICY = GapTaxonomyPolicy()


def _unique(values: Iterable[Any]) -> list[str]:
    return list(dict.fromkeys(
        str(value) for value in values if str(value or "").strip()
    ))


def _select_subreason(
    candidates: Mapping[str, list[str]],
    priority: tuple[str, ...],
) -> tuple[str, list[str]]:
    for subreason in priority:
        details = candidates.get(subreason)
        if details is not None:
            return subreason, details
    return "", []


def binding_diagnosis(
    reasons: Iterable[Any],
    *,
    policy: GapTaxonomyPolicy | None = None,
) -> tuple[str, list[str]]:
    """Return the first actionable note-cell binding subreason."""
    active = policy or DEFAULT_GAP_TAXONOMY_POLICY
    details = _unique(reasons)
    normalized = {
        active.cell_binding_reason_aliases.get(reason, reason)
        for reason in details
    }
    candidates = {
        subreason: details
        for subreason in active.cell_binding_subreason_priority
        if subreason in normalized
    }
    return _select_subreason(candidates, active.cell_binding_subreason_priority)


def _period_without_restatement(fact: AmountFact) -> tuple[str, str, str, str]:
    period = fact.period
    return (
        str(period.kind or ""),
        str(period.as_of or ""),
        str(period.start_date or ""),
        str(period.end_date or ""),
    )


def _target_context_matches(main: AmountFact, note: AmountFact) -> bool:
    return (
        str(note.scope or "unknown") == str(main.scope or "unknown")
        and str(note.currency or "") == str(main.currency or "")
        and str(note.unit or "") == str(main.unit or "")
    )


def _target_period_matches(main: AmountFact, note: AmountFact) -> bool:
    """Compare only the bound period value, never restatement."""
    return (
        _period_without_restatement(note)
        == _period_without_restatement(main)
    )


def _target_diagnosis_candidates(
    main: AmountFact,
    target_facts: Iterable[AmountFact],
) -> dict[str, list[str]]:
    totals = [
        fact for fact in target_facts
        if fact.measure_role in {"note_total", "note_subtotal"}
    ]
    if not totals:
        return {"no_total": ["note_total_missing"]}

    same_concept = [
        fact for fact in totals
        if str(fact.concept_id or "") == str(main.concept_id or "")
    ]
    if not same_concept:
        return {"concept_mismatch": [
            "target_concept_mismatch",
            *[
                f"target_concept:{fact.concept_id}"
                for fact in totals[:5]
                if fact.concept_id
            ],
        ]}

    candidates: dict[str, list[str]] = {}
    # Scope/currency/unit are target-dimension failures in their own right.
    # They must not be reported as a missing period lane.
    same_context = [
        fact for fact in same_concept
        if _target_context_matches(main, fact)
    ]
    if not same_context:
        return {}

    same_period = [
        fact for fact in same_context
        if _target_period_matches(main, fact)
    ]
    if same_period:
        candidates["restatement_mismatch"] = [
            "target_restatement_mismatch",
            *[
                f"target_restatement:{fact.period.restatement}"
                for fact in same_period[:5]
                if fact.period.restatement
            ],
        ]
    period_mismatches = [
        fact for fact in same_context
        if not _target_period_matches(main, fact)
    ]
    if period_mismatches:
        candidates["period_mismatch"] = [
            "target_period_mismatch",
            *[
                f"target_period:{fact.period.kind}:{fact.period.as_of}:"
                f"{fact.period.start_date}:{fact.period.end_date}"
                for fact in period_mismatches[:5]
            ],
        ]
    return candidates


def target_fact_diagnosis(
    main: AmountFact,
    target_facts: Iterable[AmountFact],
    *,
    policy: GapTaxonomyPolicy | None = None,
) -> tuple[str, list[str]]:
    """Classify why a resolved note path has no selectable target fact."""
    active = policy or DEFAULT_GAP_TAXONOMY_POLICY
    candidates = _target_diagnosis_candidates(main, target_facts)
    return _select_subreason(candidates, active.target_fact_subreason_priority)


def internal_gap_diagnosis(
    reasons: Iterable[Any],
    *,
    policy: GapTaxonomyPolicy | None = None,
) -> tuple[str, str, list[str]]:
    """Map internal table-check reasons to the shared top-level taxonomy."""
    active = policy or DEFAULT_GAP_TAXONOMY_POLICY
    details = _unique(reasons)
    counts = Counter(details)
    candidates: dict[str, tuple[str, list[str]]] = {}
    if counts["component_missing"] or counts["component_mapping_missing"]:
        candidates["component_missing"] = (
            INTERNAL_COMPONENT_MISSING, "component_missing",
        )
    if counts["formula_not_declared"]:
        candidates["formula_not_declared"] = (
            FORMULA_NOT_DECLARED, "formula_not_declared",
        )
    for subreason in active.internal_subreason_priority:
        candidate = candidates.get(subreason)
        if candidate is not None:
            return candidate[0], candidate[1], details
    return "", "", details


__all__ = [
    "CELL_BINDING_REASON_ALIASES",
    "CELL_BINDING_SUBREASONS",
    "DEFAULT_GAP_TAXONOMY_POLICY",
    "FORMULA_NOT_DECLARED",
    "GapTaxonomyPolicy",
    "INTERNAL_COMPONENT_MISSING",
    "INTERNAL_SUBREASONS",
    "MULTIPLE_TARGETS",
    "NOTE_CELL_BINDING_INCOMPLETE",
    "NOTE_HEADING_MISSING",
    "NOTE_PERIOD_NOT_PROVIDED",
    "NOTE_TABLE_NOT_FOUND",
    "REFERENCE_NOT_APPLICABLE",
    "SOURCE_NOT_DISCLOSED",
    "TARGET_FACT_NOT_FOUND",
    "TARGET_FACT_SUBREASONS",
    "TITLE_MISMATCH",
    "TARGET_NOT_FOUND",
    "NOT_VERIFIABLE_AMOUNT_ONLY",
    "binding_diagnosis",
    "internal_gap_diagnosis",
    "target_fact_diagnosis",
]
