"""Project relation gaps and relation-level summaries from ledger rows."""
from __future__ import annotations

from collections import Counter
from typing import Any

from audit_core.contracts.table_relations import TABLE_RELATION_SCHEMA_VERSION

from .gap_taxonomy import GapTaxonomyPolicy, internal_gap_diagnosis
from .relation_gap_summary import (
    GAP_KIND_DOMAINS,
    _gap_reason_counts,
    build_gap_counts_by_kind,
    build_gap_domain_summary,
)
from .table_relation_common import ratio as _ratio


CHECK_METRIC_CONTRACT_VERSION = "R6.1.3-1"


def _state_counts(
    candidate: int,
    passed: int,
    failed: int,
    not_verifiable: int,
    *,
    not_applicable: int = 0,
    candidate_ambiguous: int = 0,
) -> dict[str, Any]:
    executed = passed + failed
    if candidate == 0:
        status = "invalid"
    elif executed == 0:
        status = "incomplete"
    else:
        status = "ok"
    result = {
        "candidate": candidate,
        "eligible": candidate,
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "not_verifiable": not_verifiable,
        "not_applicable": not_applicable,
        "status": status,
    }
    if candidate_ambiguous:
        result["candidate_ambiguous"] = candidate_ambiguous
    return result


def _fact_need_state_counts(
    required: int,
    resolved: int,
    not_verifiable: int,
) -> dict[str, Any]:
    if required == 0:
        status = "invalid"
    elif resolved == 0:
        status = "incomplete"
    else:
        status = "ok"
    return {
        "required": required,
        "resolved": resolved,
        "not_verifiable": not_verifiable,
        "resolution_rate": _ratio(resolved, required),
        "status": status,
    }


def build_relation_gap_ledger(
    table_total_checks: list[dict[str, Any]],
    usage: list[dict[str, Any]],
    note_internal: list[dict[str, Any]],
    *,
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
) -> list[dict[str, Any]]:
    gap_rows: list[dict[str, Any]] = []
    for row in table_total_checks:
        if row["status"] == "not_verifiable":
            gap_reason, gap_subreason, details = internal_gap_diagnosis(
                row["missing_reasons"],
                policy=gap_taxonomy_policy,
            )
            gap_rows.append({
                "kind": "table_total_sum",
                "table_family_id": row["table_family_id"],
                "fact_id": row["total_fact_id"],
                "status": "not_verifiable",
                "gap_reason": gap_reason,
                "gap_subreason": gap_subreason,
                "gap_detail_reasons": details,
                "reasons": list(row["missing_reasons"]),
            })
    for row in usage:
        if row["resolution_status"] != "resolved":
            gap_rows.append({
                "kind": "main_note_usage",
                "table_family_id": row["main_table_family_id"],
                "fact_id": row["main_fact_id"],
                "status": row["resolution_status"],
                "gap_reason": row["gap_reason"],
                "gap_subreason": row["gap_subreason"],
                "gap_detail_reasons": list(row["gap_detail_reasons"]),
                "legacy_gap_reason": row["legacy_gap_reason"],
                "legacy_reasons": list(row["missing_reasons"]),
                "reasons": list(row["missing_reasons"]),
            })
        elif row["comparison_status"] == "not_verifiable":
            gap_rows.append({
                "kind": "main_note_correspondence",
                "table_family_id": row["main_table_family_id"],
                "fact_id": row["main_fact_id"],
                "status": "not_verifiable",
                "gap_reason": row["gap_reason"],
                "gap_subreason": row["gap_subreason"],
                "gap_detail_reasons": list(row["gap_detail_reasons"]),
                "legacy_gap_reason": row["legacy_gap_reason"],
                "legacy_reasons": list(row["missing_reasons"]),
                "reasons": list(row["missing_reasons"]),
            })
    for row in note_internal:
        if row["status"] == "not_verifiable":
            gap_reason, gap_subreason, details = internal_gap_diagnosis(
                row["missing_reasons"],
                policy=gap_taxonomy_policy,
            )
            gap_rows.append({
                "kind": "note_internal_sum",
                "table_family_id": row["table_family_id"],
                "fact_id": row["total_fact_id"],
                "status": "not_verifiable",
                "gap_reason": gap_reason,
                "gap_subreason": gap_subreason,
                "gap_detail_reasons": details,
                "reasons": list(row["missing_reasons"]),
            })
    return gap_rows












def apply_usage_gap_fields(
    gap: dict[str, Any],
    usage: dict[str, Any] | None,
) -> dict[str, Any]:
    """Apply canonical and legacy gap fields to a note-rule diagnostic."""
    gap["legacy_reason"] = str(gap.get("reason") or "")
    if usage is None:
        return gap
    gap["reason"] = str(usage.get("gap_reason") or "") or gap["legacy_reason"]
    gap["subreason"] = str(usage.get("gap_subreason") or "")
    gap["detail_reasons"] = list(usage.get("gap_detail_reasons") or [])
    gap["legacy_gap_reason"] = str(usage.get("legacy_gap_reason") or "")
    gap["path_need_id"] = str(usage.get("path_need_id") or "")
    gap["fact_need_id"] = str(usage.get("fact_need_id") or "")
    return gap


