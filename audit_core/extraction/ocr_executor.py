"""Batch execution of OCR targets with deterministic task-to-result mapping."""
from __future__ import annotations

import io
import os
import threading
import time
from concurrent.futures import as_completed, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import pymupdf as fitz
from PIL import Image

from audit_core.extraction import document as document_module
from audit_core.extraction.coverage import load_extraction_policy
from audit_core.extraction.evidence import fuse_page_evidence
from audit_core.extraction.ocr_tasks import OcrResult, OcrTarget
from audit_core.extraction.tesseract_budget import (
    OcrBackpressureState,
    TesseractProcessBudget,
)
from audit_core.extraction.tesseract_runner import run_tesseract

_RENDER_LOCK = threading.Lock()


def _sanitize_languages(requested: str, available: set[str]) -> str:
    parts = [item for item in str(requested or "").split("+") if item]
    selected = [item for item in parts if item in available]
    if selected:
        return "+".join(selected)
    if "chi_sim" in available:
        return "chi_sim+eng" if "eng" in available else "chi_sim"
    if "chi_tra" in available:
        return "chi_tra+eng" if "eng" in available else "chi_tra"
    return "eng" if "eng" in available else ""


def _render_target(document: fitz.Document, target: dict[str, Any]) -> tuple[Image.Image, fitz.Rect]:
    number = int(target["page"])
    if number < 1 or number > len(document):
        raise ValueError(f"page_out_of_range:{number}")
    page = document[number - 1]
    clip = fitz.Rect(target["bbox"]) if target.get("bbox") else page.rect
    scale = float(target.get("resolution_scale") or 2.0)
    pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, clip=clip)
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    return image, clip


def _parse_tsv_page(output: bytes, page_index: int, clip: fitz.Rect,
                    scale: float, method: str) -> tuple[str, float, list[dict[str, Any]]]:
    words: list[dict[str, Any]] = []
    line_groups: dict[tuple[str, ...], list[str]] = {}
    scores: list[float] = []
    rows = output.decode("utf-8", errors="replace").splitlines()
    for row in rows[1:]:
        fields = row.split("\t", 11)
        if len(fields) != 12:
            continue
        try:
            page_number = int(fields[1])
            level = int(fields[0])
        except ValueError:
            continue
        if page_number != page_index + 1 or level != 5 or not fields[11].strip():
            continue
        try:
            confidence = float(fields[10]) / 100.0
        except ValueError:
            confidence = 0.0
        left, top, width, height = map(int, fields[6:10])
        scores.append(confidence)
        key = tuple(fields[2:6])
        line_groups.setdefault(key, []).append(fields[11])
        words.append({
            "text": fields[11],
            "bbox": [
                float(clip.x0) + left / scale, float(clip.y0) + top / scale,
                float(clip.x0) + (left + width) / scale, float(clip.y0) + (top + height) / scale,
            ],
            "block": fields[2], "line": list(key), "confidence": round(confidence, 3),
            "source": "ocr", "method": method,
        })
    text = "\n".join(" ".join(tokens) for tokens in line_groups.values())
    confidence = sum(scores) / len(scores) if scores else 0.0
    return text, confidence, words


