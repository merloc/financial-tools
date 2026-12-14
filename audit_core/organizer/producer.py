"""Thin ResultProducer wrapper around the fact-only DataOrganizer."""
from __future__ import annotations

from typing import Any

from audit_core.contracts.results import ProcessingContext, UnifiedResultEnvelope

from .gap_taxonomy import GapTaxonomyPolicy
from .pipeline import DataOrganizer
from .verification.strategy import build_execution_strategy, resolve_execution_profile
from observability.contracts import LogEmitter


class DataOrganizerProducer:
    """Production entry point used by the application orchestration layer."""

    def __init__(self, terminology: Any = None, *, profile: str | None = None,
                 rules_path: str | None = None,
                 gap_taxonomy_policy: GapTaxonomyPolicy | None = None):
        profile = profile or resolve_execution_profile("legacy")
        strategy = build_execution_strategy(
            profile,
            rules_path=rules_path,
            gap_taxonomy_policy=gap_taxonomy_policy,
        )
        self.organizer = DataOrganizer(
            terminology, execution_strategy=strategy,
        )

    def set_progress(self, callback) -> None:
        setter = getattr(self.organizer.execution_strategy, "set_progress", None)
        if callable(setter):
            setter(callback)

    def produce(self, context: ProcessingContext, emitter: LogEmitter | None = None) -> UnifiedResultEnvelope:
        return self.organizer.produce(context, emitter=emitter)

