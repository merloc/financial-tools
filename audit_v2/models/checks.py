"""Deterministic audit check result models for L1 / L2 / L3."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .udm import ExtractionAudit


class CheckLevel:
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


class CheckStatus:
    EXACT_MATCH = "exact_match"
    ROUNDING_MATCH = "rounding_match"
    MISMATCH = "mismatch"
    NOT_VERIFIABLE = "not_verifiable"
    AMBIGUOUS = "ambiguous"
    SCOPE_NOT_DISCLOSED = "scope_not_disclosed"


def evaluate_numeric_status(
    calculated: Decimal,
    disclosed: Decimal,
    tolerance: Decimal = Decimal("1"),
) -> tuple[str, Decimal]:
    """Return (status, difference = calculated - disclosed) using the 3-tier rounding rule."""
    diff = calculated - disclosed
    abs_diff = abs(diff)
    if abs_diff == Decimal("0"):
        return CheckStatus.EXACT_MATCH, diff
    if abs_diff <= tolerance:
        return CheckStatus.ROUNDING_MATCH, diff
    return CheckStatus.MISMATCH, diff


@dataclass
class EvidenceRef:
    table_no: int
    row_idx: int
    col_idx: int
    label: str
    raw_text: str
    value: Decimal | None = None
    role: str = ""  # "component" | "total" | "main" | "note" | "opening" | "closing" | "narrative"

    def to_dict(self) -> dict[str, Any]:
        return {
            "table_no": self.table_no,
            "row_idx": self.row_idx,
            "col_idx": self.col_idx,
            "label": self.label,
            "raw_text": self.raw_text,
            "value": str(self.value) if self.value is not None else None,
            "role": self.role,
        }


@dataclass
class AuditCheck:
    check_id: str
    level: str
    category: str
    statement_or_note: str
    scope: str
    period: str
    title: str
    formula: str
    calculated: Decimal | None
    disclosed: Decimal | None
    difference: Decimal | None
    tolerance: Decimal
    status: str
    reason: str = ""
    currency: str = ""
    unit: str = ""
    evidence: list[EvidenceRef] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class DocumentAuditResult:
    filename: str
    path: str
    audit: ExtractionAudit
    structure_summary: dict[str, Any] = field(default_factory=dict)
    checks: list[AuditCheck] = field(default_factory=list)
    elapsed_seconds: float = 0.0

    def checks_by_level(self, level: str) -> list[AuditCheck]:
        return [c for c in self.checks if c.level == level]

    def level_stats(self, level: str) -> dict[str, int]:
        items = self.checks_by_level(level)
        exact = sum(1 for c in items if c.status == CheckStatus.EXACT_MATCH)
        rounding = sum(1 for c in items if c.status == CheckStatus.ROUNDING_MATCH)
        mismatch = sum(1 for c in items if c.status == CheckStatus.MISMATCH)
        ambiguous = sum(1 for c in items if c.status == CheckStatus.AMBIGUOUS)
        scope_nd = sum(1 for c in items if c.status == CheckStatus.SCOPE_NOT_DISCLOSED)
        nv = sum(1 for c in items if c.status == CheckStatus.NOT_VERIFIABLE)
        executed = exact + rounding + mismatch
        return {
            "total": len(items),
            "executed": executed,
            "passed": exact + rounding,
            "exact_match": exact,
            "rounding_match": rounding,
            "mismatch": mismatch,
            "ambiguous": ambiguous,
            "scope_not_disclosed": scope_nd,
            "not_verifiable": nv,
        }