def _run_tesseract_batch(document: fitz.Document, targets: list[dict[str, Any]], *,
                         language: str, psm: int,
                         process_budget: TesseractProcessBudget | None = None,
                         backpressure: OcrBackpressureState | None = None,
                         cancel=None) -> list[OcrResult]:
    images: list[Image.Image] = []
    clips: list[fitz.Rect] = []
    scales: list[float] = []
    # PyMuPDF documents are not guaranteed thread-safe.  Rendering is serialized
    # while Tesseract processes may run concurrently on already rendered payloads.
    with _RENDER_LOCK:
        for target in targets:
            image, clip = _render_target(document, target)
            images.append(image)
            clips.append(clip)
            scales.append(float(target.get("resolution_scale") or 2.0))
    if not images:
        return []
    stream = io.BytesIO()
    images[0].save(
        stream, format="TIFF", save_all=True, append_images=images[1:],
        compression="tiff_deflate" if len(images) > 1 else "raw",
    )
    payload = stream.getvalue()
    executable, data_dir, available = document_module.tesseract_runtime()
    if not executable or not data_dir:
        return [
            OcrResult(target_id=str(target["target_id"]), page=int(target["page"]),
                      bbox=list(target["bbox"]) if target.get("bbox") else None,
                      text="", confidence=0.0, method="ocr-unavailable", words=[],
                      error="ocr_unavailable")
            for target in targets
        ]
    selected_language = _sanitize_languages(language, set(available))
    if not selected_language:
        return [
            OcrResult(target_id=str(target["target_id"]), page=int(target["page"]),
                      bbox=list(target["bbox"]) if target.get("bbox") else None,
                      text="", confidence=0.0, method="ocr-unavailable", words=[],
                      error="language_unavailable")
            for target in targets
        ]
    try:
        timeout = max(30, float(os.environ.get("ANNUAL_CHECK_OCR_TIMEOUT_SECONDS", "180")))
    except ValueError:
        timeout = 180
    started = time.perf_counter()
    result = run_tesseract(
        [executable, "stdin", "stdout", "--tessdata-dir", data_dir,
         "-l", selected_language, "--psm", str(psm), "--dpi", "200", "tsv"],
        payload=payload,
        timeout=timeout,
        process_budget=process_budget,
        backpressure=backpressure,
        cancel=cancel,
        metadata={
            "source": "ocr_batch",
            "batch_id": str(targets[0].get("batch_id") or ""),
            "target_count": len(targets),
        },
    )
    elapsed = result.duration_seconds
    if not result.ok:
        error = result.error or result.stderr.decode("utf-8", errors="replace")[-500:]
        return [
            OcrResult(target_id=str(target["target_id"]), page=int(target["page"]),
                      bbox=list(target["bbox"]) if target.get("bbox") else None,
                      text="", confidence=0.0, method="ocr-failed", words=[],
                      duration_seconds=elapsed,
                      error=error or f"returncode:{result.returncode}")
            for target in targets
        ]
    results = []
    for index, target in enumerate(targets):
        text, confidence, words = _parse_tsv_page(
            result.stdout, index, clips[index], scales[index], "ocr-batch",
        )
        results.append(OcrResult(
            target_id=str(target["target_id"]), page=int(target["page"]),
            bbox=list(target["bbox"]) if target.get("bbox") else None,
            text=text, confidence=confidence, method="ocr-batch", words=words,
            duration_seconds=elapsed / max(1, len(targets)),
            batch_id=str(target.get("batch_id") or ""),
        ))
    return results


