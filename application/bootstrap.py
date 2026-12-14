"""Shared application composition root for Web and batch runtimes."""
from __future__ import annotations

import hashlib
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
import threading
from unittest.mock import patch

from audit_core import TerminologyStore
from audit_core.extraction import document as document_module
from audit_core.extraction import navigation as navigation_module
from audit_core.extraction.document import extract_document
from audit_core.extraction.providers import build_provider_registry
from audit_core.extractor import GenericExtractionPipeline
from audit_core.extraction.tesseract_budget import (
    OcrBackpressureState,
    TesseractProcessBudget,
)

from application.processing_service import ProcessingService, runtime_diagnostics
from application.task_service import TaskService, now
from application.processing_scheduler import SchedulerConfig, load_scheduler_config
from application.query_service import QueryService
from application.review_service import ReviewService
from application.extraction_service import ExtractionService
from application.export_service import ExportService
from observability import LoggingFactory
from presentation.rule_catalog import load_rules


ROOT = Path(__file__).resolve().parents[1]


def assemble_batch(*, root: Path, logging: LoggingFactory | None = None):
    from application.batch_service import BatchService
    return BatchService(root=root, logging_factory=logging or LoggingFactory())


def assemble_task_processing(*, root: Path, data_dir: Path, files_dir: Path,
                             tasks_dir: Path, version: str, terminology: Any,
                             extract_fn: Callable, diagnostics_fn: Callable,
                             now_fn: Callable[[], str], lock: threading.RLock | None = None,
                             file_diagnostics_fn: Callable | None = None,
                             metadata_fn: Callable | None = None,
                             process_budget: TesseractProcessBudget | None = None,
                             backpressure: OcrBackpressureState | None = None,
                             cancel: Callable[[], bool] | None = None,
                             retry_policy: dict[str, Any] | None = None,
                             ) -> tuple[TaskService, ProcessingService]:
    task = TaskService(tasks_dir, current_version=version, lock=lock)
    processing = ProcessingService(
        task_service=task, files_dir=files_dir, root=root, data_dir=data_dir,
        application_version=version, terminology=terminology, extract_fn=extract_fn,
        file_diagnostics_fn=file_diagnostics_fn, metadata_fn=metadata_fn,
        runtime_diagnostics_fn=diagnostics_fn, now_fn=now_fn,
        process_budget=process_budget, backpressure=backpressure, cancel=cancel,
        retry_policy=retry_policy)
    return task, processing


@dataclass
class WebServices:
    task: TaskService
    processing: ProcessingService
    query: QueryService
    review: ReviewService
    extraction: ExtractionService
    export: ExportService
    batch: BatchService
    logging: LoggingFactory
    rules: list[dict[str, Any]]
    process_budget: TesseractProcessBudget
    backpressure: OcrBackpressureState
    scheduler_config: SchedulerConfig


def assemble_web(*, root: Path, data_dir: Path, files_dir: Path, tasks_dir: Path,
                 template: Path, version: str, terminology: Any,
                 terminology_overlay: Path, lock: threading.RLock,
                 extract_fn: Callable, file_diagnostics_fn: Callable,
                 metadata_fn: Callable, now_fn: Callable[[], str],
                 process_budget: TesseractProcessBudget | None = None,
                 backpressure: OcrBackpressureState | None = None,
                 ) -> WebServices:
    scheduler_config = load_scheduler_config(root)
    process_budget = process_budget or TesseractProcessBudget(
        capacity=scheduler_config.max_global_ocr_processes
    )
    backpressure = backpressure or OcrBackpressureState(
        timeout_threshold=scheduler_config.global_timeout_threshold,
        cooldown_seconds=scheduler_config.global_cooldown_seconds,
    )
    task, processing = assemble_task_processing(
        root=root, data_dir=data_dir, files_dir=files_dir, tasks_dir=tasks_dir,
        version=version, terminology=terminology, extract_fn=extract_fn,
        diagnostics_fn=lambda: runtime_diagnostics(version), now_fn=now_fn,
        lock=lock, file_diagnostics_fn=file_diagnostics_fn, metadata_fn=metadata_fn,
        process_budget=process_budget, backpressure=backpressure,
        retry_policy={
            "timeout_retry_attempts": scheduler_config.timeout_retry_attempts,
            "timeout_backoff_seconds": list(scheduler_config.timeout_backoff_seconds),
            "small_batch_max_targets": scheduler_config.small_batch_max_targets,
        })
    task.terminology_loader = lambda: TerminologyStore.load(
        root / "config" / "terminology.default.json", terminology_overlay)
    logging = LoggingFactory()
    rules = load_rules(template)
    return WebServices(
        task=task, processing=processing, query=QueryService(current_version=version),
        review=ReviewService(), extraction=ExtractionService(current_version=version),
        export=ExportService(root=root, template=template, current_version=version,
                             now=now_fn, rules=rules),
        batch=assemble_batch(root=root, logging=logging), logging=logging, rules=rules,
        process_budget=process_budget, backpressure=backpressure,
        scheduler_config=scheduler_config)


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _app_version(root: Path) -> str:
    try:
        return (root / "VERSION").read_text(encoding="utf-8-sig").strip() or "development"
    except OSError:
        return "development"


