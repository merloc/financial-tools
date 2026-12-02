"""Document preparation and generic main-statement extraction."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any, Callable


@dataclass
class ExtractionOutput:
    pages: list[dict[str, Any]]
    meta: dict[str, Any]
    generic: Any


class DocumentExtractionStage:
    def __init__(self, *, files_dir: Path, prepare_fn: Callable, extract_fn: Callable,
                 file_diagnostics_fn: Callable, metadata_fn: Callable,
                 attach_generic: Callable, project_generic: Callable) -> None:
        self.files_dir = files_dir
        self.prepare_fn = prepare_fn
        self.extract_fn = extract_fn
        self.file_diagnostics_fn = file_diagnostics_fn
        self.metadata_fn = metadata_fn
        self.attach_generic = attach_generic
        self.project_generic = project_generic

    def run(self, source: dict[str, Any], pipeline: Any, timings: dict[str, float],
            document_progress: Callable, progress: Callable) -> ExtractionOutput:
        input_path = self.files_dir / source["stored"]
        source["diagnostics"]["input"]["size_bytes"] = input_path.stat().st_size
        started = perf_counter()
        prepared = self.prepare_fn(input_path, extract_fn=self.extract_fn,
                                   progress_callback=document_progress)
        pages = prepared.pages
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
        generic = pipeline.run(source=source, meta=meta, prepared=prepared)
        self.attach_generic(source, generic)
        self.project_generic(source, generic)
        timings["generic_extraction_seconds"] = round(perf_counter() - started, 3)
        progress(75, "generic_extraction", "主表事实提取完成", force=True)
        return ExtractionOutput(pages, meta, generic)
