"""L3: note-table internal total checks."""
from __future__ import annotations

from collections import Counter

from ..check_factories import (
    level_metrics,
    structural_total_to_check,
    structural_total_to_gap,
)
from ..models import ProducerResult, StructuralEvaluation


class L3NoteTotalProducer:
    level = "L3"

    def produce(self, evaluation: StructuralEvaluation) -> ProducerResult:
        source_id = evaluation.source_id
        source_name = evaluation.source_name
        checks = [
            structural_total_to_check(
                row,
                level="L3",
                category="附注内部勾稽",
                source_id=source_id,
                source_name=source_name,
            )
            for row in evaluation.note_total_checks
        ]
        gaps = [
            structural_total_to_gap(row, level="L3")
            for row in evaluation.note_total_checks
            if row.status == "not_verifiable"
        ]
        sources = Counter(row.component_source for row in evaluation.note_total_checks)
        reasons = Counter(
            reason
            for row in evaluation.note_total_checks
            for reason in row.missing_reasons
        )
        return ProducerResult(
            level="L3",
            checks=checks,
            gaps=gaps,
            metrics=level_metrics(
                checks,
                len(evaluation.note_total_checks),
                extra={
                    "component_sources": dict(sources),
                    "gaps_by_reason": dict(reasons),
                    "single_component_not_applicable": (
                        evaluation.note_single_component_count
                    ),
                },
            ),
        )


__all__ = ["L3NoteTotalProducer"]
