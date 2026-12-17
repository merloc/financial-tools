"""L2: main-statement to note reference checks."""
from __future__ import annotations

from collections import Counter

from audit_core.facts import AmountFact

from ...gap_taxonomy import (
    MULTIPLE_TARGETS,
    NOTE_PERIOD_NOT_PROVIDED,
    TITLE_MISMATCH,
)

from ..check_factories import (
    level_metrics,
    note_resolution_to_check,
    note_resolution_to_gap,
)
from ..models import ProducerResult, StructuralEvaluation


def _has_note_reference(fact: AmountFact) -> bool:
    evidence = dict(fact.evidence or {})
    return bool(
        str(evidence.get("note_reference") or "").strip()
        or str(evidence.get("row_note_reference") or "").strip()
    )


class L2MainNoteProducer:
    level = "L2"

    def produce(self, evaluation: StructuralEvaluation) -> ProducerResult:
        source_id = evaluation.source_id
        source_name = evaluation.source_name
        checks = [
            note_resolution_to_check(
                resolution, source_id=source_id, source_name=source_name,
            )
            for resolution in evaluation.note_resolutions
        ]
        gaps = [
            gap
            for resolution in evaluation.note_resolutions
            if (gap := note_resolution_to_gap(resolution)) is not None
        ]
        reasons = Counter(
            check.resolution_status
            for check in checks
            if check.conclusion in {"无法核对", "源文未披露"}
        )
        bases = Counter(
            resolution.match_basis
            for resolution in evaluation.note_resolutions
            if resolution.match_basis
        )
        matched = sum(
            resolution.comparison.status in {"passed", "failed"}
            and resolution.selection.note_fact is not None
            for resolution in evaluation.note_resolutions
        )
        resolutions = list(evaluation.note_resolutions)
        note_facts = list(evaluation.note_facts)
        referenced_note_facts = sum(
            1 for fact in note_facts if _has_note_reference(fact)
        )
        candidate_count = sum(
            bool(resolution.selection.candidate_facts)
            for resolution in resolutions
        )
        unique_target_count = sum(
            resolution.selection.note_fact is not None
            for resolution in resolutions
        )
        gap_reasons = Counter(
            str(getattr(resolution.gap, "reason", "") or "")
            for resolution in resolutions
        )
        return ProducerResult(
            level="L2",
            checks=checks,
            gaps=gaps,
            metrics=level_metrics(
                checks,
                len(evaluation.note_resolutions),
                extra={
                    "reference_needs": len(evaluation.note_resolutions),
                    "matched": matched,
                    "match_basis": dict(bases),
                    "gaps_by_reason": dict(reasons),
                    "main_note_ref_count": len({
                        resolution.note_reference
                        for resolution in resolutions
                        if resolution.note_reference
                    }),
                    "note_fact_ref_coverage": (
                        referenced_note_facts / len(note_facts)
                        if note_facts else 0.0
                    ),
                    "note_ref_missing_count": sum(
                        resolution.reference.status == "missing"
                        and not resolution.selection.candidate_facts
                        for resolution in resolutions
                    ),
                    "note_target_candidate_count": candidate_count,
                    "period_lane_missing_count": gap_reasons.get(
                        NOTE_PERIOD_NOT_PROVIDED, 0,
                    ),
                    "title_identity_conflict_count": gap_reasons.get(
                        TITLE_MISMATCH, 0,
                    ),
                    "multiple_target_count": gap_reasons.get(
                        MULTIPLE_TARGETS, 0,
                    ),
                    "unique_target_resolution_rate": (
                        unique_target_count / candidate_count
                        if candidate_count else 0.0
                    ),
                },
            ),
        )


__all__ = ["L2MainNoteProducer"]
