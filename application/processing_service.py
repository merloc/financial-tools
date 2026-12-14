"""Compatibility entry and injected dependencies for staged task processing."""
from __future__ import annotations

import hashlib
import platform
import re
import subprocess
import sys
from collections import Counter
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path
from time import perf_counter
from typing import Any, Callable


from audit_core.contracts.results import UnifiedResultEnvelope
from audit_core.extraction.document import tesseract_runtime
from audit_core.extraction.layout import region_name
from audit_core.extraction.methods import OCR_METHODS
from audit_core.extraction.preparation import PreparedDocument, prepare_document
from audit_core.extraction.tesseract_setup import provisioning_status
from audit_core.extractor import GenericExtractionPipeline
from audit_core.note_resolution import load_rules as load_note_rules
from audit_core.organizer import DataOrganizerProducer
from audit_core.presentation_rules import load_presentation_rules
from audit_core.extractor.notes import extract_note_facts
from report_profiles import detect_company, money_defaults_for_company

from application.task_service import TaskService
from application.processing.extraction_stage import DocumentExtractionStage
from application.processing.note_stage import FactAssemblyStage
from application.processing.analysis_stage import AnalysisStage
from application.processing.persistence import ResultPersistenceStage
from application.processing.persistence import persist_envelope
from application.processing.coordinator import ProcessingCoordinator


def runtime_diagnostics(application_version: str) -> dict[str, Any]:
    packages = {}
    for name in ("PyMuPDF", "python-docx", "openpyxl"):
        try:
            packages[name] = package_version(name)
        except PackageNotFoundError:
            packages[name] = "unknown"
    tesseract, tessdata_dir, available_languages = tesseract_runtime()
    languages: list[str] = []
    tesseract_version = "not installed"
    if tesseract:
        try:
            probe = subprocess.run(
                [tesseract, "--list-langs", "--tessdata-dir", tessdata_dir],
                capture_output=True,
                timeout=8,
            )
            output = (probe.stdout + probe.stderr).decode("utf-8", errors="replace")
            languages = [
                line.strip()
                for line in output.splitlines()
                if line.strip() and not line.lower().startswith("list of available")
            ]
            version_probe = subprocess.run([tesseract, "--version"], capture_output=True, timeout=8)
            tesseract_version = (
                (version_probe.stdout + version_probe.stderr)
                .decode("utf-8", errors="replace")
                .splitlines()[0]
            )
        except (OSError, subprocess.TimeoutExpired, IndexError):
            tesseract_version = "installed, probe failed"
    languages = languages or sorted(available_languages)
    return {
        "application_version": application_version,
        "python_version": platform.python_version(),
        "operating_system": platform.system() + " " + platform.release(),
        "architecture": platform.machine(),
        "packaged": bool(getattr(sys, "frozen", False)),
        "libraries": packages,
        "tesseract": {
            "installed": bool(tesseract),
            "version": tesseract_version,
            "data_dir": tessdata_dir,
            "languages": languages,
            "chi_sim_available": "chi_sim" in languages,
            "chi_tra_available": "chi_tra" in languages,
            "chi_sim_eng_available": {"chi_sim", "eng"}.issubset(languages),
            "chi_tra_eng_available": {"chi_tra", "eng"}.issubset(languages),
            "provisioning": provisioning_status(),
        },
    }


