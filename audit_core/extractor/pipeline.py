"""End-to-end generic extraction isolated from audit and reconciliation."""
from __future__ import annotations

from collections import Counter
from audit_core.contracts.document import GenericExtractionResult

from .facts import extract_table_facts
from .grammar import load_grammar
from .grid import build_table_grids
from .reader import coerce_pages
from .sections import build_sections
from audit_core.extraction.preparation import PreparedDocument, prepare_document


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

    def run(self, path=None, source=None, meta=None, pages=None, prepared=None):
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
            navigation = {}
            candidate_regions = []
            preparation_quality = {}
            page_coverage = []
            ocr_plan = {}
            page_geometry = []
            preparation_timings = {}
        pages = coerce_pages(pages)
        tables, grid_diagnostics = build_table_grids(pages, self.grammar)
        document_sha256 = str(
            source.get("sha256")
            or (source.get("diagnostics") or {}).get("input", {}).get("sha256")
            or ""
        )
        amount_cells, facts, pending = extract_table_facts(
            tables, self.terminology, document_sha256,
            entity=str(meta.get("company") or source.get("company") or ""),
            industry=str(meta.get("industry") or ""),
            profile_hints=self.profile_hints,
        )
        sections = build_sections(tables)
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
            "tables": len(tables),
            "sections": len(sections),
            "amount_cells": total_cells,
            "bound_cells": bound,
            "pending_cells": len(pending),
            "facts": len(facts),
            "bound_rate": round(bound / total_cells, 3) if total_cells else 0.0,
            "statement_coverage": {
                statement: sum(table.statement_type == statement for table in tables)
                for statement in sorted({table.statement_type for table in tables})
            },
            "boundary": "GENERIC_EXTRACTION_ONLY; no audit conclusion was generated",
        }
        return GenericExtractionResult(
            pages=pages, tables=tables, sections=sections, amount_cells=amount_cells,
            facts=facts, pending_items=pending, diagnostics=diagnostics,
            page_coverage=page_coverage, ocr_plan=ocr_plan,
        )
