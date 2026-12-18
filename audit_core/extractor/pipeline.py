"""End-to-end generic extraction isolated from audit and reconciliation."""
from __future__ import annotations

import re
from collections import Counter
from time import perf_counter
from audit_core.contracts.document import GenericExtractionResult
from audit_core.facts import MAIN_STATEMENTS, SINGLE_ENTITY_SCOPE

from .document_factory import DocumentAdapterFactory
from .facts import extract_table_facts
from .grammar import load_grammar
from .reader import coerce_pages
from .sections import build_sections
from .structure_tree import structure_summary
from .table_catalog import build_table_catalog
from audit_core.extraction.preparation import PreparedDocument, prepare_document
from observability.contracts import LogEmitter, emit_safely


def _infer_single_entity_scopes(tables):
    """Mark an unambiguous single-entity report without guessing a parent scope."""

    main_tables = [
        table for table in tables
        if str(getattr(table, "statement_type", "")) in MAIN_STATEMENTS
    ]
    if not main_tables:
        return False
    for table in main_tables:
        title = re.sub(
            r"(?:股份有限公司|有限责任公司|有限公司|"
            r"co\.,?\s*ltd\.?)",
            "",
            str(getattr(table, "title", "") or ""),
            flags=re.IGNORECASE,
        )
        if any(
            token in title
            for token in ("合并", "合併", "公司", "母公司", "本集团", "本集團")
        ) or "consolidated" in title.casefold():
            return False
        for column in getattr(table, "columns", []) or []:
            if column.role == "note_reference":
                continue
            if column.scope in {"合并", "母公司", "公司"}:
                return False
            header = " ".join([
                *(column.header_texts or []),
                *(column.header_path or []),
            ])
            if any(
                token in header
                for token in ("合并", "合併", "公司", "母公司", "本集团", "本集團")
            ) or "consolidated" in header.casefold():
                return False
    for table in main_tables:
        table.scope = SINGLE_ENTITY_SCOPE
        table.evidence[0]["scope_inference"] = "single_entity_document"
        for column in getattr(table, "columns", []) or []:
            if column.role == "note_reference":
                continue
            column.scope = SINGLE_ENTITY_SCOPE
            column.reasons = [
                reason for reason in column.reasons
                if reason != "scope_unbound"
            ]
            column.status = "header_bound" if not column.reasons else "header_pending"
    return True


