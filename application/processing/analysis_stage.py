"""Canonical analysis through the existing producer."""
from __future__ import annotations

from typing import Any, Callable
from collections import Counter

from audit_core.contracts.results import ProcessingContext, UnifiedResultEnvelope
from audit_core.extraction.methods import OCR_METHODS, UNREADABLE
from observability.contracts import LogEmitter, emit_safely


class AnalysisStage:
    def __init__(self, producer_factory: Callable) -> None:
        self.producer_factory = producer_factory

    def run(self, *, task: dict[str, Any], source: dict[str, Any], collection: Any,
            generic: Any, terminology: Any, extraction_mode: bool,
            application_version: str, previous_reviews: list[Any],
            emitter: LogEmitter | None = None) -> UnifiedResultEnvelope:
        producer = self.producer_factory(terminology)
        envelope = producer.produce(ProcessingContext(
            task_id=task["id"], source=source,
            stage="extraction" if extraction_mode else "reconciliation",
            fact_collection=collection, diagnostics=dict(generic.diagnostics),
            metadata={"application_version": application_version},
            previous_reviews=previous_reviews,
        ), emitter=emitter)
        if emitter is not None:
            try:
                self.emit_summary(source, generic, collection, envelope, emitter)
            except Exception:
                pass
        return envelope

    @staticmethod
    def emit_summary(source: dict[str, Any], generic: Any, collection: Any,
                     envelope: UnifiedResultEnvelope, emitter: LogEmitter | None) -> None:
        methods = Counter(str(page.method or "unknown") for page in generic.pages)
        conclusions = Counter(check.effective_conclusion for check in envelope.checks)
        kinds = Counter(check.kind for check in envelope.checks)
        diagnostics = envelope.diagnostics.get("organizer") or {}
        cells = list(generic.amount_cells)
        bound = sum(cell.status == "bound" for cell in cells)
        def unresolved(field: str) -> int:
            return sum(cell.status != "bound" and not getattr(cell, field, None) for cell in cells)
        emit_safely(emitter, "analysis.summary", data={
            "page_count": len(generic.pages),
            "readable_pages": len(generic.pages) - methods.get(UNREADABLE, 0),
            "ocr_pages": sum(methods.get(method, 0) for method in OCR_METHODS),
            "unreadable_pages": methods.get(UNREADABLE, 0),
            "table_count": len(generic.tables),
            "amount_cell_count": len(cells), "bound_cell_count": bound,
            "pending_count": len(collection.pending),
            "pending_cell_count": len(generic.pending_items),
            "note_pending_count": len(collection.pending) - len(generic.pending_items),
            "main_fact_count": int(collection.diagnostics.get("main_fact_count") or 0),
            "note_fact_count": len(collection.facts) - int(collection.diagnostics.get("main_fact_count") or 0),
            "fact_count": len(envelope.facts), "check_count": len(envelope.checks),
            "numeric_check_count": kinds.get("numeric_reconciliation", 0),
            "note_check_count": kinds.get("note_reconciliation", 0),
            "note_internal_check_count": int(diagnostics.get("note_internal_check_count") or 0),
            "movement_check_count": kinds.get("reasonableness", 0),
            "consistent_count": conclusions.get("一致", 0),
            "inconsistent_count": conclusions.get("不一致", 0),
            "review_count": conclusions.get("待人工复核", 0),
            "unexecutable_count": conclusions.get("无法执行", 0),
            "bound_rate": round(bound / len(cells), 6) if cells else 0.0,
            "coverage_status": str(envelope.coverage.get("status") or ""),
            "relation_gap_count": int(diagnostics.get("relation_gap_count") or 0),
            "note_link_gap_count": int(diagnostics.get("note_link_gap_count") or 0),
            "period_unbound_count": unresolved("period"),
            "scope_unbound_count": unresolved("scope"),
            "unit_unbound_count": unresolved("unit"),
            "source_conflict_count": int((generic.diagnostics.get("grid") or {}).get("source_conflict_count") or 0),
        })
