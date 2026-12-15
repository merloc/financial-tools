"""Note-fact production and FactCollection assembly."""
from __future__ import annotations

from pathlib import Path
from time import perf_counter
from typing import Any, Callable

from audit_core.extraction.evidence import summarize_evidence, summarize_pending_reasons
from audit_core.extraction.note_refinement import refine_note_ocr_pages
from audit_core.contracts.structure import DocumentStructure
from audit_core.extractor.note_locator import NotePageDiscovery, resolve_note_pages
from audit_core.facts import FactCollection
from .extraction_stage import ExtractionOutput


def _attach_range_diagnostic(
    diagnostics: dict[str, Any],
    discovery: NotePageDiscovery,
) -> dict[str, Any]:
    producer_range = dict(diagnostics.get("range") or {})
    if str(producer_range.get("range_source") or "") == "document_structure":
        diagnostics["range"] = producer_range
        return producer_range
    declared_pages = len(discovery.pages)
    if declared_pages:
        producer_range.update({
            "range_source": discovery.range_source,
            "declared_pages": declared_pages,
            "declared_page_numbers": list(discovery.pages),
            "navigation_status": discovery.status,
            "mapping_method": discovery.mapping_method,
            "fallback": discovery.fallback,
            "fallback_reason": discovery.fallback_reason,
        })
    else:
        producer_range.update({
            "range_source": str(producer_range.get("range_source") or "text_fallback"),
            "fallback": True,
            "fallback_reason": discovery.fallback_reason,
        })
    producer_range["locator_status"] = discovery.status
    producer_range["required_references"] = list(discovery.required_references)
    producer_range["resolved_references"] = list(discovery.resolved_references)
    producer_range["missing_references"] = list(discovery.missing_references)
    diagnostics["range"] = producer_range
    return producer_range


def _evidence_projection(extracted: ExtractionOutput, note_diagnostics: dict[str, Any],
                         collection: FactCollection) -> dict[str, Any]:
    generic = extracted.generic
    generic_tables = len(getattr(generic, "tables", []) or [])
    generic_amount_cells = len(getattr(generic, "amount_cells", []) or [])
    generic_facts = len(getattr(generic, "facts", []) or [])
    generic_pending = len(getattr(generic, "pending_items", []) or [])
    note_alignment = dict(note_diagnostics.get("amount_projection_alignment") or {})
    generic_aligned = (
        generic_amount_cells == generic_facts + generic_pending
        if generic_amount_cells else generic_facts == generic_pending == 0
    )
    return {
        "generic": {
            "table_count": generic_tables,
            "amount_cell_count": generic_amount_cells,
            "fact_count": generic_facts,
            "pending_count": generic_pending,
            "amount_projection_consistent": generic_aligned,
        },
        "note": {
            "table_count": int(note_diagnostics.get("note_table_count") or 0),
            "amount_cell_count": int(note_alignment.get("amount_cell_count") or 0),
            "fact_count": int(note_diagnostics.get("note_fact_count") or 0),
            "pending_count": int(note_diagnostics.get("pending_count") or 0),
            "amount_projection_consistent": bool(note_alignment.get("consistent")),
        },
        "collection": {
            "fact_count": len(collection.facts),
            "pending_count": len(collection.pending),
        },
        "evidence": summarize_evidence([*collection.facts, *collection.pending]),
        "pending_reason_counts": summarize_pending_reasons(collection.pending),
        "alignment": {
            "generic": generic_aligned,
            "note": bool(note_alignment.get("consistent")),
        },
    }


