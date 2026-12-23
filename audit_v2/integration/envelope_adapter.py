"""Adapt V2 DocumentAuditResult to the existing UnifiedResultEnvelope contract."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from audit_core.contracts.results import (
    CheckResult,
    NOTE_RECONCILIATION,
    NUMERIC_RECONCILIATION,
    ReviewDecision,
    UnifiedResultEnvelope,
)
from audit_v2.models.checks import AuditCheck, CheckLevel, CheckStatus, DocumentAuditResult
from audit_v2.pipeline import run_audit_v2

_DOMAIN_BY_LEVEL = {
    CheckLevel.L1: "main_internal",
    CheckLevel.L2: "main_to_note",
    CheckLevel.L3: "note_internal",
}


def _map_status(status: str) -> tuple[str, str, str]:
    """Return (conclusion, severity, match_grade) compatible with existing UI/exports."""
    if status == CheckStatus.EXACT_MATCH:
        return "一致", "—", "exact"
    if status == CheckStatus.ROUNDING_MATCH:
        return "一致", "低", "rounding"
    if status == CheckStatus.MISMATCH:
        return "不一致", "高", "mismatch"
    if status == CheckStatus.SCOPE_NOT_DISCLOSED:
        return "源文未披露", "—", "scope_not_disclosed"
    if status == CheckStatus.AMBIGUOUS:
        return "无法核对", "中", "ambiguous"
    return "无法核对", "—", "not_verifiable"


def _dec_str(val: Decimal | None) -> str | None:
    return str(val) if val is not None else None


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)


def _check_to_result(chk: AuditCheck, source_id: str, source_name: str, idx: int) -> CheckResult:
    conclusion, severity, match_grade = _map_status(chk.status)
    kind = NOTE_RECONCILIATION if chk.level == CheckLevel.L2 else NUMERIC_RECONCILIATION
    desc = chk.reason
    if chk.status == CheckStatus.ROUNDING_MATCH:
        desc = f"含四舍五入尾差（差额 {chk.difference}，容差 ±{chk.tolerance}）"
    elif chk.status == CheckStatus.EXACT_MATCH:
        desc = "完全一致（差额 0）"
    elif chk.status == CheckStatus.SCOPE_NOT_DISCLOSED:
        desc = "附注仅披露合并口径，未单独披露母公司明细"
    elif chk.status == CheckStatus.MISMATCH:
        desc = f"数值不一致（差额 {chk.difference}，超过容差 ±{chk.tolerance}）"

    meta = {
        **chk.metadata,
        "engine": "v2",
        "match_grade": match_grade,
        "tolerance": str(chk.tolerance),
        "statement_or_note": chk.statement_or_note,
    }
    return CheckResult(
        key=chk.check_id,
        kind=kind,
        source_id=source_id,
        source_name=source_name,
        category=chk.category,
        scope=chk.scope,
        period=chk.period,
        title=chk.title,
        description=desc,
        formula=chk.formula,
        calculated=_dec_str(chk.calculated),
        disclosed=_dec_str(chk.disclosed),
        difference=_dec_str(chk.difference),
        conclusion=conclusion,
        severity=severity,
        confidence=1.0 if chk.status in {CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH, CheckStatus.MISMATCH} else 0.0,
        evidence=[ev.to_dict() for ev in chk.evidence],
        section="reconciliation",
        currency=chk.currency,
        unit=chk.unit,
        resolution_status=chk.reason or chk.status,
        display_id=f"{chk.level}-{idx:04d}",
        metadata=meta,
        check_level=chk.level,
        check_domain=_DOMAIN_BY_LEVEL.get(chk.level, "unknown"),
    )


def _level_metrics_dict(result: DocumentAuditResult, level: str) -> dict[str, Any]:
    st = result.level_stats(level)
    lvl_checks = [c for c in result.checks if c.level == level]
    gaps_by_reason = dict(
        Counter(
            c.reason or c.status
            for c in lvl_checks
            if c.status in {CheckStatus.NOT_VERIFIABLE, CheckStatus.AMBIGUOUS, CheckStatus.SCOPE_NOT_DISCLOSED}
        )
    )
    conclusions = dict(Counter(_map_status(c.status)[0] for c in lvl_checks))
    return {
        "candidates": st["total"],
        "eligible": st["total"],
        "generated": st["total"],
        "executed": st["executed"],
        "passed": st["passed"],
        "exact_passed": st["exact_match"],
        "rounding_passed": st["rounding_match"],
        "failed": st["mismatch"],
        "not_verifiable": st["not_verifiable"],
        "candidate_ambiguous": st["ambiguous"],
        "source_not_disclosed": st["scope_not_disclosed"],
        "reference_not_applicable": 0,
        "not_applicable": 0,
        "gaps_by_reason": gaps_by_reason,
        "conclusions": conclusions,
        "status": "ok" if st["total"] > 0 else "empty",
    }


def _apply_reviews(checks: list[CheckResult], previous_reviews: Iterable[ReviewDecision | dict[str, Any]]) -> list[ReviewDecision]:
    reviews: dict[str, ReviewDecision] = {}
    for item in previous_reviews:
        rv = item if isinstance(item, ReviewDecision) else ReviewDecision.from_dict(item)
        reviews[rv.result_key] = rv
    for chk in checks:
        rv = reviews.get(chk.key)
        if rv is not None:
            chk.review = rv
    return list(reviews.values())


def populate_v2_source_diagnostics(source: dict[str, Any], result: DocumentAuditResult) -> None:
    """Populate lightweight source summaries consumed by QueryService and Excel export."""
    summary = result.structure_summary or {}
    main_phys = int(summary.get("main_physical_tables") or 0)
    note_logical = int(summary.get("note_logical_tables") or 0)
    note_nodes = int(summary.get("note_outline_nodes") or 0)
    total_tables = int(result.audit.source_top_tables)
    parsed_tables = int(result.audit.parsed_tables)
    note_phys = max(0, parsed_tables - main_phys)

    source["generic_extraction"] = {
        "engine": "v2",
        "counts": {
            "tables": parsed_tables,
            "amount_cells": 0,
            "facts": 0,
            "pending_items": 0,
        },
        "diagnostics": {
            "grid": {
                "source_format": Path(result.path).suffix.lstrip(".").lower() or "docx",
                "source_table_count": total_tables,
                "tables_recovered": parsed_tables,
                "rejection_reasons": {},
                "table_context_counts": {
                    "main_statement": main_phys,
                    "note": note_phys,
                },
            },
            "document_structure": {
                "heading_count": note_nodes,
                "note_heading_count": note_nodes,
                "multi_level_heading_count": 0,
                "numbered_heading_count": note_nodes,
            },
        },
    }
    diag = source.setdefault("diagnostics", {})
    diag["note_fact_producer"] = {
        "source_note_table_count": note_phys,
        "recovered_note_table_count": note_phys,
        "note_table_count": note_logical,
        "note_fact_count": 0,
        "structure_note_heading_count": note_nodes,
    }


def audit_result_to_envelope(
    result: DocumentAuditResult,
    *,
    source: dict[str, Any],
    previous_reviews: Iterable[ReviewDecision | dict[str, Any]] = (),
) -> UnifiedResultEnvelope:
    source_id = str(source.get("id") or "")
    source_name = str(source.get("name") or result.filename)
    checks: list[CheckResult] = []
    seq = {"L1": 0, "L2": 0, "L3": 0}
    for chk in result.checks:
        seq[chk.level] = seq.get(chk.level, 0) + 1
        checks.append(_check_to_result(chk, source_id, source_name, seq[chk.level]))

    reviews = _apply_reviews(checks, previous_reviews)

    # Clean, human-readable catalog compatible with persistence.py and excel_export.py.
    catalog: list[dict[str, Any]] = []
    for item in result.structure_summary.get("main_tables_detail") or []:
        scope_val = str(item.get("scope") or "unknown")
        scopes = list(item.get("scopes") or ([scope_val] if scope_val != "unknown" else []))
        phys_nos = list(item.get("phys_table_nos") or [])
        catalog.append({
            "id": item["table_id"],
            "name": item["statement_type"],
            "statement_type": item["statement_type"],
            "title": f"{item['statement_type']}（{scope_val if scope_val != 'unknown' else '综合'}）",
            "scope": scope_val,
            "scopes": scopes,
            "years": list(item.get("years") or []),
            "periods": list(item.get("years") or []),
            "currency": str(item.get("currency") or result.structure_summary.get("default_currency") or ""),
            "unit": str(item.get("unit") or result.structure_summary.get("default_unit") or ""),
            "pages": phys_nos,
            "phys_table_nos": phys_nos,
            "table_ids": [item["table_id"]],
            "archetype": item["archetype"],
            "row_count": item["row_count"],
            "facts_count": item.get("row_count", 0),
            "auto": True,
        })

    levels_metrics = {
        lv: _level_metrics_dict(result, lv) for lv in ("L1", "L2", "L3")
    }
    l1 = levels_metrics["L1"]
    l2 = levels_metrics["L2"]
    l3 = levels_metrics["L3"]
    table_relations: dict[str, Any] = {
        "note_fact_count": 0,
        "main_note_reference_count": l2["candidates"],
        "main_note_relation_row_count": l2["candidates"],
        "main_note_resolved_count": l2["executed"],
        "main_note_resolved_relation_row_count": l2["executed"],
        "main_note_ambiguous_count": l2["candidate_ambiguous"],
        "main_note_ambiguous_relation_row_count": l2["candidate_ambiguous"],
        "main_note_missing_count": l2["not_verifiable"],
        "main_note_missing_relation_row_count": l2["not_verifiable"],
        "main_note_checked_count": l2["executed"],
        "main_note_passed_count": l2["passed"],
        "main_note_failed_count": l2["failed"],
        "main_note_not_verifiable_count": l2["not_verifiable"],
        "main_note_check_coverage": _rate(l2["executed"], l2["candidates"]),
        "main_note_pass_rate": _rate(l2["passed"], l2["executed"]),
        "table_total_candidate_count": l1["candidates"],
        "table_total_checked_count": l1["executed"],
        "table_total_passed_count": l1["passed"],
        "table_total_failed_count": l1["failed"],
        "table_total_not_verifiable_count": l1["not_verifiable"],
        "table_total_candidate_ambiguous_count": l1["candidate_ambiguous"],
        "table_total_check_coverage": _rate(l1["executed"], l1["candidates"]),
        "table_total_pass_rate": _rate(l1["passed"], l1["executed"]),
        "note_sum_candidate_count": l3["candidates"],
        "note_sum_checked_count": l3["executed"],
        "note_sum_passed_count": l3["passed"],
        "note_sum_failed_count": l3["failed"],
        "note_sum_not_verifiable_count": l3["not_verifiable"],
        "note_sum_check_coverage": _rate(l3["executed"], l3["candidates"]),
        "note_sum_pass_rate": _rate(l3["passed"], l3["executed"]),
    }
    total_executed = l1["executed"] + l2["executed"] + l3["executed"]
    total_pending = (
        l1["candidate_ambiguous"] + l2["candidate_ambiguous"] + l3["candidate_ambiguous"]
        + l1["not_verifiable"] + l2["not_verifiable"] + l3["not_verifiable"]
    )
    coverage: dict[str, Any] = {
        "status": "done",
        "catalog_count": len(catalog),
        "check_count": len(checks),
        "checked_count": total_executed,
        "pending_count": total_pending,
        "verification": {
            "engine": "v2",
            "levels": levels_metrics,
        },
        "table_relations": table_relations,
        "note_coverage": {
            "note_outline_nodes": result.structure_summary.get("note_outline_nodes", 0),
            "note_logical_tables": result.structure_summary.get("note_logical_tables", 0),
            "l2_candidates": l2["candidates"],
            "l2_executed": l2["executed"],
            "l2_passed": l2["passed"],
            "l2_scope_not_disclosed": l2["source_not_disclosed"],
        },
        "extraction_audit": result.audit.to_dict(),
    }
    diagnostics: dict[str, Any] = {
        "engine": "v2",
        "elapsed_seconds": result.elapsed_seconds,
        "v2_extraction_audit": result.audit.to_dict(),
        "v2_structure_summary": result.structure_summary,
        "organizer": {
            "engine": "v2",
            "elapsed_seconds": result.elapsed_seconds,
        },
    }
    source_ref = {
        "id": source_id,
        "name": source_name,
        "company": str(source.get("company") or ""),
        "year": str(source.get("year") or ""),
        "status": "done",
        "sha256": str(source.get("sha256") or ""),
        "pages": result.audit.parsed_tables,
        "stored": source.get("stored"),
        "error": "",
        "analysis_warning": "",
    }
    return UnifiedResultEnvelope(
        source=source_ref,
        catalog=catalog,
        facts=[],
        checks=checks,
        coverage=coverage,
        diagnostics=diagnostics,
        reviews=reviews,
        candidate_decisions=[],
        metadata={
            "stage": "reconciliation",
            "producer": "audit_v2",
            "engine": "v2",
            "pipeline_version": "v2.0.0",
            "execution_profile": "v2_structured",
        },
    )


def run_document_to_envelope(
    path: str | Path,
    *,
    source: dict[str, Any],
    tolerance: Decimal = Decimal("1"),
    previous_reviews: Iterable[ReviewDecision | dict[str, Any]] = (),
) -> UnifiedResultEnvelope:
    result = run_audit_v2(path, tolerance=tolerance)
    populate_v2_source_diagnostics(source, result)
    return audit_result_to_envelope(result, source=source, previous_reviews=previous_reviews)


def run_docx_to_envelope(
    path: str | Path,
    *,
    source: dict[str, Any],
    tolerance: Decimal = Decimal("1"),
    previous_reviews: Iterable[ReviewDecision | dict[str, Any]] = (),
) -> UnifiedResultEnvelope:
    return run_document_to_envelope(
        path, source=source, tolerance=tolerance, previous_reviews=previous_reviews,
    )
