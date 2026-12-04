"""Project TOC navigation and scan runs into a provisional document tree."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from audit_core.contracts.structure import DocumentStructure, ScanRun, StructureNode


MAIN_STATEMENTS = frozenset({
    "资产负债表", "利润表", "股东权益变动表", "现金流量表",
})


def _node_id(kind: str, key: str) -> str:
    digest = hashlib.sha256(f"{kind}:{key}".encode("utf-8")).hexdigest()[:16]
    return f"NODE-{digest}"


def _target_kind(name: str) -> str:
    if name in MAIN_STATEMENTS:
        return "main_statement"
    if name == "附注":
        return "note_section"
    return "report_section"


def _target_span(target: dict[str, Any]) -> list[int]:
    if str(target.get("range_status") or "valid") in {"invalid", "not_found"}:
        return []
    start = target.get("verified_pdf_page") or target.get("pdf_start_page")
    end = target.get("pdf_end_page")
    if start is None:
        start = target.get("estimated_pdf_page")
        end = start
    if start is None:
        return []
    if end is None:
        end = start
    if int(start) > int(end):
        return []
    return [int(start), int(end)]


def build_provisional_structure(
    document_id: str,
    *,
    navigation: dict[str, Any] | None = None,
    scan_runs: Iterable[ScanRun | dict[str, Any]] | None = None,
    document_sha256: str = "",
) -> DocumentStructure:
    """Build a stable provisional tree without creating any canonical fact."""
    root_id = _node_id("document", document_id)
    report_id = _node_id("report_section", f"{document_id}:financial_report")
    report = StructureNode(
        node_id=report_id,
        kind="report_section",
        title="财务报告",
        parent_id=root_id,
        confidence=0.7,
        evidence=[{"basis": "toc_navigation"}],
    )
    nodes = [
        StructureNode(
            node_id=root_id,
            kind="document",
            title=document_id,
            children=[report_id],
            confidence=1.0,
        ),
        report,
    ]
    target_nodes = []
    invalid_targets = []
    for target in (navigation or {}).get("targets") or []:
        name = str(target.get("name") or "")
        span = _target_span(target)
        if not name or not span:
            if name:
                invalid_targets.append({
                    "name": name,
                    "range_status": target.get("range_status"),
                    "invalid_reason": target.get("invalid_reason"),
                    "pdf_start_page": target.get("pdf_start_page"),
                    "pdf_end_page": target.get("pdf_end_page"),
                })
            continue
        node_id = _node_id(_target_kind(name), f"{document_id}:{name}:{span[0]}")
        node = StructureNode(
            node_id=node_id,
            kind=_target_kind(name),
            title=str(target.get("entry_title") or name),
            page=span[0],
            parent_id=report_id,
            span=span,
            context={
                "statement_type": name,
                "printed_page": target.get("printed_start_page"),
                "page_offset": target.get("page_offset"),
            },
            confidence=float(target.get("anchor_confidence") or (
                0.8 if target.get("status") == "verified" else 0.45
            )),
            evidence=[{
                "basis": "toc_target",
                "status": target.get("status"),
                "mapping_method": target.get("mapping_method"),
                "anchor_candidates": list(target.get("anchor_candidates") or []),
            }],
        )
        target_nodes.append(node)
        report.children.append(node_id)
    nodes.extend(target_nodes)
    runs = [
        run if isinstance(run, ScanRun) else ScanRun.from_dict(run)
        for run in scan_runs or []
    ]
    structure = DocumentStructure(
        document_id=document_id,
        document_sha256=document_sha256,
        nodes=nodes,
        root_node_ids=[root_id],
        scan_runs=runs,
        status="provisional",
        evidence=[{
            "basis": "toc_navigation_and_scan_runs",
            "target_count": len(target_nodes),
            "scan_run_count": len(runs),
            "invalid_targets": invalid_targets,
            "navigation_key": hashlib.sha256(
                json.dumps(navigation or {}, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()[:16],
        }],
    )
    return structure.require_valid()


__all__ = ["build_provisional_structure"]
