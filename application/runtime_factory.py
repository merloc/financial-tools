"""Internal runtime assembly for the public audit facade.

This module is intentionally outside the public API.  It is the only batch
path component that knows how TaskService and ProcessingService are built,
which lets the extraction chain be refactored without changing the facade.
"""
from __future__ import annotations

import hashlib
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from audit_core import TerminologyStore
from audit_core.extraction import document as document_module
from audit_core.extraction import navigation as navigation_module
from audit_core.extraction.document import extract_document
from audit_core.extraction.providers import build_provider_registry
from audit_core.extractor import GenericExtractionPipeline

from application.processing_service import ProcessingService, runtime_diagnostics
from application.task_service import TaskService, now


ROOT = Path(__file__).resolve().parents[1]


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


def build_runtime(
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
    task_service = TaskService(tasks_dir, current_version=version)
    task_service.terminology_loader = lambda: terminology
    runtime_info = runtime_diagnostics(version)
    provider_registry = build_provider_registry(terminology=terminology)
    runtime_info["providers"] = provider_registry.to_diagnostics()
    extract_fn = extract_document if ocr_enabled else _extract_without_ocr
    processing_service = ProcessingService(
        task_service=task_service,
        files_dir=files_dir,
        root=root_path,
        data_dir=work,
        application_version=version,
        terminology=terminology,
        extract_fn=extract_fn,
        runtime_diagnostics_fn=lambda: runtime_info,
        now_fn=now_fn,
    )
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


__all__ = ["AuditRuntime", "build_runtime"]
