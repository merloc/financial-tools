"""Construct a single auditable result without re-reading the source document."""
from __future__ import annotations

from typing import Any

from audit_core.extraction.models import Table
from audit_core.extraction.note_tree import NoteNode
from audit_core.facts import AmountFact, CandidateDecision

from .models import ReconciliationResult


def result_status(source_status: str, checks: list[dict[str, Any]]) -> str:
    if source_status == "failed":
        return "FAILED"
    if source_status == "unsupported":
        return "NOT_SUPPORTED"
    if source_status == "queued":
        return "PENDING"
    if source_status == "processing":
        return "IN_PROGRESS"
    if any(check.get("status") == "不一致" for check in checks):
        return "COMPLETED_WITH_DIFFERENCES"
    if any(check.get("status") in ("待人工复核", "已解释/待确认") for check in checks):
        return "COMPLETED_WITH_REVIEW"
    return "COMPLETED"


def build_reconciliation_result(source: dict[str, Any], checks: list[dict[str, Any]], *,
                                status: str | None = None,
                                facts: list[AmountFact] | None = None,
                                candidate_decisions: list[CandidateDecision] | None = None,
                                note_nodes: list[NoteNode] | None = None,
                                tables: list[Table] | None = None,
                                generated_version: str = "") -> ReconciliationResult:
    """Create the unified result from frozen facts, structures and checks."""
    return ReconciliationResult.from_checks(
        source, checks,
        status=status or result_status(str(source.get("status") or ""), checks),
        facts=facts, candidate_decisions=candidate_decisions,
        note_nodes=note_nodes, tables=tables, generated_version=generated_version,
    )


def build_acquisition_result(source: dict[str, Any], *, facts: list[AmountFact] | None = None,
                             candidate_decisions: list[CandidateDecision] | None = None,
                             note_nodes: list[NoteNode] | None = None,
                             tables: list[Table] | None = None,
                             generated_version: str = "") -> ReconciliationResult:
    """Represent a data-only task without manufacturing reconciliation conclusions."""
    return ReconciliationResult.from_checks(
        source, [], status="ACQUISITION_ONLY", facts=facts,
        candidate_decisions=candidate_decisions, note_nodes=note_nodes,
        tables=tables, generated_version=generated_version,
    )
