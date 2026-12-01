"""Shared document preparation before issuer-neutral table extraction.

The preparation layer owns file reading, TOC navigation, printed/PDF page
mapping, targeted OCR and page-level quality evidence.  It does not produce
financial facts or audit conclusions, so downstream extractors can consume a
single prepared document regardless of the original file format.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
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
from audit_core.extraction.evidence import execute_ocr_requests
from audit_core.extraction.ocr_planner import plan_ocr_requests


@dataclass
class PreparedDocument:
    """Normalized pages plus navigation, candidate regions and quality report."""

    pages: list[dict[str, Any]]
    navigation: dict[str, Any]
    candidate_regions: list[dict[str, Any]]
    quality_report: dict[str, Any]
    page_coverage: list[dict[str, Any]] = field(default_factory=list)
    ocr_plan: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages": list(self.pages),
            "navigation": dict(self.navigation),
            "candidate_regions": list(self.candidate_regions),
            "quality_report": dict(self.quality_report),
            "page_coverage": list(self.page_coverage),
            "ocr_plan": dict(self.ocr_plan),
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
        "low_confidence": bool(page.get("confidence")) and float(page.get("confidence") or 0) < 0.6,
        "page_suspect": (
            method == UNREADABLE
            or text.count("\ufffd") > max(3, len(text) // 20)
            or (bool(page.get("visual_table_evidence") or page.get("visual_tables")) and len(text.strip()) < 20)
        ),
    }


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
    ocr_attempts = (navigation.get("ocr") or {}).get("attempts") or []
    return {
        "pages_read": len(pages),
        "methods": dict(Counter(item["method"] for item in page_quality)),
        "ocr_pages": sum(item["ocr_used"] for item in page_quality),
        "ocr_attempted_pages": sorted({item.get("page") for item in ocr_attempts if item.get("page") is not None}),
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
        "coverage": list(coverage or []),
        "ocr_plan": dict(ocr_plan or {}),
    }


def _prepare_pdf_navigation(path: Path, pages, *, ocr_page=None, policy, toc_ocr_budget=None,
                            target_ocr_budget=None, max_front_pages=None):
    try:
        with fitz.open(path) as document:
            navigation = locate_report(
                pages, document=document, ocr_page=ocr_page,
                max_front_pages=max_front_pages, toc_ocr_budget=toc_ocr_budget,
                policy=policy,
            )
            budget = policy.target_ocr_budget if target_ocr_budget is None else target_ocr_budget
            recovery = recover_target_pages(
                pages, navigation.get("targets") or [], document=document,
                ocr_page=ocr_page, max_attempts=budget, policy=policy,
            )
    except (OSError, RuntimeError, ValueError) as exc:
        return {
            "status": "unavailable",
            "reason": f"目录导航不可用：{exc}",
            "toc_pages": [],
            "targets": [],
            "ocr": {},
        }
    navigation.setdefault("ocr", {}).update(recovery)
    navigation["status"] = "located" if navigation.get("targets") else "fallback"
    if not navigation.get("targets"):
        navigation["reason"] = "目录未定位到可验证的主表范围，已回退全文扫描"
    return navigation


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
    reader = extract_fn or extract_document
    pages = list(reader(path, progress_callback=progress_callback) or [])
    for index, page in enumerate(pages):
        page.setdefault("page", page.get("page_number"))
        if page.get("page") is None and page.get("node_type") != "table_row":
            page["page"] = index + 1

    extraction_policy = load_extraction_policy()
    if path.suffix.lower() == ".pdf":
        navigation = _prepare_pdf_navigation(
            path, pages, ocr_page=ocr_page, policy=policy,
            toc_ocr_budget=toc_ocr_budget, target_ocr_budget=target_ocr_budget,
            max_front_pages=max_front_pages,
        )
    else:
        navigation = {
            "status": "not_applicable",
            "reason": "仅 PDF 支持目录页与目标页 OCR；结构化文档直接使用原文单元格",
            "toc_pages": [],
            "targets": [],
            "ocr": {},
        }
    candidate_regions = _candidate_regions(pages, navigation)
    page_coverage = analyze_document_coverage(
        pages, regions=candidate_regions, policy=extraction_policy,
    )
    ocr_plan: dict[str, Any] = {}
    if path.suffix.lower() == ".pdf":
        ocr_plan = plan_ocr_requests(
            pages,
            page_coverage,
            navigation=navigation,
            candidate_regions=candidate_regions,
            policy=extraction_policy,
        )
        execute_ocr_requests(
            path, pages, ocr_plan, ocr_page=ocr_page, policy=extraction_policy,
        )
        candidate_regions = _candidate_regions(pages, navigation)
        page_coverage = analyze_document_coverage(
            pages, regions=candidate_regions, policy=extraction_policy,
        )
    coverage_payload = [item.to_dict() for item in page_coverage]
    for page, coverage in zip(pages, coverage_payload):
        page["coverage"] = coverage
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
    )


__all__ = ["PreparedDocument", "prepare_document"]