def file_diagnostics(path: Path, pages: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    info: dict[str, Any] = {
        "extension": path.suffix.lower(),
        "size_bytes": path.stat().st_size,
        "sha256": digest.hexdigest(),
    }
    if pages is not None:
        info["page_count"] = len(pages)
        info["page_extraction"] = [
            {
                "page": page.get("page"),
                "method": page.get("method"),
                "confidence": page.get("confidence"),
                "text_characters": len(page.get("text", "")),
                "raw_text_characters": len(page.get("raw", "")),
                "cjk_characters": len(re.findall(r"[\u3400-\u9fff]", page.get("text", ""))),
                "replacement_characters": page.get("text", "").count("\ufffd"),
            }
            for page in pages
        ]
        info["extraction_methods"] = dict(Counter(page.get("method", "unknown") for page in pages))
    return info


def metadata(filename: str, pages: list[dict[str, Any]]) -> dict[str, Any]:
    identification_text = filename + "\n" + "\n".join(
        (page.get("text") or page.get("raw") or "") for page in pages[:8]
    )
    year = re.search(r"20\d{2}", filename) or re.search(r"20\d{2}", identification_text)
    company = detect_company(filename, identification_text)
    currency, unit = money_defaults_for_company(company)
    return {
        "company": company,
        "year": year.group() if year else "",
        "pages": len(pages),
        "ocr_pages": sum(page["method"] in OCR_METHODS for page in pages),
        "unreadable_pages": sum(page["method"] == "unreadable" for page in pages),
        "profile_currency": currency,
        "profile_unit": unit,
    }


def attach_generic_extraction(source: dict[str, Any], result: Any) -> None:
    """Persist generic output once; keep a small manifest instead of a full copy."""
    tables = [table.to_dict() for table in result.tables]
    sections = [section.to_dict() for section in result.sections]
    amount_cells = [cell.to_dict() for cell in result.amount_cells]
    source["generic_tables"] = tables
    source["generic_statement_sections"] = sections
    source["generic_amount_cells"] = amount_cells
    # Facts and pending amounts live once in the canonical envelope/FactCollection.
    # Generic geometry metadata remains as extraction evidence for the explicit view.
    source["generic_extraction"] = {
        "pipeline_version": result.diagnostics.get("pipeline_version"),
        "diagnostics": result.diagnostics,
        "counts": {
            "tables": len(tables),
            "sections": len(sections),
            "amount_cells": len(amount_cells),
            "facts": len(result.facts),
            "pending_items": len(result.pending_items),
            "binding_candidate_worklist": (
                (result.diagnostics.get("fact_binding") or {}).get(
                    "candidate_worklist_count"
                )
                if (result.diagnostics.get("fact_binding") or {}).get(
                    "candidate_worklist_count"
                ) is not None
                else len(
                    (result.diagnostics.get("fact_binding") or {}).get(
                        "candidate_worklist"
                    ) or []
                )
            ),
        },
    }
    source["diagnostics"]["generic_extraction"] = {
        key: result.diagnostics.get(key)
        for key in (
            "pipeline_version", "grammar", "tables", "sections", "amount_cells",
            "bound_cells", "pending_cells", "facts", "bound_rate", "coverage",
            "ocr_plan", "fact_binding", "boundary",
        )
    }


def project_extraction_metadata(source: dict[str, Any], result: Any) -> None:
    """Project generic geometry and extraction records for the advanced view."""
    tables = list(result.tables)
    sections = list(result.sections)
    prepared_regions = list(source.get("candidate_regions") or [])
    table_regions = [{
        "id": table.id,
        "kind": "recovered_table",
        "page": table.page,
        "pages": [table.page] if table.page is not None else [],
        "page_range": [table.page, table.page] if table.page is not None else [],
        "location": f"PDF 第 {table.page} 页" if table.page else table.id,
        "display_name": table.title or table.statement_type,
        "statement_type": table.statement_type,
        "status": table.status,
        "signals": list(table.reasons),
        "issues": [] if table.rows else ["table_rows_not_recovered"],
        "recovery": {"method": table.source_method, "accepted": bool(table.rows)},
        "table_rows": [],
    } for table in tables]
    source["candidate_regions"] = [*prepared_regions, *table_regions]
    generic_targets = [{
        "name": section.statement_type,
        "entry_title": section.title,
        "pdf_start_page": min((page for page in section.pages if page is not None), default=None),
        "pdf_end_page": max((page for page in section.pages if page is not None), default=None),
        "pages": list(section.pages),
        "status": section.status,
        "mapping_method": "generic_table_section",
    } for section in sections]
    navigation = dict(source.get("navigation") or {})
    navigation["generic_status"] = "sections_recovered" if sections else "not_available"
    navigation["generic_reason"] = "通用提取器按表题和表头恢复报表分区"
    navigation["generic_targets"] = generic_targets
    if not navigation.get("targets"):
        navigation["status"] = navigation.get("generic_status")
        navigation["reason"] = navigation.get("generic_reason")
        navigation["targets"] = generic_targets
    navigation["note_coverage"] = source.get("diagnostics", {}).get("generic_extraction", {})
    source["navigation"] = navigation
    previous_quality = dict(source.get("quality_report") or {})
    source["quality_report"] = {
        **previous_quality,
        "grid": dict(result.diagnostics.get("grid") or {}),
        "generic_bound_rate": result.diagnostics.get("bound_rate", 0.0),
        "candidate_region_count": len(source["candidate_regions"]),
    }
    source["stats"] = {
        "tables": len(tables),
        "sections": len(sections),
        "amount_cells": len(result.amount_cells),
        "facts": len(result.facts),
        "pending": len(result.pending_items),
        "methods": dict(Counter(cell.method or "unknown" for cell in result.amount_cells)),
    }
    source["pipeline_version"] = result.diagnostics.get(
        "pipeline_version", GenericExtractionPipeline.version
    )
    source["extractions"] = []
    source["pending_items"] = []


class ProcessingService:
    """Run one task through the fact-only production chain."""

    def __init__(
        self,
        *,
        task_service: TaskService,
        files_dir: Path,
        root: Path,
        data_dir: Path,
        application_version: str,
        terminology: Any,
        extract_fn: Callable[[Path], list[dict[str, Any]]] | None = None,
        file_diagnostics_fn: Callable[..., dict[str, Any]] | None = None,
        metadata_fn: Callable[[str, list[dict[str, Any]]], dict[str, Any]] | None = None,
        runtime_diagnostics_fn: Callable[[], dict[str, Any]] | None = None,
        note_fact_producer: Callable[..., tuple[list[Any], dict[str, Any]]] | None = None,
        prepare_fn: Callable[..., PreparedDocument] | None = None,
        generic_pipeline_factory: Callable[[Any], Any] | None = None,
        producer_factory: Callable[[Any], Any] | None = None,
        now_fn: Callable[[], str] | None = None,
        error_callback: Callable[[BaseException, str], None] | None = None,
        log: Any | None = None,
        process_budget: Any | None = None,
        backpressure: Any | None = None,
        cancel: Callable[[], bool] | None = None,
        retry_policy: dict[str, Any] | None = None,
    ) -> None:
        from audit_core.extraction.document import extract_document

        self.task_service = task_service
        self.files_dir = Path(files_dir)
        self.root = Path(root)
        self.data_dir = Path(data_dir)
        self.application_version = application_version
        self.terminology = terminology
        self.extract_fn = extract_fn or extract_document
        self.prepare_fn = prepare_fn or prepare_document
        self.file_diagnostics_fn = file_diagnostics_fn or file_diagnostics
        self.metadata_fn = metadata_fn or metadata
        self.runtime_diagnostics_fn = runtime_diagnostics_fn or (
            lambda: runtime_diagnostics(application_version)
        )
        self.note_fact_producer = note_fact_producer or extract_note_facts
        self.generic_pipeline_factory = generic_pipeline_factory or GenericExtractionPipeline
        self.producer_factory = producer_factory or DataOrganizerProducer
        self.now_fn = now_fn or (lambda: task_service._now())
        self.error_callback = error_callback
        self.log = log
        self.process_budget = process_budget
        self.backpressure = backpressure
        self.cancel = cancel
        self.retry_policy = dict(retry_policy or {})
        self.extraction_stage = DocumentExtractionStage(
            files_dir=self.files_dir, prepare_fn=self.prepare_fn, extract_fn=self.extract_fn,
            file_diagnostics_fn=self.file_diagnostics_fn, metadata_fn=self.metadata_fn,
            attach_generic=attach_generic_extraction, project_generic=project_extraction_metadata,
            process_budget=process_budget, backpressure=backpressure, cancel=cancel,
            retry_policy=self.retry_policy)
        self.fact_stage = FactAssemblyStage(
            self.note_fact_producer, process_budget=process_budget,
            backpressure=backpressure, cancel=cancel, retry_policy=self.retry_policy,
        )
        self.analysis_stage = AnalysisStage(self.producer_factory)
        self.persistence = ResultPersistenceStage(self.task_service, self.application_version)

    def _load_rules(self, extraction_mode: bool) -> tuple[Any, Any]:
        if extraction_mode:
            return None, None
        note_rules = load_note_rules(
            self.root / "config", self.data_dir / "config" / "note_aliases.json"
        )
        presentation_rules = load_presentation_rules(
            self.root / "config" / "presentation_rules.json"
        )
        return note_rules, presentation_rules

    def process(self, task_id: str, terminology: Any | None = None) -> dict[str, Any]:
        return ProcessingCoordinator(self).run(task_id, terminology)


__all__ = [
    "ProcessingService",
    "attach_generic_extraction",
    "file_diagnostics",
    "metadata",
    "persist_envelope",
    "project_extraction_metadata",
    "runtime_diagnostics",
]
