"""L2: main-statement to note reference checks."""
from __future__ import annotations

from collections import Counter

from ..check_factories import (
    level_metrics,
    note_resolution_to_check,
    note_resolution_to_gap,
)
from ..models import ProducerResult, StructuralEvaluation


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
        reasons = Counter(check.resolution_status for check in checks
                          if check.conclusion == "无法核对")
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
                },
            ),
        )


__all__ = ["L2MainNoteProducer"]