def _main_note_metrics(
    *,
    family_count: int,
    main_tables: list[dict[str, Any]],
    usage: list[dict[str, Any]],
    main_note_checks: list[dict[str, Any]],
) -> dict[str, Any]:
    usage_by_need = {
        str(row.get("reference_need_id") or row.get("main_fact_id") or ""): row
        for row in usage
    }
    usage_by_fact_need = {
        str(row.get("fact_need_id") or row.get("main_fact_id") or ""): row
        for row in usage
    }
    usage_counts = Counter(row["resolution_status"] for row in usage_by_need.values())
    comparison_counts = Counter(row["status"] for row in main_note_checks)
    fact_need_unresolved = sum(
        row["comparison_status"] == "not_verifiable"
        for row in usage_by_fact_need.values()
    )
    comparison_status_counts = Counter(
        row["comparison_status"] for row in usage
    )
    relation_resolution_counts = Counter(
        row["resolution_status"] for row in usage
    )
    linked_note_families = {
        str(family_id)
        for row in usage_by_need.values()
        if row["resolution_status"] == "resolved"
        for family_id in (
            row.get("note_family_ids")
            or [row.get("note_family_id")]
        )
        if family_id
    }
    verified_main_tables = sum(
        row["identity_status"] == "verified" for row in main_tables
    )
    return {
        "check_metric_contract_version": CHECK_METRIC_CONTRACT_VERSION,
        "table_family_count": family_count,
        "main_table_count": len(main_tables),
        "verified_main_table_count": verified_main_tables,
        "main_table_identity_rate": _ratio(verified_main_tables, len(main_tables)),
        "main_note_reference_count": len(usage_by_need),
        "main_note_relation_row_count": len(usage),
        "main_note_resolved_count": usage_counts["resolved"],
        "main_note_ambiguous_count": usage_counts["ambiguous"],
        "main_note_missing_count": usage_counts["missing"],
        "main_note_resolved_relation_row_count": relation_resolution_counts[
            "resolved"
        ],
        "main_note_ambiguous_relation_row_count": relation_resolution_counts[
            "ambiguous"
        ],
        "main_note_missing_relation_row_count": relation_resolution_counts[
            "missing"
        ],
        "main_note_fact_need_count": len(usage_by_fact_need),
        "main_note_fact_need_unresolved_count": fact_need_unresolved,
        "main_note_fact_need_resolution_rate": _ratio(
            len(usage_by_fact_need) - fact_need_unresolved,
            len(usage_by_fact_need),
        ),
        "main_note_resolution_rate": _ratio(
            usage_counts["resolved"], len(usage_by_need),
        ),
        "linked_note_table_count": len(linked_note_families),
        "main_note_checked_count": (
            comparison_counts["passed"] + comparison_counts["failed"]
        ),
        "main_note_passed_count": comparison_counts["passed"],
        "main_note_failed_count": comparison_counts["failed"],
        "main_note_not_verifiable_count": comparison_status_counts[
            "not_verifiable"
        ],
        "main_note_check_coverage": _ratio(
            comparison_counts["passed"] + comparison_counts["failed"],
            len(usage),
        ),
        "main_note_pass_rate": _ratio(
            comparison_counts["passed"],
            comparison_counts["passed"] + comparison_counts["failed"],
        ),
        "main_note_false_link_count": 0,
        "main_note_check_state_counts": _state_counts(
            len(usage),
            comparison_status_counts["passed"],
            comparison_status_counts["failed"],
            comparison_status_counts["not_verifiable"],
        ),
        "main_note_fact_need_state_counts": _fact_need_state_counts(
            len(usage_by_fact_need),
            len(usage_by_fact_need) - fact_need_unresolved,
            fact_need_unresolved,
        ),
    }


def _verification_metrics(
    table_total_checks: list[dict[str, Any]],
    note_internal: list[dict[str, Any]],
) -> dict[str, Any]:
    total_counts = Counter(row["status"] for row in table_total_checks)
    note_counts = Counter(row["status"] for row in note_internal)
    return {
        "check_metric_contract_version": CHECK_METRIC_CONTRACT_VERSION,
        "table_total_check_state_counts": _state_counts(
            len(table_total_checks),
            total_counts["passed"],
            total_counts["failed"],
            total_counts["not_verifiable"],
            candidate_ambiguous=total_counts["candidate_ambiguous"],
        ),
        "table_total_candidate_count": len(table_total_checks),
        "table_total_checked_count": total_counts["passed"] + total_counts["failed"],
        "table_total_passed_count": total_counts["passed"],
        "table_total_failed_count": total_counts["failed"],
        "table_total_not_verifiable_count": total_counts["not_verifiable"],
        "table_total_candidate_ambiguous_count": total_counts["candidate_ambiguous"],
        "table_total_check_coverage": _ratio(
            total_counts["passed"] + total_counts["failed"],
            len(table_total_checks),
        ),
        "table_total_pass_rate": _ratio(
            total_counts["passed"],
            total_counts["passed"] + total_counts["failed"],
        ),
        "note_sum_candidate_count": len(note_internal),
        "note_sum_checked_count": note_counts["passed"] + note_counts["failed"],
        "note_sum_passed_count": note_counts["passed"],
        "note_sum_failed_count": note_counts["failed"],
        "note_sum_not_verifiable_count": note_counts["not_verifiable"],
        "note_sum_check_coverage": _ratio(
            note_counts["passed"] + note_counts["failed"],
            len(note_internal),
        ),
        "note_sum_pass_rate": _ratio(
            note_counts["passed"],
            note_counts["passed"] + note_counts["failed"],
        ),
        "note_sum_check_state_counts": _state_counts(
            len(note_internal),
            note_counts["passed"],
            note_counts["failed"],
            note_counts["not_verifiable"],
            candidate_ambiguous=note_counts["candidate_ambiguous"],
        ),
    }