class GenericExtractionPipeline:
    """Document -> tables -> sections -> amount facts.

    The pipeline intentionally emits no consistent/inconsistent verdicts.
    All unresolved cells remain explicit pending evidence.
    """

    version = "generic-extraction-2"

    def __init__(self, terminology=None, grammar_path=None, profile_hints=None):
        self.terminology = terminology
        self.profile_hints = dict(profile_hints or {})
        self.grammar, self.grammar_meta = load_grammar(grammar_path)

    def run(self, path=None, source=None, meta=None, pages=None, prepared=None,
            emitter: LogEmitter | None = None):
        source = source or {}
        meta = meta or {}
        if prepared is not None:
            if not isinstance(prepared, PreparedDocument):
                prepared = PreparedDocument.from_dict(dict(prepared))
            pages = prepared.pages
            navigation = dict(prepared.navigation)
            candidate_regions = list(prepared.candidate_regions)
            preparation_quality = dict(prepared.quality_report)
            page_coverage = list(prepared.page_coverage)
            ocr_plan = dict(prepared.ocr_plan)
            page_geometry = list(prepared.page_geometry)
            preparation_timings = dict(prepared.timings)
        elif pages is None:
            if path is None:
                raise ValueError("path or pages is required")
            prepared = prepare_document(path)
            pages = prepared.pages
            navigation = dict(prepared.navigation)
            candidate_regions = list(prepared.candidate_regions)
            preparation_quality = dict(prepared.quality_report)
            page_coverage = list(prepared.page_coverage)
            ocr_plan = dict(prepared.ocr_plan)
            page_geometry = list(prepared.page_geometry)
            preparation_timings = dict(prepared.timings)
        else:
            navigation = dict(meta.get("navigation") or source.get("navigation") or {})
            candidate_regions = []
            preparation_quality = {}
            page_coverage = []
            ocr_plan = {}
            page_geometry = []
            preparation_timings = {}
        pipeline_started = perf_counter()
        pages = coerce_pages(pages)
        document_sha256 = str(
            source.get("sha256")
            or (source.get("diagnostics") or {}).get("input", {}).get("sha256")
            or ""
        )
        stage_started = perf_counter()
        adapter = DocumentAdapterFactory.for_pages(pages, navigation=navigation)
        structure = adapter.build_structure(
            self.grammar,
            document_sha256,
        )
        structure_seconds = round(perf_counter() - stage_started, 3)
        stage_started = perf_counter()
        tables, grid_diagnostics = adapter.build_tables(
            pages, self.grammar, structure,
        )
        grid_diagnostics["single_entity_scope_inferred"] = _infer_single_entity_scopes(tables)
        grid_seconds = round(perf_counter() - stage_started, 3)
        stage_started = perf_counter()
        amount_cells, facts, pending, binding_report = extract_table_facts(
            tables, self.terminology, document_sha256,
            entity=str(meta.get("company") or source.get("company") or ""),
            industry=str(meta.get("industry") or ""),
            profile_hints=self.profile_hints,
            default_currency=str(meta.get("profile_currency") or ""),
            default_unit=str(meta.get("profile_unit") or ""),
        )
        fact_seconds = round(perf_counter() - stage_started, 3)
        stage_started = perf_counter()
        sections = build_sections(tables)
        section_seconds = round(perf_counter() - stage_started, 3)
        bound = sum(cell.status == "bound" for cell in amount_cells)
        total_cells = len(amount_cells)
        diagnostics = {
            "pipeline_version": self.version,
            "grammar": self.grammar_meta,
            "document_sha256": document_sha256,
            "page_count": len(pages),
            "page_methods": dict(Counter(page.method or "unknown" for page in pages)),
            "preparation": {
                "navigation_status": navigation.get("status"),
                "toc_pages": list(navigation.get("toc_pages") or []),
                "target_count": len(navigation.get("targets") or []),
                "candidate_region_count": len(candidate_regions),
                "quality": preparation_quality,
                "page_coverage": page_coverage,
                "ocr_plan": ocr_plan,
                "page_geometry": page_geometry,
                "timings": preparation_timings,
            },
            "coverage": {
                "statuses": dict(Counter(item.get("status") or "unknown" for item in page_coverage)),
                "ocr_requested": len(ocr_plan.get("requests") or ocr_plan.get("targets") or []),
                "ocr_executed": len(ocr_plan.get("executed") or []),
                "ocr_failed": len(ocr_plan.get("failed") or []),
                "ocr_skipped": len(ocr_plan.get("skipped") or []),
                "ocr_deferred": int(ocr_plan.get("deferred_count") or 0),
                "ocr_batches": len(ocr_plan.get("batches") or []),
                "ocr_process_starts": int((ocr_plan.get("execution") or {}).get("process_starts") or 0),
            },
            "grid": grid_diagnostics,
            "table_catalog": build_table_catalog(tables),
            "document_structure": structure_summary(structure),
            "tables": len(tables),
            "sections": len(sections),
            "amount_cells": total_cells,
            "bound_cells": bound,
            "pending_cells": len(pending),
            "facts": len(facts),
            "bound_rate": round(bound / total_cells, 3) if total_cells else 0.0,
            "fact_binding": binding_report,
            "ocr_plan": ocr_plan,
            "statement_coverage": {
                statement: sum(table.statement_type == statement for table in tables)
                for statement in sorted({table.statement_type for table in tables})
            },
            "timings": {
                "grid_seconds": grid_seconds,
                "structure_seconds": structure_seconds,
                "fact_extraction_seconds": fact_seconds,
                "section_seconds": section_seconds,
                "total_seconds": round(perf_counter() - pipeline_started, 3),
            },
            "boundary": "GENERIC_EXTRACTION_ONLY; no audit conclusion was generated",
        }
        emit_safely(emitter, "extraction.table_detected", data={"table_count": len(tables),
                    "page_count": len(pages)})
        emit_safely(emitter, "extraction.amount_cells_summarized", data={
            "amount_cell_count": total_cells, "bound_cell_count": bound,
            "pending_count": len(pending), "bound_rate": diagnostics["bound_rate"]})
        emit_safely(emitter, "extraction.facts_summarized", data={"fact_count": len(facts)})
        return GenericExtractionResult(
            pages=pages, tables=tables, sections=sections, amount_cells=amount_cells,
            facts=facts, pending_items=pending, diagnostics=diagnostics,
            page_coverage=page_coverage, ocr_plan=ocr_plan,
            document_structure=structure.to_dict(),
        )
