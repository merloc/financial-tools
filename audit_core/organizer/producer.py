"""Thin ResultProducer wrapper around the fact-only DataOrganizer."""
from __future__ import annotations

from typing import Any

from audit_core.contracts.results import ProcessingContext, UnifiedResultEnvelope

from .pipeline import DataOrganizer
from observability.contracts import LogEmitter


class DataOrganizerProducer:
    """Production entry point used by the application orchestration layer."""

    def __init__(self, terminology: Any = None, *, rules_path: str | None = None):
        self.organizer = DataOrganizer(terminology, rules_path=rules_path)

    def produce(self, context: ProcessingContext, emitter: LogEmitter | None = None) -> UnifiedResultEnvelope:
        return self.organizer.produce(context, emitter=emitter)

