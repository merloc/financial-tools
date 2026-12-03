"""Note-fact production and FactCollection assembly."""
from __future__ import annotations

from time import perf_counter
from typing import Any, Callable

from audit_core.facts import FactCollection
from .extraction_stage import ExtractionOutput


def _navigation_note_range(navigation: dict[str, Any] | None) -> dict[str, Any]:
    for target in (navigation or {}).get("targets") or []:
        if str(target.get("name") or "") != "附注":
            continue
        pages = sorted({
            int(number) for number in target.get("pages") or []
            if number is not None
        })
        if not pages:
            return {
                "pages": [],
                "status": str(target.get("status") or "not_found"),
                "mapping_method": str(target.get("mapping_method") or ""),
            }
        return {
            "pages": pages,
            "status": str(target.get("status") or "fallback"),
            "mapping_method": str(target.get("mapping_method") or ""),
        }
    return {
        "pages": [],
        "status": "not_found",
        "mapping_method": "",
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
            "fallback_reason": "navigation_note_range_unavailable",
        })
    diagnostics["range"] = producer_range
    return producer_range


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
            }
            if navigation_range["pages"]:
                producer_kwargs["note_page_numbers"] = navigation_range["pages"]
            else:
                producer_kwargs["note_page_numbers"] = None
            note_facts, note_fact_diagnostics = self.note_fact_producer(**producer_kwargs)
            _attach_range_diagnostic(note_fact_diagnostics, navigation_range)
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