def execute_ocr_graph(
    path: str | Path,
    pages: list[dict[str, Any]],
    graph: dict[str, Any],
    *,
    ocr_page: Callable[[int], tuple[str, float, str, list[dict[str, Any]]]] | None = None,
    policy: dict[str, Any] | None = None,
    process_budget: TesseractProcessBudget | None = None,
    backpressure: OcrBackpressureState | None = None,
    cancel=None,
    progress: Callable[[dict[str, Any]], None] | None = None,
    retry_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one planned graph and fuse all task results back by target id."""
    retry_policy = dict(retry_policy or {})

    def run_batch(document: fitz.Document, targets: list[dict[str, Any]], *,
                  language: str, psm: int) -> list[OcrResult]:
        nonlocal retry_count, timeout_count
        kwargs: dict[str, Any] = {"language": language, "psm": psm}
        if process_budget is not None:
            kwargs["process_budget"] = process_budget
        if backpressure is not None:
            kwargs["backpressure"] = backpressure
        if cancel is not None:
            kwargs["cancel"] = cancel
        results = _run_tesseract_batch(document, targets, **kwargs)
        if not any(result.error and "timed out" in result.error.lower() for result in results):
            return results
        timeout_count += 1
        attempts = max(0, int(retry_policy.get("timeout_retry_attempts", 0)))
        if attempts <= 0:
            return results
        backoffs = list(retry_policy.get("timeout_backoff_seconds") or [15])
        for attempt in range(attempts):
            if cancel is not None and cancel():
                return results
            delay = float(backoffs[min(attempt, len(backoffs) - 1)] or 0)
            if delay > 0:
                time.sleep(delay)
            retry_count += 1
            limit = max(1, int(retry_policy.get("small_batch_max_targets", 2)))
            if len(targets) > limit:
                retried = []
                for index in range(0, len(targets), limit):
                    retried.extend(
                        _run_tesseract_batch(document, targets[index:index + limit], **kwargs)
                    )
                return retried
            results = _run_tesseract_batch(document, targets, **kwargs)
            if not any(result.error and "timed out" in result.error.lower() for result in results):
                return results
        return results

    retry_count = 0
    timeout_count = 0

    policy = policy or load_extraction_policy()
    batches = list(graph.get("batches") or [])
    total_targets = len(graph.get("targets") or [])
    completed_batches = 0
    completed_targets = 0
    failed_targets = 0

    def emit_progress(*, batch_id: str = "", batch_targets: int = 0,
                      batch_failed: int = 0) -> None:
        nonlocal completed_batches, completed_targets, failed_targets
        completed_batches += 1
        completed_targets += batch_targets
        failed_targets += batch_failed
        if progress is None:
            return
        try:
            progress({
                "round": int(graph.get("round_number") or 0),
                "batch_id": batch_id,
                "completed_batches": completed_batches,
                "total_batches": len(batches),
                "completed_targets": completed_targets,
                "total_targets": total_targets,
                "failed_targets": failed_targets,
            })
        except Exception:
            pass

    batch_policy = policy.get("ocr_batch") or {}
    page_by_number = {
        page.get("page", page.get("page_number")): page
        for page in pages if page.get("page", page.get("page_number")) is not None
    }
    target_by_id = {str(item["target_id"]): dict(item) for item in graph.get("targets") or []}
    results: list[OcrResult] = []
    executed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    process_starts = 0
    started = time.perf_counter()
    document = None
    try:
        if ocr_page is None and Path(path).suffix.lower() == ".pdf":
            try:
                document = fitz.open(path)
            except Exception as exc:
                graph["open_error"] = str(exc)
        batch_runs: list[tuple[dict[str, Any], list[dict[str, Any]], list[OcrResult]]] = []
        if ocr_page is None and document is not None and batches:
            max_workers = min(
                max(1, int(batch_policy.get("max_workers", 2))),
                max(1, int(batch_policy.get("max_inflight_batches", 2))),
                len(batches),
            )
            if max_workers > 1:
                prepared_runs = []
                for batch in batches:
                    targets = [target_by_id[target_id] for target_id in batch.get("target_ids") or []
                               if target_id in target_by_id]
                    if targets:
                        prepared_runs.append((batch, targets))
                future_map = {}
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    for batch, targets in prepared_runs:
                        process_starts += 1
                        future = executor.submit(
                            run_batch, document, targets,
                            language=str(batch.get("language") or ""),
                            psm=int(batch.get("psm") or 6),
                        )
                        future_map[future] = (batch, targets)
                    for future in as_completed(future_map):
                        batch, targets = future_map[future]
                        batch_results = future.result()
                        batch_runs.append((batch, targets, batch_results))
                        emit_progress(
                            batch_id=str(batch.get("batch_id") or ""),
                            batch_targets=len(targets),
                            batch_failed=sum(bool(result.error) for result in batch_results),
                        )
        for batch in batches:
            targets = [target_by_id[target_id] for target_id in batch.get("target_ids") or []
                       if target_id in target_by_id]
            if not targets:
                continue
            parallel_run = next((item for item in batch_runs if item[0] is batch), None)
            if parallel_run is not None:
                _, _, batch_results = parallel_run
            elif ocr_page is not None:
                batch_results = []
                for target in targets:
                    number = int(target["page"])
                    try:
                        text, confidence, method, words = ocr_page(number)
                    except Exception as exc:
                        batch_results.append(OcrResult(
                            target_id=str(target["target_id"]), page=number,
                            bbox=target.get("bbox"), text="", confidence=0.0,
                            method="ocr-executor-error", words=[], error=str(exc),
                        ))
                        continue
                    batch_results.append(OcrResult(
                        target_id=str(target["target_id"]), page=number,
                        bbox=target.get("bbox"), text=str(text or ""),
                        confidence=float(confidence or 0), method=str(method or "ocr"),
                        words=list(words or []),
                    ))
            elif document is not None:
                process_starts += 1
                batch_results = run_batch(
                    document, targets, language=str(batch.get("language") or ""),
                    psm=int(batch.get("psm") or 6),
                )
                failed_indices = {index for index, result in enumerate(batch_results) if result.error}
                if failed_indices and bool(batch_policy.get("single_page_fallback", True)):
                    for index in sorted(failed_indices):
                        process_starts += 1
                        single = run_batch(
                            document, [targets[index]],
                            language=str(targets[index].get("language") or batch.get("language") or ""),
                            psm=int(targets[index].get("psm") or batch.get("psm") or 6),
                        )
                        batch_results[index] = single[0]
            else:
                batch_results = [
                    OcrResult(
                        target_id=str(target["target_id"]), page=int(target["page"]),
                        bbox=target.get("bbox"), text="", confidence=0.0,
                        method="ocr-executor-unavailable", words=[],
                        error="pdf_document_unavailable",
                    )
                    for target in targets
                ]
            if parallel_run is None:
                emit_progress(
                    batch_id=str(batch.get("batch_id") or ""),
                    batch_targets=len(targets),
                    batch_failed=sum(bool(result.error) for result in batch_results),
                )
            if parallel_run is not None and document is not None:
                failed_indices = {index for index, result in enumerate(batch_results) if result.error}
                if failed_indices and bool(batch_policy.get("single_page_fallback", True)):
                    for index in sorted(failed_indices):
                        process_starts += 1
                        single = run_batch(
                            document, [targets[index]],
                            language=str(targets[index].get("language") or batch.get("language") or ""),
                            psm=int(targets[index].get("psm") or batch.get("psm") or 6),
                        )
                        batch_results[index] = single[0]
            batch["status"] = "executed" if any(result.text for result in batch_results) else "failed"
            for result in batch_results:
                result.batch_id = str(batch.get("batch_id") or "")
                if not result.text:
                    error = result.error or "ocr_empty"
                    failed.append({**target_by_id[result.target_id], "reason": error,
                                   "method": result.method, "error": result.error})
                    target_by_id[result.target_id]["status"] = "failed"
                    results.append(result)
                    continue
                page = page_by_number.get(result.page)
                if page is None:
                    failed.append({**target_by_id[result.target_id], "reason": "page_missing"})
                    target_by_id[result.target_id]["status"] = "failed"
                    results.append(result)
                    continue
                request = dict(target_by_id[result.target_id])
                diagnostic = fuse_page_evidence(
                    page, ocr_text=result.text, confidence=result.confidence,
                    method=result.method, ocr_words=result.words,
                    policy=policy, request=request,
                )
                entry = {**request, "status": "executed", "diagnostic": diagnostic,
                         "duration_seconds": round(result.duration_seconds, 3),
                         "batch_id": result.batch_id}
                if diagnostic["accepted"]:
                    executed.append(entry)
                    target_by_id[result.target_id]["status"] = "executed"
                else:
                    failed.append({**entry, "reason": "fusion_not_accepted"})
                    target_by_id[result.target_id]["status"] = "failed"
                results.append(result)
    finally:
        if document is not None:
            document.close()
    elapsed = time.perf_counter() - started
    graph["targets"] = [target_by_id[item["target_id"]] for item in graph.get("targets") or []
                        if item["target_id"] in target_by_id]
    graph["results"] = [result.to_dict() for result in results]
    graph["executed"] = executed
    graph["failed"] = failed
    graph["execution"] = {
        "batch_count": len(graph.get("batches") or []),
        "process_starts": process_starts,
        "duration_seconds": round(elapsed, 3),
        "target_count": len(target_by_id),
        "executed_count": len(executed),
        "failed_count": len(failed),
        "deferred_count": sum(item.get("status") == "deferred" for item in target_by_id.values()),
        "single_page_fallback": bool(batch_policy.get("single_page_fallback", True)),
        "timeout_count": timeout_count,
        "retry_count": retry_count,
    }
    graph["deferred_count"] = graph["execution"]["deferred_count"]
    return graph


__all__ = ["execute_ocr_graph"]
