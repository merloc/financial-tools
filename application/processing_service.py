"""Document-to-DataOrganizer processing orchestration.

The service owns one task processing pass: document reading, generic main-table
facts, note-fact production, FactCollection construction, DataOrganizer execution
and canonical envelope persistence.  It never writes text/HTML output.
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
from time import perf_counter
from typing import Any, Callable


from audit_core.contracts.results import ProcessingContext, ReviewDecision, UnifiedResultEnvelope
from audit_core.extraction.document import tesseract_runtime
from audit_core.extraction.layout import region_name
from audit_core.extraction.methods import OCR_METHODS
from audit_core.extraction.preparation import PreparedDocument, prepare_document
from audit_core.extraction.tesseract_setup import provisioning_status
from audit_core.extractor import GenericExtractionPipeline
from audit_core.facts import FactCollection
from audit_core.note_resolution import load_rules as load_note_rules
from audit_core.organizer import DataOrganizerProducer
from audit_core.presentation_rules import load_presentation_rules
from audit_core.extractor.notes import extract_note_facts
from report_profiles import detect_company, money_defaults_for_company

from application.task_service import TaskService, default_progress


def persist_envelope(
    source: dict[str, Any],
    envelope: UnifiedResultEnvelope,
    *,
    generated_version: str = "",
) -> None:
    """Persist canonical result state and independent review decisions."""
    source["result_envelope"] = envelope.to_dict()
    source["review_decisions"] = [review.to_dict() for review in envelope.reviews]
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
        },
    }
    source["diagnostics"]["generic_extraction"] = {
        key: result.diagnostics.get(key)
        for key in (
            "pipeline_version", "grammar", "tables", "sections", "amount_cells",
            "bound_cells", "pending_cells", "facts", "bound_rate", "coverage",
            "ocr_plan", "boundary",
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
            source["progress"] = default_progress(
                percent=3, stage="preparing", label="准备解析", updated=self.now_fn()
            )
            task["updated"] = self.now_fn()
            self.task_service.save(task)
            source["diagnostics"] = {"input": {"extension": Path(source["stored"]).suffix.lower()}}
            source["task_id"] = task["id"]
            previous_reviews = []
            envelope_payload = source.get("result_envelope")
            if envelope_payload:
                previous_reviews = list(UnifiedResultEnvelope.from_dict(envelope_payload).reviews)
            elif source.get("review_decisions"):
                previous_reviews = [
                    ReviewDecision.from_dict(item)
                    for item in source.get("review_decisions") or []
                    if isinstance(item, dict)
                ]
            source_started = perf_counter()
            file_log = self.log.child(
                file_id=str(source.get("id") or ""),
                file_sha256=str(source.get("sha256") or ""),
                relative_path=str(source.get("name") or ""),
            ) if self.log is not None else None
            current_stage = "preparing"
            current_stage_started = source_started
            if file_log is not None:
                file_log.emit("run.file_started")
                file_log.child(stage=current_stage).emit("stage.started")
            timings: dict[str, float] = {}
            progress_state = {"last_saved": perf_counter(), "last_percent": 3}

            def update_progress(percent, stage, label, *, force=False):
                nonlocal current_stage, current_stage_started
                percent = max(0, min(100, int(percent)))
                now_monotonic = perf_counter()
                if file_log is not None and stage != current_stage:
                    file_log.child(stage=current_stage).emit(
                        "stage.finished", data={"status": "failed" if stage == "failed" else "completed"},
                        duration_seconds=now_monotonic - current_stage_started)
                    if stage not in {"done", "failed"}:
                        file_log.child(stage=stage).emit("stage.started")
                    current_stage = stage
                    current_stage_started = now_monotonic
                source["progress"] = default_progress(
                    percent=percent, stage=stage, label=label, updated=self.now_fn()
                )
                if (
                    force
                    or percent - progress_state["last_percent"] >= 5
                    or now_monotonic - progress_state["last_saved"] >= 3.0
                ):
                    task["updated"] = self.now_fn()
                    self.task_service.save(task)
                    progress_state.update(last_saved=now_monotonic, last_percent=percent)

            def document_progress(done, total):
                total = max(1, int(total or 0))
                percent = 5 + int(60 * min(done, total) / total)
                update_progress(
                    percent, "document_extraction",
                    f"解析 PDF 页 {done}/{total}",
                )
            try:
                input_path = self.files_dir / source["stored"]
                source["diagnostics"]["input"]["size_bytes"] = input_path.stat().st_size
                stage_started = perf_counter()
                prepared = self.prepare_fn(
                    input_path,
                    extract_fn=self.extract_fn,
                    progress_callback=document_progress,
                )
                pages = prepared.pages
                source["navigation"] = prepared.navigation
                source["candidate_regions"] = prepared.candidate_regions
                source["quality_report"] = prepared.quality_report
                source["diagnostics"]["input"] = self.file_diagnostics_fn(input_path, pages)
                timings["document_extraction_seconds"] = round(perf_counter() - stage_started, 3)
                update_progress(65, "document_extraction", "文档解析完成", force=True)
                source["sha256"] = source["diagnostics"]["input"].get("sha256")
                meta = self.metadata_fn(source["name"], pages)
                source.update(meta)
                stage_started = perf_counter()
                generic = generic_pipeline.run(source=source, meta=meta, prepared=prepared)
                attach_generic_extraction(source, generic)
                project_extraction_metadata(source, generic)
                timings["generic_extraction_seconds"] = round(perf_counter() - stage_started, 3)
                update_progress(75, "generic_extraction", "主表事实提取完成", force=True)
                note_facts: list[Any] = []
                note_fact_diagnostics: dict[str, Any] = {}
                if not extraction_mode:
                    stage_started = perf_counter()
                    main_facts = [
                        fact for fact in generic.facts
                        if str(fact.evidence.get("statement_type") or "") not in {"附注"}
                    ]
                    note_facts, note_fact_diagnostics = self.note_fact_producer(
                        pages=pages,
                        source=source,
                        meta=meta,
                        terminology=terminology,
                        main_facts=main_facts,
                        note_rules=note_rules,
                        presentation_rules=presentation_rules,
                    )
                    timings["note_fact_production_seconds"] = round(perf_counter() - stage_started, 3)
                    source["diagnostics"]["note_fact_producer"] = note_fact_diagnostics
                    update_progress(88, "note_facts", "附注事实生产完成", force=True)
                main_facts = [
                    fact for fact in generic.facts
                    if str(fact.evidence.get("statement_type") or "") not in {"附注"}
                ]
                note_pending = list(note_fact_diagnostics.get("pending_items") or [])
                collection = FactCollection(
                    facts=[*main_facts, *note_facts],
                    pending=[*generic.pending_items, *note_pending],
                    diagnostics={
                        **dict(generic.diagnostics),
                        "main_fact_count": len(main_facts),
                        "note_pending_count": len(note_pending),
                        "note_fact_producer": note_fact_diagnostics,
                    },
                )
                producer = self.producer_factory(terminology)
                stage_started = perf_counter()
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
                timings["data_organizer_and_persist_seconds"] = round(perf_counter() - stage_started, 3)
                source["status"] = "done"
                update_progress(100, "done", "解析完成", force=True)
                if file_log is not None:
                    file_log.emit("run.file_finished", data={"status": "done"},
                                  duration_seconds=perf_counter() - source_started)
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
                navigation = source.get("navigation") or {}
                source["diagnostics"]["navigation"] = {
                    "status": navigation.get("status"),
                    "toc_pages": list(navigation.get("toc_pages") or []),
                    "targets": [
                        {
                            key: target.get(key)
                            for key in (
                                "name", "pdf_start_page", "pdf_end_page",
                                "status", "mapping_method",
                            )
                        }
                        for target in navigation.get("targets", [])
                    ],
                    "ocr": dict(navigation.get("ocr") or {}),
                    "note_coverage": envelope.coverage.get("note_coverage", {}),
                }
                source["diagnostics"]["organizer"] = envelope.diagnostics.get("organizer", {})
                timings["source_total_seconds"] = round(perf_counter() - source_started, 3)
                source["diagnostics"]["timings"] = timings
            except Exception as exc:
                if file_log is not None:
                    file_log.child(stage=current_stage).error(exc, code="PROCESSING_FAILED")
                if self.error_callback is not None:
                    try:
                        self.error_callback(exc, str(source.get("id") or ""))
                    except Exception:
                        pass
                source["status"] = "failed"
                source["error"] = str(exc)[:500]
                update_progress(100, "failed", "解析失败", force=True)
                if file_log is not None:
                    file_log.emit("run.file_finished", data={"status": "failed",
                                                         "error_code": "PROCESSING_FAILED"},
                                  duration_seconds=perf_counter() - source_started)
                source["diagnostics"]["error"] = source["error"]
                timings["source_total_seconds"] = round(perf_counter() - source_started, 3)
                source["diagnostics"]["timings"] = timings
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
                "amount_facts": sum(
                    len(source.get("result_envelope", {}).get("facts", []))
                    for source in task["files"]
                ),
                "pending_items": sum(
                    (source.get("generic_extraction") or {}).get("counts", {}).get("pending_items", 0)
                    for source in task["files"]
                ),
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
