"""Document preparation and generic main-statement extraction."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any, Callable
from collections import Counter

from audit_core.extraction.methods import OCR_METHODS, UNREADABLE
from observability.contracts import LogEmitter, LogLevel, emit_safely


@dataclass
class ExtractionOutput:
    pages: list[dict[str, Any]]
    meta: dict[str, Any]
    generic: Any


class DocumentExtractionStage:
    def __init__(self, *, files_dir: Path, prepare_fn: Callable, extract_fn: Callable,
                 file_diagnostics_fn: Callable, metadata_fn: Callable,
                 attach_generic: Callable, project_generic: Callable,
                 process_budget: Any | None = None,
                 backpressure: Any | None = None,
                 cancel: Callable[[], bool] | None = None,
                 retry_policy: dict[str, Any] | None = None) -> None:
        self.files_dir = files_dir
        self.prepare_fn = prepare_fn
        self.extract_fn = extract_fn
        self.file_diagnostics_fn = file_diagnostics_fn
        self.metadata_fn = metadata_fn
        self.attach_generic = attach_generic
        self.project_generic = project_generic
        self.process_budget = process_budget
        self.backpressure = backpressure
        self.cancel = cancel
        self.retry_policy = dict(retry_policy or {})

    def run(self, source: dict[str, Any], pipeline: Any, timings: dict[str, float],
            document_progress: Callable, progress: Callable,
            emitter: LogEmitter | None = None) -> ExtractionOutput:
        input_path = self.files_dir / source["stored"]
        source["diagnostics"]["input"]["size_bytes"] = input_path.stat().st_size
        started = perf_counter()
        prepare_kwargs = {
            "extract_fn": self.extract_fn,
            "progress_callback": document_progress,
            "stage_progress": self._preparation_progress(progress),
        }
        if self.process_budget is not None:
            prepare_kwargs["process_budget"] = self.process_budget
        if self.backpressure is not None:
            prepare_kwargs["backpressure"] = self.backpressure
        if self.cancel is not None:
            prepare_kwargs["cancel"] = self.cancel
        if self.retry_policy:
            prepare_kwargs["retry_policy"] = self.retry_policy
        prepared = self.prepare_fn(input_path, **prepare_kwargs)
        pages = prepared.pages
        methods = Counter(str(page.get("method") or "unknown") for page in pages)
        emit_safely(emitter, "extraction.document_opened", data={
            "page_count": len(pages),
            "readable_pages": len(pages) - methods.get(UNREADABLE, 0),
            "ocr_pages": sum(methods.get(method, 0) for method in OCR_METHODS),
            "unreadable_pages": methods.get(UNREADABLE, 0)})
        plan = dict(prepared.ocr_plan or {})
        targets = plan.get("requests") or plan.get("targets") or []
        if targets:
            emit_safely(emitter, "extraction.ocr_target_planned", data={
                "ocr_target_count": len(targets), "ocr_batch_count": len(plan.get("batches") or [])})
        if plan.get("batches") or plan.get("executed") or plan.get("failed"):
            emit_safely(emitter, "extraction.ocr_batch_finished", data={
                "ocr_executed_count": len(plan.get("executed") or []),
                "ocr_failed_count": len(plan.get("failed") or []),
                "ocr_batch_count": len(plan.get("batches") or []),
                "ocr_accepted_count": sum(bool(item.get("accepted")) for item in plan.get("executed") or []),
                "ocr_numeric_gain": sum(int(item.get("numeric_gain") or 0) for item in plan.get("executed") or []),
                "ocr_timeout_count": int((plan.get("execution") or {}).get("timeout_count") or 0),
                "ocr_retry_count": int((plan.get("execution") or {}).get("retry_count") or 0),
            }, duration_seconds=float((plan.get("execution") or {}).get("duration_seconds") or 0))
        if emitter is not None:
            for index, page in enumerate(pages):
                if index % 20 == 0:
                    emit_safely(emitter, "extraction.page_sample", level=LogLevel.DEBUG,
                                data={"page": page.get("page") or index + 1,
                                      "method": str(page.get("method") or "unknown")})
        source["navigation"] = prepared.navigation
        source["candidate_regions"] = prepared.candidate_regions
        source["quality_report"] = prepared.quality_report
        source["diagnostics"]["input"] = self.file_diagnostics_fn(input_path, pages)
        timings["document_extraction_seconds"] = round(perf_counter() - started, 3)
        progress(65, "document_extraction", "文档解析完成", force=True)
        source["sha256"] = source["diagnostics"]["input"].get("sha256")
        meta = self.metadata_fn(source["name"], pages)
        source.update(meta)
        started = perf_counter()
        progress(
            66, "generic_extraction", "正在提取主表事实",
            substage="generic_extraction_start", force=True,
        )
        generic = pipeline.run(source=source, meta=meta, prepared=prepared, emitter=emitter)
        self.attach_generic(source, generic)
        self.project_generic(source, generic)
        timings["generic_extraction_seconds"] = round(perf_counter() - started, 3)
        progress(
            75, "generic_extraction", "主表事实提取完成",
            substage="generic_extraction_complete", force=True,
        )
        return ExtractionOutput(pages, meta, generic)

    @staticmethod
    def _preparation_progress(progress: Callable) -> Callable[[dict[str, Any]], None]:
        def report(event: dict[str, Any]) -> None:
            substage = str(event.get("stage") or "document_extraction")
            label = str(event.get("label") or "文档解析")
            completed = event.get("completed")
            total = event.get("total")
            ratio = 0.0
            if isinstance(completed, int) and isinstance(total, int) and total > 0:
                ratio = max(0.0, min(1.0, completed / total))
            if substage == "document_read":
                percent = 5 + int(30 * ratio)
            elif substage == "navigation":
                percent = 36
            elif substage == "coverage":
                percent = 37
            elif substage == "ocr_planning":
                percent = 38
            elif substage == "ocr_execution":
                percent = 38 + int(24 * ratio)
            elif substage == "ocr_reanalysis":
                percent = 63
            elif substage == "ocr_follow_up":
                percent = 54 + int(9 * ratio)
            elif substage == "document_finalize":
                percent = 64
            else:
                percent = 35
            progress(
                percent, "document_extraction", label, substage=substage,
                completed=completed if isinstance(completed, int) else None,
                total=total if isinstance(total, int) else None,
            )
        return report
