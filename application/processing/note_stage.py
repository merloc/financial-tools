"""Note-fact production and FactCollection assembly."""
from __future__ import annotations

from time import perf_counter
from typing import Any, Callable

from audit_core.extraction.evidence import summarize_evidence, summarize_pending_reasons
from audit_core.facts import FactCollection
from .extraction_stage import ExtractionOutput


def _navigation_note_range(navigation: dict[str, Any] | None) -> dict[str, Any]:
    note_targets = [
        target for target in (navigation or {}).get("targets") or []
        if str(target.get("name") or "") == "附注"
    ]
    trusted_targets = [
        target for target in note_targets
        if str(target.get("mapping_method") or "") != "generic_table_section"
        and str(target.get("status") or "fallback") in {"verified", "fallback"}
    ]
    pages = sorted({
        int(number)
        for target in trusted_targets
        for number in target.get("pages") or []
        if number is not None
    })
    if pages:
        statuses = {str(target.get("status") or "fallback") for target in trusted_targets}
        methods = {str(target.get("mapping_method") or "") for target in trusted_targets}
        return {
            "pages": pages,
            "status": "verified" if statuses == {"verified"} else "fallback",
            "mapping_method": methods.pop() if len(methods) == 1 else "mixed",
            "fallback_reason": "",
        }
    reason = (
        "navigation_note_range_unverified"
        if note_targets else "navigation_note_range_unavailable"
    )
    return {
        "pages": [],
        "status": "unverified" if note_targets else "not_found",
        "mapping_method": "",
        "fallback_reason": reason,
    }


def _attach_range_diagnostic(
    diagnostics: dict[str, Any],
    navigation_range: dict[str, Any],
) -> dict[str, Any]:
    producer_range = dict(diagnostics.get("range") or {})
    declared_pages = len(navigation_range["pages"])
    if declared_pages:
        producer_range.update({
            "range_source": "navigation",
            "declared_pages": declared_pages,
            "declared_page_numbers": list(navigation_range["pages"]),
            "navigation_status": navigation_range["status"],
            "mapping_method": navigation_range["mapping_method"],
            "fallback": False,
            "fallback_reason": "",
        })
    else:
        producer_range.update({
            "range_source": str(producer_range.get("range_source") or "text_fallback"),
            "fallback": True,
            "fallback_reason": navigation_range["fallback_reason"],
        })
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
            navigation_range = _navigation_note_range(source.get("navigation"))
            producer_kwargs = {
                "pages": extracted.pages,
                "source": source,
                "meta": extracted.meta,
                "terminology": terminology,
                "main_facts": main_facts,
                "note_rules": note_rules,
                "presentation_rules": presentation_rules,
                "structure": dict(source.get("structure") or {}),
            }
            if navigation_range["pages"]:
                producer_kwargs["note_page_numbers"] = navigation_range["pages"]
            else:
                producer_kwargs["note_page_numbers"] = None
            note_facts, note_fact_diagnostics = self.note_fact_producer(**producer_kwargs)
            _attach_range_diagnostic(note_fact_diagnostics, navigation_range)
            timings["note_fact_production_seconds"] = round(perf_counter() - started, 3)
            source["diagnostics"]["note_fact_producer"] = note_fact_diagnostics
            if note_fact_diagnostics.get("structure"):
                source["structure"] = dict(note_fact_diagnostics["structure"])
            progress(88, "note_facts", "附注事实生产完成", force=True)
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
