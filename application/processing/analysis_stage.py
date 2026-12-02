"""Canonical analysis through the existing producer."""
from __future__ import annotations

from typing import Any, Callable

from audit_core.contracts.results import ProcessingContext, UnifiedResultEnvelope


class AnalysisStage:
    def __init__(self, producer_factory: Callable) -> None:
        self.producer_factory = producer_factory

    def run(self, *, task: dict[str, Any], source: dict[str, Any], collection: Any,
            generic: Any, terminology: Any, extraction_mode: bool,
            application_version: str, previous_reviews: list[Any]) -> UnifiedResultEnvelope:
        producer = self.producer_factory(terminology)
        return producer.produce(ProcessingContext(
            task_id=task["id"], source=source,
            stage="extraction" if extraction_mode else "reconciliation",
            fact_collection=collection, diagnostics=dict(generic.diagnostics),
            metadata={"application_version": application_version},
            previous_reviews=previous_reviews,
        ))
