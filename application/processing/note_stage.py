"""Note-fact production and FactCollection assembly."""
from __future__ import annotations

from time import perf_counter
from typing import Any, Callable

from audit_core.facts import FactCollection
from .extraction_stage import ExtractionOutput


class FactAssemblyStage:
    def __init__(self, note_fact_producer: Callable) -> None:
        self.note_fact_producer = note_fact_producer

    def run(self, *, source: dict[str, Any], extracted: ExtractionOutput,
            extraction_mode: bool, terminology: Any, note_rules: Any,
            presentation_rules: Any, timings: dict[str, float], progress: Callable) -> FactCollection:
        generic = extracted.generic
        main_facts = [fact for fact in generic.facts
                      if str(fact.evidence.get("statement_type") or "") not in {"附注"}]
        note_facts: list[Any] = []
        note_fact_diagnostics: dict[str, Any] = {}
        if not extraction_mode:
            started = perf_counter()
            note_facts, note_fact_diagnostics = self.note_fact_producer(
                pages=extracted.pages, source=source, meta=extracted.meta,
                terminology=terminology, main_facts=main_facts,
                note_rules=note_rules, presentation_rules=presentation_rules)
            timings["note_fact_production_seconds"] = round(perf_counter() - started, 3)
            source["diagnostics"]["note_fact_producer"] = note_fact_diagnostics
            progress(88, "note_facts", "附注事实生产完成", force=True)
        note_pending = list(note_fact_diagnostics.get("pending_items") or [])
        return FactCollection(
            facts=[*main_facts, *note_facts],
            pending=[*generic.pending_items, *note_pending],
            diagnostics={**dict(generic.diagnostics), "main_fact_count": len(main_facts),
                         "note_pending_count": len(note_pending),
                         "note_fact_producer": note_fact_diagnostics},
        )