def _extract_without_ocr(path: Path, progress_callback=None):
    unavailable = (None, 0.0, "ocr-unavailable", [])
    with ExitStack() as stack:
        stack.enter_context(patch.object(document_module, "_ocr_page", return_value=unavailable))
        stack.enter_context(patch.object(navigation_module, "_ocr_page", return_value=unavailable))
        return extract_document(path, progress_callback=progress_callback)


@dataclass
class AuditRuntime:
    root: Path
    work_dir: Path
    files_dir: Path
    tasks_dir: Path
    config_dir: Path
    application_version: str
    pipeline_version: str
    terminology: Any
    task_service: TaskService
    processing_service: ProcessingService
    runtime_diagnostics: dict[str, Any] = field(default_factory=dict)
    terminology_digest: str = ""
    grammar_hash: str = ""
    note_rules_hash: str = ""
    present_rules_hash: str = ""
    extraction_policy_hash: str = ""
    provider_diagnostics: dict[str, Any] = field(default_factory=dict)
    ocr_enabled: bool = True
    ocr_available: bool = False
    ocr_languages: tuple[str, ...] = ()


def assemble_runtime(
    *,
    work_dir: str | Path,
    terminology_overlay_path: str | Path | None = None,
    ocr_enabled: bool = True,
    root: str | Path | None = None,
    application_version: str | None = None,
    now_fn: Callable[[], str] = now,
) -> AuditRuntime:
    root_path = Path(root) if root else ROOT
    work = Path(work_dir)
    files_dir = work / "files"
    tasks_dir = work / "tasks"
    config_dir = work / "config"
    for directory in (files_dir, tasks_dir, config_dir):
        directory.mkdir(parents=True, exist_ok=True)
    version = application_version or _app_version(root_path)
    terminology = TerminologyStore.load(
        root_path / "config" / "terminology.default.json",
        Path(terminology_overlay_path) if terminology_overlay_path
        else config_dir / "terminology.overrides.json",
    )
    extract_fn = extract_document if ocr_enabled else _extract_without_ocr
    scheduler_config = load_scheduler_config(root_path)
    process_budget = TesseractProcessBudget(
        capacity=scheduler_config.max_global_ocr_processes
    )
    backpressure = OcrBackpressureState(
        timeout_threshold=scheduler_config.global_timeout_threshold,
        cooldown_seconds=scheduler_config.global_cooldown_seconds,
    )
    task_service, processing_service = assemble_task_processing(
        root=root_path, data_dir=work, files_dir=files_dir, tasks_dir=tasks_dir,
        version=version, terminology=terminology, extract_fn=extract_fn,
        diagnostics_fn=lambda: runtime_info, now_fn=now_fn,
        process_budget=process_budget, backpressure=backpressure,
        retry_policy={
            "timeout_retry_attempts": scheduler_config.timeout_retry_attempts,
            "timeout_backoff_seconds": list(scheduler_config.timeout_backoff_seconds),
            "small_batch_max_targets": scheduler_config.small_batch_max_targets,
        })
    task_service.terminology_loader = lambda: terminology
    runtime_info = runtime_diagnostics(version)
    provider_registry = build_provider_registry(terminology=terminology)
    runtime_info["providers"] = provider_registry.to_diagnostics()
    tesseract = dict(runtime_info.get("tesseract") or {})
    languages = tuple(str(item) for item in tesseract.get("languages") or ())
    note_rules = root_path / "config" / "note_aliases.json"
    presentation_rules = root_path / "config" / "presentation_rules.json"
    grammar = root_path / "config" / "generic_table_grammar.json"
    extraction_policy = root_path / "config" / "extraction_policy.json"
    return AuditRuntime(
        root=root_path,
        work_dir=work,
        files_dir=files_dir,
        tasks_dir=tasks_dir,
        config_dir=config_dir,
        application_version=version,
        pipeline_version=GenericExtractionPipeline.version,
        terminology=terminology,
        task_service=task_service,
        processing_service=processing_service,
        runtime_diagnostics=runtime_info,
        terminology_digest=str(getattr(terminology, "digest", "") or ""),
        grammar_hash=_digest(grammar) if grammar.is_file() else "",
        note_rules_hash=_digest(note_rules) if note_rules.is_file() else "",
        present_rules_hash=_digest(presentation_rules) if presentation_rules.is_file() else "",
        extraction_policy_hash=_digest(extraction_policy) if extraction_policy.is_file() else "",
        provider_diagnostics=provider_registry.to_diagnostics(),
        ocr_enabled=ocr_enabled,
        ocr_available=bool(tesseract.get("installed")),
        ocr_languages=languages,
    )


__all__ = ["AuditRuntime", "assemble_runtime"]
