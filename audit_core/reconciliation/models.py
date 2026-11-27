"""Explicit domain result shared by acquisition, reconciliation and export."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from audit_core.facts import AmountFact, CandidateDecision
from audit_core.extraction.models import Table
from audit_core.extraction.note_tree import NoteNode


@dataclass
class ReconciliationResult:
    """A source-level audit result.

    ``checks`` retain the public result dictionaries consumed by the current web
    and Excel presentation layers. The explicit facts and structural objects are
    the domain inputs from which those checks were produced.
    """

    status: str = "PENDING"
    checks: list[dict[str, Any]] = field(default_factory=list)
    source_id: str = ""
    source_name: str = ""
    document_sha256: str = ""
    facts: list[AmountFact] = field(default_factory=list)
    candidate_decisions: list[CandidateDecision] = field(default_factory=list)
    note_nodes: list[NoteNode] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    quality: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    generated_version: str = ""

    @property
    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for check in self.checks:
            status = str(check.get("status") or "UNKNOWN")
            counts[status] = counts.get(status, 0) + 1
        return {"total": len(self.checks), **counts}

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "source_id": self.source_id,
            "source_name": self.source_name,
            "document_sha256": self.document_sha256,
            "summary": self.summary,
            "checks": self.checks,
            "facts": [fact.to_dict() for fact in self.facts],
            "candidate_decisions": [decision.to_dict() for decision in self.candidate_decisions],
            "note_nodes": [node.to_dict() for node in self.note_nodes],
            "tables": [table.to_dict() for table in self.tables],
            "quality": self.quality,
            "diagnostics": self.diagnostics,
            "reason": self.reason,
            "generated_version": self.generated_version,
        }

    @classmethod
    def from_checks(cls, source: dict[str, Any], checks: list[dict[str, Any]], *,
                    status: str = "COMPLETED", facts: list[AmountFact] | None = None,
                    candidate_decisions: list[CandidateDecision] | None = None,
                    note_nodes: list[NoteNode] | None = None,
                    tables: list[Table] | None = None,
                    generated_version: str = "") -> "ReconciliationResult":
        return cls(
            status=status,
            checks=list(checks),
            source_id=str(source.get("id") or ""),
            source_name=str(source.get("name") or ""),
            document_sha256=str(source.get("sha256") or source.get("diagnostics", {}).get("input", {}).get("sha256") or ""),
            facts=list(facts or []),
            candidate_decisions=list(candidate_decisions or []),
            note_nodes=list(note_nodes or []),
            tables=list(tables or []),
            quality=dict(source.get("quality_report") or {}),
            diagnostics=dict(source.get("diagnostics") or {}),
            reason=str(source.get("error") or ""),
            generated_version=generated_version,
        )