def build_table_relation_summary(
    *,
    source_id: str,
    source_name: str,
    family_count: int,
    main_tables: list[dict[str, Any]],
    table_total_checks: list[dict[str, Any]],
    usage: list[dict[str, Any]],
    main_note_checks: list[dict[str, Any]],
    note_internal: list[dict[str, Any]],
    gap_rows: list[dict[str, Any]],
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
    data_completeness: dict[str, Any] | None = None,
    amount_binding_gap_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    reason_counts, subreason_counts = _gap_reason_counts(gap_rows)
    reason_by_kind, subreason_by_kind = build_gap_counts_by_kind(gap_rows)
    data_completeness = dict(data_completeness or {})
    amount_binding_gap_summary = dict(amount_binding_gap_summary or {})
    main_note_metrics = _main_note_metrics(
        family_count=family_count,
        main_tables=main_tables,
        usage=usage,
        main_note_checks=main_note_checks,
    )
    verification_metrics = _verification_metrics(table_total_checks, note_internal)
    state_domains = {
        "main_note_relation_rows": dict(
            main_note_metrics["main_note_check_state_counts"]
        ),
        "main_note_fact_needs": dict(
            main_note_metrics["main_note_fact_need_state_counts"]
        ),
        "main_table_total_checks": dict(
            verification_metrics["table_total_check_state_counts"]
        ),
        "note_internal_checks": dict(
            verification_metrics["note_sum_check_state_counts"]
        ),
    }
    return {
        "schema_version": TABLE_RELATION_SCHEMA_VERSION,
        "check_metric_contract_version": CHECK_METRIC_CONTRACT_VERSION,
        "state_domain_contract_version": "R6.2.0-1",
        "gap_taxonomy_version": (
            gap_taxonomy_policy.taxonomy_version
            if gap_taxonomy_policy is not None else ""
        ),
        "gap_taxonomy_sha256": (
            gap_taxonomy_policy.sha256 if gap_taxonomy_policy is not None else ""
        ),
        "gap_taxonomy_source_path": (
            gap_taxonomy_policy.source_path if gap_taxonomy_policy is not None else ""
        ),
        "source_id": source_id,
        "source_name": source_name,
        **main_note_metrics,
        **verification_metrics,
        "state_domains": state_domains,
        "not_verifiable_reason_counts": dict(reason_counts.most_common()),
        "not_verifiable_gap_subreason_counts": dict(subreason_counts.most_common()),
        "relation_gap_counts_by_kind": reason_by_kind,
        "relation_gap_subreason_counts_by_kind": subreason_by_kind,
        "relation_gap_domain_summary": build_gap_domain_summary(
            gap_rows,
            reason_by_kind=reason_by_kind,
            subreason_by_kind=subreason_by_kind,
        ),
        "data_completeness": data_completeness,
        "amount_binding_gap_summary": amount_binding_gap_summary,
        "total_fact_count": int(data_completeness.get("total_fact_count") or 0),
        "main_fact_count": int(data_completeness.get("main_fact_count") or 0),
        "note_fact_count": int(data_completeness.get("note_fact_count") or 0),
        "total_pending_count": int(data_completeness.get("total_pending_count") or 0),
        "main_pending_count": int(data_completeness.get("main_pending_count") or 0),
        "note_pending_count": int(data_completeness.get("note_pending_count") or 0),
        "data_completeness_status": str(data_completeness.get("overall_status") or ""),
        "binding_gap_count": int(amount_binding_gap_summary.get("binding_gap_count") or 0),
        "binding_gap_rate": amount_binding_gap_summary.get("binding_gap_rate"),
        "main_binding_gap_count": int(
            amount_binding_gap_summary.get("main_binding_gap_count") or 0
        ),
        "note_binding_gap_count": int(
            amount_binding_gap_summary.get("note_binding_gap_count") or 0
        ),
        "binding_gap_status": str(amount_binding_gap_summary.get("status") or ""),
    }


__all__ = [
    "build_relation_gap_ledger",
    "build_table_relation_summary",
]
