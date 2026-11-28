"""Document-to-DataOrganizer processing orchestration.

The service owns one task processing pass: document reading, generic main-table
facts, temporary note-fact production, FactCollection construction, DataOrganizer
execution and canonical envelope persistence.  It never writes text/HTML output
and never calls a legacy issuer analyser.
"""
from __future__ import annotations

import hashlib
import platform
import re
import subprocess
import sys
from collections import Counter
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path
from typing import Any, Callable


from audit_core.contracts.results import ProcessingContext, UnifiedResultEnvelope
from audit_core.extraction.document import tesseract_runtime
from audit_core.extraction.layout import region_name
from audit_core.extraction.methods import OCR_METHODS
from audit_core.extraction.tesseract_setup import provisioning_status
from audit_core.extractor import GenericExtractionPipeline
from audit_core.facts import FactCollection
from audit_core.note_resolution import load_rules as load_note_rules
from audit_core.organizer import DataOrganizerProducer
from audit_core.presentation_rules import load_presentation_rules
from migration.legacy_note_fact_producer import produce_note_facts
from report_profiles import detect_company, money_defaults_for_company

from application.task_service import TaskService


def persist_envelope(
    source: dict[str, Any],
    envelope: UnifiedResultEnvelope,
    *,
    generated_version: str = "",
) -> None:
    """Persist canonical result state only.

    Legacy ``catalog``, ``results`` and ``reconciliation_result`` projections are
    intentionally not written.  Old task files remain readable through the
    migration adapter; old API consumers receive request-time projections.
    """
    source["result_envelope"] = envelope.to_dict()
    source["review_decisions"] = [review.to_dict() for review in envelope.reviews]
    source["amount_facts"] = list(envelope.facts)
    source["candidate_decisions"] = list(envelope.candidate_decisions)
    source["facts"] = list(envelope.facts)
    # Remove projections left by phase-2A/legacy tasks. They are not part of
    # the 2B production storage contract and cannot become business inputs.
    for key in ("catalog", "results", "reconciliation_result"):
        source.pop(key, None)
    if generated_version:
        source["generated_version"] = generated_version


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
    payload = result.to_dict()
    payload.pop("pages", None)
    source["generic_tables"] = payload["tables"]
    source["generic_statement_sections"] = payload["sections"]
    source["generic_amount_cells"] = payload["amount_cells"]
    source["generic_amount_facts"] = payload["facts"]
    source["generic_pending_items"] = payload["pending_items"]
    source["generic_extraction"] = {
        "pipeline_version": payload.get("pipeline_version"),
        "diagnostics": payload.get("diagnostics", {}),
        "counts": {
            "tables": len(payload["tables"]),
            "sections": len(payload["sections"]),
            "amount_cells": len(payload["amount_cells"]),
            "facts": len(payload["facts"]),
            "pending_items": len(payload["pending_items"]),
        },
    }
    source["diagnostics"]["generic_extraction"] = {
        key: result.diagnostics.get(key)
        for key in (
            "pipeline_version", "grammar", "tables", "sections", "amount_cells",
            "bound_cells", "pending_cells", "facts", "bound_rate", "boundary",
        )
    }


def _generic_extraction_record(cell: Any, table: Any, source: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"{cell.table_id}-{cell.row}-{cell.column}",
        "source_id": source.get("id", ""),
        "source_name": source.get("name", ""),
        "raw_subject": cell.label,
        "standard_concept": cell.concept_name or cell.concept_id,
        "raw_amount": cell.raw_amount,
        "normalized_value": str(cell.value) if cell.value is not None else None,
        "statement": table.statement_type if table else "未识别表格",
        "period": str((cell.period or {}).get("year") or ""),
        "scope": cell.scope,
        "currency": cell.currency,
        "unit": cell.unit,
        "page": cell.page,
        "location": f"generic-table:{cell.table_id}:row:{cell.row}:column:{cell.column}",
        "method": cell.method,
        "confidence": cell.confidence,
        "status": "confirmed" if cell.status == "bound" else "review_required",
        "match_basis": "通用表格语义绑定",
        "conversion": None,
        "evidence": {
            "text": f"{cell.label} {cell.raw_amount}".strip(),
            "line": f"{cell.label} {cell.raw_amount}".strip(),
            "confidence": cell.confidence,
            "bbox": cell.bbox,
        },
        "pending_reasons": list(cell.reasons),
        "review": None,
    }


