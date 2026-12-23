"""Stable task orchestration entry point for processing stages."""
from __future__ import annotations

import os
from typing import Any
from pathlib import Path
from time import perf_counter

from audit_core.contracts.results import ReviewDecision, UnifiedResultEnvelope
from application.task_service import default_progress
from .progress import ProgressRecorder


class ProcessingCoordinator:
    def __init__(self, service: Any) -> None:
        self.service = service

    def __getattr__(self, name: str) -> Any:
        return getattr(self.service, name)

    def run(self, task_id: str, terminology: Any | None = None) -> dict[str, Any]:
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
            self.persistence.save(task)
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
            timings: dict[str, float] = {}
            recorder = ProgressRecorder(task=task, source=source, save=self.persistence.save,
                                        now_fn=self.now_fn, log=file_log)
            update_progress = recorder.update

            def document_progress(done, total):
                total = max(1, int(total or 0))
                percent = 5 + int(30 * min(done, total) / total)
                update_progress(
                    percent, "document_extraction",
                    f"解析 PDF 页 {done}/{total}",
                    substage="document_read", completed=done, total=total,
                )
            try:
                ext = Path(source["stored"]).suffix.lower()
                engine_pref = os.environ.get("AUDIT_ENGINE", "v2").strip().lower()
                use_v2 = False
                routing_reason = "engine_override_v1" if engine_pref == "v1" else "unsupported_extension"
                if not extraction_mode and engine_pref != "v1":
                    if ext == ".docx":
                        use_v2 = True
                        routing_reason = "docx_native"
                    elif ext == ".pdf":
                        from audit_v2.adapters.pdf_reader import is_vector_text_pdf_for_v2

                        use_v2, routing_reason = is_vector_text_pdf_for_v2(self.files_dir / source["stored"])
                elif extraction_mode:
                    routing_reason = "extraction_mode"
                source["diagnostics"]["v2_routing"] = {
                    "engine": "v2" if use_v2 else "v1",
                    "reason": routing_reason,
                }
                ran_v2_ok = False
                if use_v2:
                    from audit_v2.integration.envelope_adapter import (
                        audit_result_to_envelope,
                        populate_v2_source_diagnostics,
                    )
                    from audit_v2.pipeline import run_audit_v2

                    stage_started = perf_counter()
                    label = "V2 原生 PDF 矢量解析" if ext == ".pdf" else "V2 原生 DOCX 结构解析"
                    update_progress(15, "document_extraction", label, force=True)
                    v2_result = run_audit_v2(self.files_dir / source["stored"])
                    timings["v2_audit_seconds"] = v2_result.elapsed_seconds
                    if (
                        ext == ".pdf"
                        and int(v2_result.structure_summary.get("main_logical_tables") or 0) == 0
                        and not v2_result.checks
                    ):
                        source["diagnostics"]["v2_routing"] = {
                            "engine": "v1",
                            "reason": "v2_empty_fallback",
                        }
                    else:
                        update_progress(60, "analysis", "V2 生成 L1/L2/L3 勾稽结果", force=True)
                        populate_v2_source_diagnostics(source, v2_result)
                        envelope = audit_result_to_envelope(
                            v2_result, source=source, previous_reviews=previous_reviews,
                        )
                        self.persistence.envelope(source, envelope)
                        timings["data_organizer_and_persist_seconds"] = round(perf_counter() - stage_started, 3)
                        ran_v2_ok = True
                if not ran_v2_ok:
                    extracted = self.extraction_stage.run(
                        source, generic_pipeline, timings, document_progress, update_progress,
                        emitter=file_log.child(component="extraction", stage="generic_extraction")
                        if file_log is not None else None)
                    collection = self.fact_stage.run(
                        source=source, extracted=extracted, extraction_mode=extraction_mode,
                        terminology=terminology, note_rules=note_rules,
                        presentation_rules=presentation_rules, timings=timings,
                        progress=update_progress,
                        document_path=self.files_dir / source["stored"])
                    stage_started = perf_counter()
                    envelope = self.analysis_stage.run(
                        task=task, source=source, collection=collection, generic=extracted.generic,
                        terminology=terminology, extraction_mode=extraction_mode,
                        application_version=self.application_version, previous_reviews=previous_reviews,
                        emitter=file_log.child(component="analysis", stage="analysis")
                        if file_log is not None else None,
                        progress=update_progress)
                    self.persistence.envelope(source, envelope)
                    timings["data_organizer_and_persist_seconds"] = round(perf_counter() - stage_started, 3)
                if not extraction_mode and not envelope.checks:
                    if envelope.facts:
                        source["analysis_warning"] = (
                            "已生成 AmountFact，但未形成可执行的 L1/L2/L3 候选；"
                            "请查看层级结构缺口和无法核对原因。"
                        )
                    else:
                        source["analysis_warning"] = (
                            "未解析出可进入 FactBook 的金额事实；"
                            "请检查金额原文、来源定位和冲突状态。"
                        )
                timings["source_total_seconds"] = round(perf_counter() - source_started, 3)
                self.persistence.diagnostics(source, envelope, timings)
                source["status"] = "done"
                update_progress(
                    100, "done", "解析完成", force=True, persist=False,
                )
                if file_log is not None:
                    file_log.emit("processing.file_finished", data={"status": "done"},
                                  duration_seconds=perf_counter() - source_started)
            except Exception as exc:
                if file_log is not None:
                    file_log.child(stage=recorder.stage).error(exc, code="PROCESSING_FAILED")
                if self.error_callback is not None:
                    try:
                        self.error_callback(exc, str(source.get("id") or ""))
                    except Exception:
                        pass
                source["status"] = "failed"
                source["error"] = str(exc)[:500]
                update_progress(100, "failed", "解析失败", force=True)
                if file_log is not None:
                    file_log.emit("processing.file_finished", data={"status": "failed",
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
                self.persistence.envelope(source, failed_envelope)
                if "page_extraction" not in source["diagnostics"].get("input", {}):
                    try:
                        source["diagnostics"]["input"] = self.file_diagnostics_fn(
                            self.files_dir / source["stored"]
                        )
                    except OSError:
                        pass
            statuses = [source["status"] for source in task["files"]]
            task["status"] = (
                "complete" if all(status == "done" for status in statuses)
                else "processing"
                if any(status in ("queued", "processing") for status in statuses)
                else "partial"
            )
            task["updated"] = self.now_fn()
            self.persistence.save(task)
        if task["status"] == "processing":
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
        self.persistence.save(task)
        return task

