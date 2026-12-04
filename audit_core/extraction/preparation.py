"""Shared document preparation before issuer-neutral table extraction.

The preparation layer owns file reading, TOC navigation, printed/PDF page
mapping, targeted OCR and page-level quality evidence.  It does not produce
financial facts or audit conclusions, so downstream extractors can consume a
single prepared document regardless of the original file format.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

import pymupdf as fitz

from audit_core.contracts.document import DocumentPage
from audit_core.extraction.amounts import amount_tokens
from audit_core.extraction.document import extract_document, tesseract_runtime
from audit_core.extraction.methods import OCR_METHODS, UNREADABLE
from audit_core.extraction.navigation import (
    DEFAULT_NAVIGATION_POLICY,
    TARGET_ORDER,
    locate_report,
    recover_target_pages,
)
from audit_core.extraction.coverage import analyze_document_coverage, load_extraction_policy
from audit_core.extraction.ocr_executor import execute_ocr_graph
from audit_core.extraction.ocr_probe_planner import plan_sparse_probes
from audit_core.extraction.ocr_waves import (
    OcrWaveBudget,
    annotate_graph,
    wave_counts,
)
from audit_core.extraction.ocr_tasks import (
    OcrTargetPlanner,
    PageGeometryBuilder,
    plan_ocr_graph,
)
from audit_core.extraction.scan_runs import detect_scan_runs
from audit_core.extractor.structure_tree import build_provisional_structure


@dataclass
class PreparedDocument:
    """Normalized pages plus navigation, candidate regions and quality report."""

    pages: list[dict[str, Any]]
    navigation: dict[str, Any]
    candidate_regions: list[dict[str, Any]]
    quality_report: dict[str, Any]
    page_coverage: list[dict[str, Any]] = field(default_factory=list)
    ocr_plan: dict[str, Any] = field(default_factory=dict)
    page_geometry: list[dict[str, Any]] = field(default_factory=list)
    scan_runs: list[dict[str, Any]] = field(default_factory=list)
    structure: dict[str, Any] = field(default_factory=dict)
    timings: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages": list(self.pages),
            "navigation": dict(self.navigation),
            "candidate_regions": list(self.candidate_regions),
            "quality_report": dict(self.quality_report),
            "page_coverage": list(self.page_coverage),
            "ocr_plan": dict(self.ocr_plan),
            "page_geometry": list(self.page_geometry),
            "scan_runs": list(self.scan_runs),
            "structure": dict(self.structure),
            "timings": dict(self.timings),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PreparedDocument":
        return cls(
            pages=list(data.get("pages") or []),
            navigation=dict(data.get("navigation") or {}),
            candidate_regions=list(data.get("candidate_regions") or []),
            quality_report=dict(data.get("quality_report") or {}),
            page_coverage=list(data.get("page_coverage") or []),
            ocr_plan=dict(data.get("ocr_plan") or {}),
            page_geometry=list(data.get("page_geometry") or []),
            scan_runs=list(data.get("scan_runs") or []),
            structure=dict(data.get("structure") or {}),
            timings=dict(data.get("timings") or {}),
        )


def _page_text(page: dict[str, Any]) -> str:
    return str(page.get("raw") or page.get("text") or "")


def _has_table_signal(page: dict[str, Any]) -> bool:
    text = _page_text(page)
    numeric_lines = 0
    for line in text.splitlines():
        tokens = amount_tokens(line)
        if tokens:
            numeric_lines += 1
    return bool(page.get("visual_table_evidence") or page.get("visual_tables")
                or numeric_lines >= 3)


def _page_quality(page: dict[str, Any], coverage: dict[str, Any] | None = None) -> dict[str, Any]:
    text = _page_text(page)
    method = str(page.get("method") or "unknown")
    merge = dict(page.get("ocr_merge") or {})
    token_sources = dict(page.get("token_sources") or {})
    native_text = str(page.get("original_raw") or page.get("original_text") or text)
    native_numeric_tokens = sum(
        len(amount_tokens(line))
        for line in native_text.splitlines()
        if not str(line or "").startswith(("单位:", "單位:"))
    )
    ocr_numeric_tokens = int(merge.get("ocr_numeric_tokens") or 0)
    return {
        "coverage": dict(coverage or page.get("coverage") or {}),
        "ocr_merge": merge,
        "page": page.get("page") or page.get("page_number"),
        "method": method,
        "confidence": round(float(page.get("confidence") or 0), 3),
        "characters": len(text),
        "cjk_characters": sum(1 for char in text if "\u3400" <= char <= "\u9fff"),
        "native_numeric_tokens": native_numeric_tokens,
        "ocr_numeric_tokens": ocr_numeric_tokens,
        "numeric_tokens": native_numeric_tokens + ocr_numeric_tokens,
        "replacement_characters": text.count("\ufffd"),
        "ocr_used": method in OCR_METHODS,
        "unreadable": method == UNREADABLE,
        "ocr_alternative_retained": bool(page.get("ocr_alternative")),
        "original_text_retained": "original_text" in page or "original_raw" in page,
        "token_sources": token_sources,
        "label_source": str(token_sources.get("labels") or method),
        "amount_source": str(token_sources.get("numbers") or method),
        "coverage_reasons": list((coverage or {}).get("reasons") or []),
        "low_confidence": bool(page.get("confidence")) and float(page.get("confidence") or 0) < 0.6,
        "page_suspect": (
            method == UNREADABLE
            or text.count("\ufffd") > max(3, len(text) // 20)
            or (bool(page.get("visual_table_evidence") or page.get("visual_tables")) and len(text.strip()) < 20)
        ),
    }


def _page_selection(pages, navigation, candidate_regions, page_quality):
    targets_by_page = {}
    for target in navigation.get("targets") or []:
        name = str(target.get("name") or "")
        for number in target.get("pages") or []:
            if number is not None:
                targets_by_page.setdefault(int(number), []).append(name)
    candidate_pages = {
        int(number)
        for region in candidate_regions
        for number in region.get("pages") or []
        if number is not None
    }
    quality_by_page = {
        int(item["page"]): item for item in page_quality if item.get("page") is not None
    }
    result = []
    for page in pages:
        number = page.get("page") or page.get("page_number")
        if number is None:
            continue
        number = int(number)
        quality = quality_by_page.get(number, {})
        targets = targets_by_page.get(number) or []
        if targets:
            decision = "included"
            reason = "navigation_target_range"
        elif quality.get("page_suspect"):
            decision = "degraded"
            reason = "page_quality_suspect"
        elif number in candidate_pages:
            decision = "candidate"
            reason = "unmapped_table_signal"
        else:
            decision = "not_selected"
            reason = "no_navigation_target"
        result.append({
            "page": number,
            "decision": decision,
            "reason": reason,
            "navigation_targets": targets,
            "method": str(quality.get("method") or page.get("method") or "unknown"),
            "coverage_status": str((quality.get("coverage") or {}).get("status") or ""),
            "coverage_reasons": list(quality.get("coverage_reasons") or []),
        })
    return result


def _candidate_regions(pages, navigation):
    by_page = {}
    for page in pages:
        number = page.get("page") or page.get("page_number")
        if number is not None:
            by_page[number] = page
    regions = []
    for index, target in enumerate(navigation.get("targets") or []):
        target_pages = [number for number in target.get("pages") or [] if number in by_page]
        if not target_pages:
            continue
        supported = [number for number in target_pages if _has_table_signal(by_page[number])]
        regions.append({
            "id": f"NAV-{index}-{target.get('name')}",
            "kind": "statement_range",
            "statement_type": str(target.get("name") or ""),
            "title": str(target.get("entry_title") or target.get("name") or ""),
            "page": target_pages[0],
            "pages": target_pages,
            "page_range": [target_pages[0], target_pages[-1]],
            "status": str(target.get("status") or "candidate_found"),
            "mapping_method": str(target.get("mapping_method") or "toc"),
            "signals": ["toc_target"] + (["numeric_table"] if supported else []),
            "confidence": 0.85 if target.get("status") == "verified" else 0.6,
            "table_supported_pages": supported,
        })
    # Keep table-like pages that were not represented by a TOC range.  They
    # remain candidates only; no title or period is inferred from proximity.
    represented = {
        number
        for region in regions
        for number in region.get("pages") or []
    }
    for number, page in sorted(by_page.items()):
        if number in represented or not _has_table_signal(page):
            continue
        regions.append({
            "id": f"PAGE-{number}",
            "kind": "unmapped_table_candidate",
            "statement_type": "",
            "title": "",
            "page": number,
            "pages": [number],
            "page_range": [number, number],
            "status": "candidate_found",
            "mapping_method": "page_signal",
            "signals": ["visual_table" if page.get("visual_table_evidence") or page.get("visual_tables")
                        else "numeric_density"],
            "confidence": 0.5,
            "table_supported_pages": [number] if _has_table_signal(page) else [],
        })
    return regions


def _quality_report(pages, navigation, candidate_regions, coverage=None, ocr_plan=None):
    coverage_by_page = {
        int(item.get("page")): item for item in (coverage or []) if item.get("page") is not None
    }
    page_quality = [_page_quality(page, coverage_by_page.get(page.get("page") or page.get("page_number"))) for page in pages]
    ocr_plan = dict(ocr_plan or {})
    planned_pages = {
        int(item.get("page")) for item in ocr_plan.get("requests") or []
        if item.get("page") is not None
    }
    executed_pages = {
        int(item.get("page")) for item in ocr_plan.get("executed") or []
        if item.get("page") is not None
    }
    attempted_pages = sorted(planned_pages | executed_pages)
    return {
        "pages_read": len(pages),
        "methods": dict(Counter(item["method"] for item in page_quality)),
        "ocr_pages": sum(item["ocr_used"] for item in page_quality),
        "ocr_attempted_pages": attempted_pages,
        "ocr_executed_pages": sorted(executed_pages),
        "ocr_unavailable": not bool(tesseract_runtime()[0]),
        "unreadable_pages": [item["page"] for item in page_quality if item["unreadable"]],
        "suspect_pages": [item["page"] for item in page_quality if item["page_suspect"]],
        "low_confidence_pages": [item["page"] for item in page_quality if item["low_confidence"]],
        "replacement_character_pages": [
            item["page"] for item in page_quality if item["replacement_characters"] > 0
        ],
        "candidate_region_count": len(candidate_regions),
        "candidate_pages": sorted({number for item in candidate_regions for number in item.get("pages") or []}),
        "navigation": {
            "status": str(navigation.get("status") or "not_available"),
            "toc_pages": list(navigation.get("toc_pages") or []),
            "target_count": len(navigation.get("targets") or []),
            "verified_target_count": sum(
                target.get("status") == "verified" for target in navigation.get("targets") or []
            ),
        },
        "page_details": page_quality,
        "page_selection": _page_selection(
            pages, navigation, candidate_regions, page_quality,
        ),
        "coverage": list(coverage or []),
        "ocr_plan": ocr_plan,
    }


def _prepare_pdf_navigation(path: Path, pages, *, ocr_page=None, policy, toc_ocr_budget=None,
                            target_ocr_budget=None, max_front_pages=None, defer_ocr=True):
    """Discover navigation targets without starting OCR when deferred."""
    try:
        with fitz.open(path) as document:
            navigation = locate_report(
                pages, document=document, ocr_page=ocr_page,
                max_front_pages=max_front_pages, toc_ocr_budget=toc_ocr_budget,
                policy=policy, defer_ocr=defer_ocr,
            )
            if not defer_ocr:
                budget = policy.target_ocr_budget if target_ocr_budget is None else target_ocr_budget
                recovery = recover_target_pages(
                    pages, navigation.get("targets") or [], document=document,
                    ocr_page=ocr_page, max_attempts=budget, policy=policy,
                )
                navigation.setdefault("ocr", {}).update(recovery)
    except (OSError, RuntimeError, ValueError) as exc:
        return {
            "status": "unavailable",
            "reason": f"目录导航不可用：{exc}",
            "toc_pages": [],
            "targets": [],
            "ocr": {},
        }
    navigation["status"] = "located" if navigation.get("targets") else "fallback"
    if not navigation.get("targets"):
        navigation["reason"] = "目录未定位到可验证的主表范围，已回退全文扫描"
    return navigation


def _combined_ocr_plan(rounds: list[dict[str, Any]], geometry_builder: PageGeometryBuilder) -> dict[str, Any]:
    requests: list[dict[str, Any]] = []
    executed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    batches: list[dict[str, Any]] = []
    classifications: list[dict[str, Any]] = []
    process_starts = 0
    process_starts_by_wave: Counter[str] = Counter()
    duration = 0.0
    executed_ids = set()
    failed_ids = set()
    for graph in rounds:
        requests.extend(graph.get("targets") or [])
        executed.extend(graph.get("executed") or [])
        failed.extend(graph.get("failed") or [])
        skipped.extend(graph.get("skipped") or [])
        batches.extend(graph.get("batches") or [])
        classifications.extend(graph.get("classifications") or [])
        execution = graph.get("execution") or {}
        graph_process_starts = int(execution.get("process_starts") or 0)
        process_starts += graph_process_starts
        process_starts_by_wave[str(graph.get("wave") or "unknown")] += graph_process_starts
        duration += float(execution.get("duration_seconds") or 0)
        executed_ids.update(str(item.get("target_id") or "") for item in graph.get("executed") or [])
        failed_ids.update(str(item.get("target_id") or "") for item in graph.get("failed") or [])
    required_requests = [item for item in requests if bool(item.get("required", True))]
    required_ids = {str(item.get("target_id") or "") for item in required_requests}
    executed_required = required_ids & executed_ids
    failed_required = required_ids & failed_ids
    attempted_required = required_ids & (executed_ids | failed_ids)
    fusion_rejected_ids = {
        str(item.get("target_id") or "")
        for item in failed
        if str(item.get("reason") or "") == "fusion_not_accepted"
    }
    required_fusion_rejected = required_ids & fusion_rejected_ids
    required_errors = failed_required - required_fusion_rejected
    priority_counts = Counter(str((item.get("evidence") or {}).get("priority_band") or "P2")
                              for item in required_requests)
    skip_reason_counts = Counter(
        str(item.get("skip_reason_code") or item.get("reason") or "unknown")
        for item in skipped
    )
    return {
        "schema_version": 2,
        "requests": requests,
        "executed": executed,
        "failed": failed,
        "skipped": skipped,
        "batches": batches,
        "classifications": classifications,
        "rounds": rounds,
        "target_count": len(requests),
        "executed_count": len(executed),
        "failed_count": len(failed),
        "deferred_count": sum(item.get("status") == "deferred" for item in requests),
        "deduplicated_count": sum(int(graph.get("deduplicated") or 0) for graph in rounds),
        "decisions": {
            "required_target_count": len(required_requests),
            "required_executed_count": len(executed_required),
            "required_failed_count": len(failed_required),
            "required_attempted_count": len(attempted_required),
            "required_fusion_rejected_count": len(required_fusion_rejected),
            "required_error_count": len(required_errors),
            "required_execution_rate": round(
                len(attempted_required) / len(required_requests), 3
            ) if required_requests else 1.0,
            "required_acceptance_rate": round(
                len(executed_required) / len(required_requests), 3
            ) if required_requests else 1.0,
            "priority_counts": dict(sorted(priority_counts.items())),
            "skip_reason_counts": dict(skip_reason_counts.most_common()),
        },
        "execution": {
            "process_starts": process_starts,
            "process_start_by_wave": dict(sorted(process_starts_by_wave.items())),
            "duration_seconds": round(duration, 3),
            "batch_count": len(batches),
            "target_count": len(requests),
            "executed_count": len(executed),
            "failed_count": len(failed),
        },
        "geometry_cache": geometry_builder.cache.stats(),
    }


def prepare_document(
    path: Path | str,
    *,
    extract_fn: Callable[..., list[dict[str, Any]]] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
    ocr_page: Callable[[int], tuple[str, float, str, list[dict[str, Any]]]] | None = None,
    policy=DEFAULT_NAVIGATION_POLICY,
    toc_ocr_budget: int | None = None,
    target_ocr_budget: int | None = None,
    max_front_pages: int | None = None,
) -> PreparedDocument:
    """Read and prepare one file without generating business facts.

    PDF navigation is best-effort: if the TOC cannot be read or the file cannot
    be reopened, the already extracted pages remain available for a full-document
    fallback.  OCR unavailability never prevents service startup.
    """
    path = Path(path)
    started = perf_counter()
    if extract_fn is None:
        pages = list(extract_document(
            path, progress_callback=progress_callback, defer_ocr=True,
        ) or [])
    else:
        pages = list(extract_fn(path, progress_callback=progress_callback) or [])
    timings = {"read_seconds": round(perf_counter() - started, 3)}
    for index, page in enumerate(pages):
        page.setdefault("page", page.get("page_number"))
        if page.get("page") is None and page.get("node_type") != "table_row":
            page["page"] = index + 1

    extraction_policy = load_extraction_policy()
    r1_policy = dict(extraction_policy.get("r1") or {})
    structure_tree_enabled = bool(r1_policy.get("structure_tree_enabled", True))
    anchor_calibration_enabled = bool(
        r1_policy.get("toc_anchor_calibration_enabled", True)
    )
    scan_detection_enabled = bool(r1_policy.get("scan_run_detection_enabled", True))
    wave_planner_enabled = bool(r1_policy.get("ocr_wave_planner_enabled", True))
    stage = perf_counter()
    if path.suffix.lower() == ".pdf":
        navigation = _prepare_pdf_navigation(
            path, pages, ocr_page=ocr_page, policy=policy,
            toc_ocr_budget=toc_ocr_budget, target_ocr_budget=target_ocr_budget,
            max_front_pages=max_front_pages, defer_ocr=True,
        )
    else:
        navigation = {
            "status": "not_applicable",
            "reason": "仅 PDF 支持目录页与目标页 OCR；结构化文档直接使用原文单元格",
            "toc_pages": [],
            "targets": [],
            "ocr": {},
        }
    timings["navigation_seconds"] = round(perf_counter() - stage, 3)

    stage = perf_counter()
    candidate_regions = _candidate_regions(pages, navigation)
    page_coverage = analyze_document_coverage(
        pages, regions=candidate_regions, policy=extraction_policy,
    )
    geometry_builder = PageGeometryBuilder(extraction_policy)
    page_geometry = [geometry_builder.build(page, coverage) for page, coverage in zip(pages, page_coverage)]
    timings["geometry_and_coverage_seconds"] = round(perf_counter() - stage, 3)

    ocr_plan: dict[str, Any] = {}
    round_graphs: list[dict[str, Any]] = []
    scan_runs = []
    structure: dict[str, Any] = {}
    if path.suffix.lower() == ".pdf":
        wave_budget = OcrWaveBudget(int((extraction_policy.get("ocr_planning") or {}).get(
            "max_regular_ocr_waves", 4,
        )))

        def execute_wave(graph: dict[str, Any], wave: str, timing_key: str) -> bool:
            if wave_planner_enabled:
                annotate_graph(graph, wave)
            round_graphs.append(graph)
            if not graph.get("targets"):
                return False
            if wave_planner_enabled:
                wave_budget.record(wave)
            stage_started = perf_counter()
            execute_ocr_graph(
                path, pages, graph, ocr_page=ocr_page, policy=extraction_policy,
            )
            timings[timing_key] = round(perf_counter() - stage_started, 3)
            return True

        stage = perf_counter()
        graph = plan_ocr_graph(
            pages, page_coverage, navigation=navigation,
            candidate_regions=candidate_regions, policy=extraction_policy,
            round_number=0, sources={"navigation_toc"},
            wave="toc" if wave_planner_enabled else None,
        )
        timings["ocr_planning_seconds"] = round(perf_counter() - stage, 3)
        execute_wave(graph, "toc", "ocr_execution_seconds")

        stage = perf_counter()
        # Navigation can improve after TOC OCR. Re-run only deterministic
        # parsing and let follow-up planning decide whether extra OCR is needed.
        navigation = _prepare_pdf_navigation(
            path, pages, ocr_page=ocr_page, policy=policy,
            toc_ocr_budget=toc_ocr_budget, target_ocr_budget=target_ocr_budget,
            max_front_pages=max_front_pages, defer_ocr=True,
        )
        candidate_regions = _candidate_regions(pages, navigation)
        page_coverage = analyze_document_coverage(
            pages, regions=candidate_regions, policy=extraction_policy,
        )
        page_geometry = [geometry_builder.build(page, coverage) for page, coverage in zip(pages, page_coverage)]
        timings["ocr_reanalysis_seconds"] = round(perf_counter() - stage, 3)

        for toc_round in range(2):
            toc_candidates = (navigation.get("ocr") or {}).get("toc_candidates") or []
            if not toc_candidates:
                break
            previous_targets = [
                item for round_graph in round_graphs
                for item in round_graph.get("targets") or []
            ]
            toc_graph = plan_ocr_graph(
                pages, page_coverage, navigation=navigation,
                candidate_regions=candidate_regions, policy=extraction_policy,
                round_number=len(round_graphs), previous_targets=previous_targets,
                sources={"navigation_toc"},
                wave="toc" if wave_planner_enabled else None,
            )
            if not toc_graph.get("targets"):
                break
            execute_wave(
                toc_graph, "toc", f"ocr_toc_follow_up_{toc_round + 1}_seconds",
            )
            stage = perf_counter()
            navigation = _prepare_pdf_navigation(
                path, pages, ocr_page=ocr_page, policy=policy,
                toc_ocr_budget=toc_ocr_budget, target_ocr_budget=target_ocr_budget,
                max_front_pages=max_front_pages, defer_ocr=True,
            )
            candidate_regions = _candidate_regions(pages, navigation)
            page_coverage = analyze_document_coverage(
                pages, regions=candidate_regions, policy=extraction_policy,
            )
            page_geometry = [
                geometry_builder.build(page, coverage)
                for page, coverage in zip(pages, page_coverage)
            ]
            timings[f"ocr_toc_reanalysis_{toc_round + 1}_seconds"] = round(
                perf_counter() - stage, 3,
            )

        previous_targets = [
            item for round_graph in round_graphs
            for item in round_graph.get("targets") or []
        ]
        if scan_detection_enabled:
            probe_plan = plan_sparse_probes(
                pages, page_coverage, navigation=navigation,
                previous_pages={
                    int(item["page"]) for item in previous_targets
                    if item.get("page") is not None
                },
                policy=extraction_policy,
            )
        else:
            probe_plan = {
                "schema_version": 1, "offsets": [], "max_gap": 0,
                "probes": [], "candidate_pages": [], "skipped": [],
            }
        navigation["scan_probe"] = probe_plan
        navigation.setdefault("ocr", {}).update({
            "sparse_probe_candidates": list(probe_plan.get("candidate_pages") or []),
            "sparse_probes": list(probe_plan.get("probes") or []),
        })
        bootstrap_graph = plan_ocr_graph(
            pages, page_coverage, navigation=navigation,
            candidate_regions=candidate_regions, policy=extraction_policy,
            round_number=len(round_graphs), previous_targets=previous_targets,
            sources=(
                {"anchor_probe", "sparse_probe"}
                if anchor_calibration_enabled else {"sparse_probe"}
            ),
            wave="bootstrap" if wave_planner_enabled else None,
        )
        bootstrap_executed = execute_wave(
            bootstrap_graph, "bootstrap", "ocr_bootstrap_execution_seconds",
        )
        if bootstrap_executed:
            stage = perf_counter()
            navigation = _prepare_pdf_navigation(
                path, pages, ocr_page=ocr_page, policy=policy,
                toc_ocr_budget=toc_ocr_budget, target_ocr_budget=target_ocr_budget,
                max_front_pages=max_front_pages, defer_ocr=True,
            )
            navigation["scan_probe"] = probe_plan
            candidate_regions = _candidate_regions(pages, navigation)
            page_coverage = analyze_document_coverage(
                pages, regions=candidate_regions, policy=extraction_policy,
            )
            page_geometry = [
                geometry_builder.build(page, coverage)
                for page, coverage in zip(pages, page_coverage)
            ]
            timings["ocr_bootstrap_reanalysis_seconds"] = round(perf_counter() - stage, 3)

        scan_runs = (
            detect_scan_runs(pages, page_coverage, navigation=navigation)
            if scan_detection_enabled else []
        )
        navigation["scan_runs"] = [run.to_dict() for run in scan_runs]
        previous_targets = [
            item for round_graph in round_graphs
            for item in round_graph.get("targets") or []
        ]
        fill_graph = plan_ocr_graph(
            pages, page_coverage, navigation=navigation,
            candidate_regions=candidate_regions, policy=extraction_policy,
            round_number=len(round_graphs), previous_targets=previous_targets,
            sources=(
                {"scan_run_fill", "coverage", "image_table"}
                if scan_detection_enabled else {"coverage", "image_table"}
            ),
            wave="scan_run" if wave_planner_enabled else None,
        )
        fill_executed = execute_wave(
            fill_graph, "scan_run", "ocr_scan_run_execution_seconds",
        )
        if fill_executed:
            stage = perf_counter()
            candidate_regions = _candidate_regions(pages, navigation)
            page_coverage = analyze_document_coverage(
                pages, regions=candidate_regions, policy=extraction_policy,
            )
            page_geometry = [
                geometry_builder.build(page, coverage)
                for page, coverage in zip(pages, page_coverage)
            ]
            timings["ocr_scan_run_reanalysis_seconds"] = round(perf_counter() - stage, 3)

        planner = OcrTargetPlanner(extraction_policy, geometry_builder=geometry_builder)
        max_follow_up = int((extraction_policy.get("ocr_planning") or {}).get("max_follow_up_rounds", 2))
        previous_graph = next(
            (graph for graph in reversed(round_graphs) if graph.get("failed")),
            round_graphs[-1],
        )
        for round_number in range(1, max_follow_up + 1):
            failed_items = [item for item in previous_graph.get("failed") or []
                            if item.get("target_id")]
            failed_ids = [str(item.get("target_id")) for item in failed_items]
            failure_reasons = {
                str(item.get("target_id")): str(item.get("reason") or "")
                for item in failed_items
            }
            follow_up = planner.plan_follow_up(
                pages, page_coverage, previous_graph,
                round_number=round_number, failed_target_ids=failed_ids,
                failure_reasons=failure_reasons,
            )
            if not follow_up.get("targets"):
                break
            follow_graph = {
                **follow_up,
                "targets": [target.to_dict() if hasattr(target, "to_dict") else dict(target)
                            for target in follow_up.get("targets") or []],
            }
            from audit_core.extraction.ocr_tasks import OcrBatchScheduler
            follow_graph["batches"] = [
                batch.to_dict() for batch in OcrBatchScheduler(extraction_policy).schedule(
                    follow_graph["targets"], profile="numeric",
                )
            ]
            follow_graph["target_count"] = len(follow_graph["targets"])
            follow_graph["batch_count"] = len(follow_graph["batches"])
            execute_wave(
                follow_graph, "numeric",
                f"ocr_follow_up_round_{round_number}_seconds",
            )
            previous_graph = follow_graph
            page_coverage = analyze_document_coverage(
                pages, regions=candidate_regions, policy=extraction_policy,
            )
            page_geometry = [geometry_builder.build(page, coverage) for page, coverage in zip(pages, page_coverage)]

        ocr_plan = _combined_ocr_plan(round_graphs, geometry_builder)
        ocr_plan["waves"] = {
            "enabled": wave_planner_enabled,
            "budget": wave_budget.summary(),
            "graph_counts": wave_counts(round_graphs),
            "process_start_by_wave": dict((ocr_plan.get("execution") or {}).get(
                "process_start_by_wave", {},
            )),
        }
        navigation.setdefault("ocr", {}).update({
            "attempted_pages": sorted({int(item.get("page")) for item in ocr_plan.get("executed") or []
                                       if item.get("page") is not None}),
            "attempts": list(ocr_plan.get("executed") or []),
            "skipped": list(ocr_plan.get("skipped") or []),
            "deferred_count": int(ocr_plan.get("deferred_count") or 0),
            "execution": dict(ocr_plan.get("execution") or {}),
        })
        scan_runs = (
            detect_scan_runs(pages, page_coverage, navigation=navigation)
            if scan_detection_enabled else []
        )
        navigation["scan_runs"] = [run.to_dict() for run in scan_runs]
        if structure_tree_enabled:
            document_id = "DOC-" + hashlib.sha256(
                f"{path.name}:{len(pages)}".encode("utf-8")
            ).hexdigest()[:16]
            provisional = build_provisional_structure(
                document_id, navigation=navigation, scan_runs=scan_runs,
            )
            structure = provisional.to_dict()
    else:
        page_geometry = []
    timings["total_seconds"] = round(perf_counter() - started, 3)
    coverage_payload = [item.to_dict() for item in page_coverage]
    for index, (page, coverage) in enumerate(zip(pages, coverage_payload)):
        page["coverage"] = coverage
        if index < len(page_geometry):
            page["page_geometry"] = page_geometry[index].to_dict()
    quality_report = _quality_report(
        pages, navigation, candidate_regions,
        coverage=coverage_payload, ocr_plan=ocr_plan,
    )
    return PreparedDocument(
        pages=pages,
        navigation=navigation,
        candidate_regions=candidate_regions,
        quality_report=quality_report,
        page_coverage=coverage_payload,
        ocr_plan=ocr_plan,
        page_geometry=[geometry.to_dict() for geometry in page_geometry],
        scan_runs=[run.to_dict() for run in scan_runs],
        structure=structure,
        timings=timings,
    )


__all__ = ["PreparedDocument", "prepare_document"]