def project_extraction_metadata(source: dict[str, Any], result: Any, *, include_records: bool = False) -> None:
    """Project generic geometry and extraction records for the advanced view."""
    tables = list(result.tables)
    sections = list(result.sections)
    table_by_id = {table.id: table for table in tables}
    source["candidate_regions"] = [{
        "id": table.id,
        "page": table.page,
        "location": f"PDF 第 {table.page} 页" if table.page else table.id,
        "display_name": table.title or table.statement_type,
        "status": table.status,
        "signals": list(table.reasons),
        "issues": [] if table.rows else ["table_rows_not_recovered"],
        "recovery": {"method": table.source_method, "accepted": bool(table.rows)},
        "table_rows": [],
    } for table in tables]
    source["navigation"] = {
        "status": "sections_recovered" if sections else "not_available",
        "reason": "通用提取器按表题和表头恢复报表分区，不使用发行人目录适配器",
        "toc_pages": [],
        "targets": [{
            "name": section.statement_type,
            "entry_title": section.title,
            "pdf_start_page": min((page for page in section.pages if page is not None), default=None),
            "pdf_end_page": max((page for page in section.pages if page is not None), default=None),
            "pages": list(section.pages),
            "status": section.status,
            "mapping_method": "generic_table_section",
        } for section in sections],
        "note_coverage": source.get("diagnostics", {}).get("generic_extraction", {}),
    }
    source["quality_report"] = dict(result.diagnostics.get("grid") or {})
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
    if include_records:
        source["extractions"] = [
            _generic_extraction_record(cell, table_by_id.get(cell.table_id), source)
            for cell in result.amount_cells
            if cell.status == "bound"
        ]
        source["pending_items"] = [
            {
                "id": f"{item.table_id}-{item.row}-{item.column}",
                "source_id": source.get("id", ""),
                "source_name": source.get("name", ""),
                "raw_subject": item.label,
                "standard_concept": "",
                "raw_amount": item.raw_amount,
                "normalized_value": None,
                "statement": str(item.evidence.get("statement_type") or ""),
                "period": str((item.evidence.get("period") or {}).get("year") or ""),
                "scope": str(item.evidence.get("scope") or "unknown"),
                "currency": "",
                "unit": "",
                "status": "review_required",
                "match_basis": "通用表格语义绑定",
                "concept_candidates": [],
                "pending_reasons": list(item.reasons),
            }
            for item in result.pending_items
        ]
    else:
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
        generic_pipeline_factory: Callable[[Any], Any] | None = None,
        producer_factory: Callable[[Any], Any] | None = None,
        now_fn: Callable[[], str] | None = None,
    ) -> None:
        from audit_core.extraction.document import extract_document

        self.task_service = task_service
        self.files_dir = Path(files_dir)
        self.root = Path(root)
        self.data_dir = Path(data_dir)
        self.application_version = application_version
        self.terminology = terminology
        self.extract_fn = extract_fn or extract_document
        self.file_diagnostics_fn = file_diagnostics_fn or file_diagnostics
        self.metadata_fn = metadata_fn or metadata
        self.runtime_diagnostics_fn = runtime_diagnostics_fn or (
            lambda: runtime_diagnostics(application_version)
        )
        self.note_fact_producer = note_fact_producer or produce_note_facts
        self.generic_pipeline_factory = generic_pipeline_factory or GenericExtractionPipeline
        self.producer_factory = producer_factory or DataOrganizerProducer
        self.now_fn = now_fn or (lambda: task_service._now())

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
        terminology = terminology or self.terminology
        task = self.task_service.get(task_id)
        task["diagnostic_runtime"] = self.runtime_diagnostics_fn()
        extraction_mode = task.get("stage", "reconciliation") == "extraction"
        generic_pipeline = self.generic_pipeline_factory(terminology)
        note_rules, presentation_rules = self._load_rules(extraction_mode)
        if note_rules:
            task["note_rules"] = note_rules[1]
            task["presentation_rules"] = presentation_rules[1]
        for source in task["files"]:
            if source["status"] != "queued":
                continue
            source["status"] = "processing"
            task["updated"] = self.now_fn()
            self.task_service.save(task)
            source["diagnostics"] = {"input": {"extension": Path(source["stored"]).suffix.lower()}}
            source["task_id"] = task["id"]
            previous_reviews = []
            envelope_payload = source.get("result_envelope")
            if envelope_payload:
                previous_reviews = list(UnifiedResultEnvelope.from_dict(envelope_payload).reviews)
            else:
                from application.review_service import ReviewService
                previous_reviews = ReviewService().legacy_reviews(source)
            try:
                input_path = self.files_dir / source["stored"]
                source["diagnostics"]["input"]["size_bytes"] = input_path.stat().st_size
                pages = self.extract_fn(input_path)
                source["diagnostics"]["input"] = self.file_diagnostics_fn(input_path, pages)
                source["sha256"] = source["diagnostics"]["input"].get("sha256")
                meta = self.metadata_fn(source["name"], pages)
                source.update(meta)
                generic = generic_pipeline.run(source=source, meta=meta, pages=pages)
                attach_generic_extraction(source, generic)
                project_extraction_metadata(source, generic, include_records=extraction_mode)
                note_facts: list[Any] = []
                note_fact_diagnostics: dict[str, Any] = {}
                if not extraction_mode:
                    note_facts, note_fact_diagnostics = self.note_fact_producer(
                        pages=pages,
                        source=source,
                        meta=meta,
                        terminology=terminology,
                        main_facts=generic.facts,
                        note_rules=note_rules,
                        presentation_rules=presentation_rules,
                    )
                    source["diagnostics"]["note_fact_producer"] = note_fact_diagnostics
                collection = FactCollection(
                    facts=[*generic.facts, *note_facts],
                    pending=list(generic.pending_items),
                    diagnostics={
                        **dict(generic.diagnostics),
                        "note_fact_producer": note_fact_diagnostics,
                    },
                )
                producer = self.producer_factory(terminology)
                envelope = producer.produce(ProcessingContext(
                    task_id=task["id"],
                    source=source,
                    stage="extraction" if extraction_mode else "reconciliation",
                    fact_collection=collection,
                    diagnostics=dict(generic.diagnostics),
                    metadata={"application_version": self.application_version},
                    previous_reviews=previous_reviews,
                ))
                persist_envelope(source, envelope, generated_version=self.application_version)
                source["status"] = "done"
                if not extraction_mode and not envelope.checks:
                    source["analysis_warning"] = (
                        "已生成 AmountFact，但没有足够且唯一的同口径事实执行通用规则；"
                        "未生成自动结论。"
                    )
                source["diagnostics"]["recognized_statements"] = [
                    {
                        key: item.get(key)
                        for key in (
                            "name", "pages", "years", "periods", "scopes",
                            "currency", "unit", "facts_count", "auto",
                        )
                    }
                    for item in envelope.catalog
                ]
                source["diagnostics"]["quality_report"] = source.get("quality_report", {})
                source["diagnostics"]["navigation"] = {
                    "status": source["navigation"].get("status"),
                    "toc_pages": [],
                    "targets": [
                        {
                            key: target.get(key)
                            for key in (
                                "name", "pdf_start_page", "pdf_end_page",
                                "status", "mapping_method",
                            )
                        }
                        for target in source["navigation"].get("targets", [])
                    ],
                    "ocr": {},
                    "note_coverage": envelope.coverage.get("note_coverage", {}),
                }
                source["diagnostics"]["organizer"] = envelope.diagnostics.get("organizer", {})
            except Exception as exc:
                source["status"] = "failed"
                source["error"] = str(exc)[:500]
                source["diagnostics"]["error"] = source["error"]
                failed_envelope = UnifiedResultEnvelope(
                    source={
                        "id": source.get("id", ""),
                        "name": source.get("name", ""),
                        "status": "failed",
                        "error": source["error"],
                    },
                    diagnostics=dict(source.get("diagnostics") or {}),
                    reviews=list(previous_reviews),
                    metadata={"producer": "data_organizer", "stage": "failed"},
                )
                persist_envelope(source, failed_envelope, generated_version=self.application_version)
                if "page_extraction" not in source["diagnostics"].get("input", {}):
                    try:
                        source["diagnostics"]["input"] = self.file_diagnostics_fn(
                            self.files_dir / source["stored"]
                        )
                    except OSError:
                        pass
            task["updated"] = self.now_fn()
            self.task_service.save(task)
        task["status"] = (
            "complete"
            if all(source["status"] == "done" for source in task["files"])
            else "partial"
        )
        if extraction_mode:
            task["extraction_stats"] = {
                "records": sum(len(source.get("extractions", [])) for source in task["files"]),
                "pending": sum(len(source.get("pending_items", [])) for source in task["files"]),
                "generic_tables": sum(len(source.get("generic_tables", [])) for source in task["files"]),
                "generic_amount_facts": sum(len(source.get("generic_amount_facts", [])) for source in task["files"]),
                "generic_pending_items": sum(len(source.get("generic_pending_items", [])) for source in task["files"]),
                "files": len(task["files"]),
                "navigation": {
                    "toc_pages": [
                        page
                        for source in task["files"]
                        for page in source.get("navigation", {}).get("toc_pages", [])
                    ],
                    "targets_located": sum(
                        target.get("status") != "not_found"
                        for source in task["files"]
                        for target in source.get("navigation", {}).get("targets", [])
                    ),
                    "target_ocr_pages": sum(
                        len(source.get("navigation", {}).get("ocr", {}).get("attempted_pages", []))
                        for source in task["files"]
                    ),
                },
            }
        task["warnings"] = [terminology.warning] if getattr(terminology, "warning", "") else []
        task["updated"] = self.now_fn()
        self.task_service.save(task)
        return task


__all__ = [
    "ProcessingService",
    "attach_generic_extraction",
    "file_diagnostics",
    "metadata",
    "persist_envelope",
    "project_extraction_metadata",
    "runtime_diagnostics",
]