class FactAssemblyStage:
    def __init__(
        self,
        note_fact_producer: Callable,
        note_ocr_refiner: Callable[..., dict[str, Any]] | None = None,
        *,
        process_budget: Any | None = None,
        backpressure: Any | None = None,
        cancel: Callable[[], bool] | None = None,
        retry_policy: dict[str, Any] | None = None,
    ) -> None:
        self.note_fact_producer = note_fact_producer
        self.note_ocr_refiner = note_ocr_refiner or refine_note_ocr_pages
        self.process_budget = process_budget
        self.backpressure = backpressure
        self.cancel = cancel
        self.retry_policy = dict(retry_policy or {})

    def run(self, *, source: dict[str, Any], extracted: ExtractionOutput,
            extraction_mode: bool, terminology: Any, note_rules: Any,
            presentation_rules: Any, timings: dict[str, float], progress: Callable,
            document_path: str | Path | None = None) -> FactCollection:
        generic = extracted.generic
        main_facts = [fact for fact in generic.facts
                      if str(fact.evidence.get("statement_type") or "") not in {"附注"}]
        note_facts: list[Any] = []
        note_fact_diagnostics: dict[str, Any] = {}
        if not extraction_mode:
            started = perf_counter()
            document_structure = (
                DocumentStructure.from_dict(extracted.generic.document_structure)
                if getattr(extracted.generic, "document_structure", None) else None
            )
            discovery = resolve_note_pages(
                pages=extracted.pages,
                main_facts=main_facts,
                navigation=source.get("navigation"),
                structure=document_structure,
            )
            if document_path is not None and discovery.pages:
                stage = perf_counter()
                resolved_references = set(discovery.resolved_references)
                heading_pages = [
                    min(values)
                    for reference, values in discovery.heading_pages.items()
                    if reference in resolved_references and values
                ]
                try:
                    def note_ocr_progress(event):
                        completed = event.get("completed")
                        total = event.get("total")
                        ratio = (
                            min(1.0, float(completed) / float(total))
                            if isinstance(completed, int) and isinstance(total, int) and total > 0
                            else 0.0
                        )
                        progress(
                            76 + int(11 * ratio), "note_facts",
                            str(event.get("label") or "附注 OCR"),
                            substage=str(event.get("stage") or "note_ocr"),
                            completed=completed if isinstance(completed, int) else None,
                            total=total if isinstance(total, int) else None,
                        )

                    refiner_kwargs = {
                        "note_pages": discovery.pages,
                        "heading_pages": heading_pages,
                        "stage_progress": note_ocr_progress,
                    }
                    if self.process_budget is not None:
                        refiner_kwargs["process_budget"] = self.process_budget
                    if self.backpressure is not None:
                        refiner_kwargs["backpressure"] = self.backpressure
                    if self.cancel is not None:
                        refiner_kwargs["cancel"] = self.cancel
                    if self.retry_policy:
                        refiner_kwargs["retry_policy"] = self.retry_policy
                    ocr_refinement = self.note_ocr_refiner(
                        document_path, extracted.pages, **refiner_kwargs,
                    )
                except Exception as exc:
                    ocr_refinement = {
                        "status": "failed",
                        "error": str(exc)[:500],
                        "selected_pages": [],
                        "target_count": 0,
                    }
                timings["note_ocr_refinement_seconds"] = round(
                    perf_counter() - stage, 3,
                )
                source["diagnostics"]["note_ocr_refinement"] = ocr_refinement
                discovery = resolve_note_pages(
                    pages=extracted.pages,
                    main_facts=main_facts,
                    navigation=source.get("navigation"),
                    structure=document_structure,
                )
            source["diagnostics"]["note_page_locator"] = discovery.to_dict()
            producer_kwargs = {
                "pages": extracted.pages,
                "source": source,
                "meta": extracted.meta,
                "terminology": terminology,
                "main_facts": main_facts,
                "note_rules": note_rules,
                "presentation_rules": presentation_rules,
                "document_structure": document_structure,
                "generic_tables": list(getattr(generic, "tables", []) or []),
            }
            if discovery.pages:
                producer_kwargs["note_page_numbers"] = discovery.pages
            else:
                producer_kwargs["note_page_numbers"] = None
            note_facts, note_fact_diagnostics = self.note_fact_producer(**producer_kwargs)
            _attach_range_diagnostic(note_fact_diagnostics, discovery)
            timings["note_fact_production_seconds"] = round(perf_counter() - started, 3)
            source["diagnostics"]["note_fact_producer"] = note_fact_diagnostics
            progress(
                88, "note_facts", "附注事实生产完成",
                substage="note_facts_complete", force=True,
            )
        note_pending = list(note_fact_diagnostics.get("pending_items") or [])
        collection = FactCollection(
            facts=[*main_facts, *note_facts],
            pending=[*generic.pending_items, *note_pending],
            diagnostics={**dict(generic.diagnostics), "main_fact_count": len(main_facts),
                         "note_pending_count": len(note_pending),
                         "note_fact_producer": note_fact_diagnostics},
        )
        collection.diagnostics["evidence_projection"] = _evidence_projection(
            extracted, note_fact_diagnostics, collection,
        )
        return collection
