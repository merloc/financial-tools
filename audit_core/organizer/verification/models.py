"""Typed contracts shared by structural evaluation and L1/L2/L3 producers."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol

from audit_core.contracts.results import CheckResult
from audit_core.facts import AmountFact

from ..fact_book import FactBook

VerificationLevel = Literal["L1", "L2", "L3"]

ACHIEVE_PROFILE = "achieve"
LEGACY_PROFILE = "legacy"
CHECK_DOMAIN_DATA_VERIFICATION = "data_verification"


@dataclass(frozen=True)
class StructuralTotalCheck:
    family_id: str
    table_id: str
    total: AmountFact
    components: tuple[AmountFact, ...]
    component_source: str
    inference_reason: str
    calculated: Decimal | None
    difference: Decimal | None
    status: str
    missing_reasons: tuple[str, ...]
    evidence_pages: tuple[int, ...] = ()
    total_label: str = ""
    note_reference: str = ""
    column_index: int = -1
    tolerance: Decimal = Decimal("1")
    role_basis: str = "explicit_role"
    candidate_confidence: float = 1.0
    block_start_row: int | None = None
    block_end_row: int | None = None
    total_row: int | None = None
    dimension_status: str = "matched"
    dimension_unknown: tuple[str, ...] = ()
    column_indices: tuple[int, ...] = ()
    column_totals: tuple[AmountFact, ...] = ()
    column_details: tuple[dict[str, Any], ...] = ()
    component_coefficients: tuple[Decimal, ...] = ()


@dataclass(frozen=True)
class NoteResolution:
    main: AmountFact
    note_reference: str
    reference: Any
    selection: Any
    comparison: Any
    gap: Any
    main_family_id: str
    note_family_id: str
    match_basis: str


@dataclass
class StructuralEvaluation:
    book: FactBook
    families: dict[str, Any]
    facts_by_family: dict[str, list[AmountFact]]
    fact_by_id: dict[str, AmountFact]
    main_facts: list[AmountFact]
    note_facts: list[AmountFact]
    main_total_checks: list[StructuralTotalCheck]
    note_total_checks: list[StructuralTotalCheck]
    note_resolutions: list[NoteResolution]
    usage_rows: list[dict[str, Any]]
    table_catalog: list[dict[str, Any]]
    diagnostics: dict[str, Any] = field(default_factory=dict)
    note_single_component_count: int = 0
    source_id: str = ""
    source_name: str = ""
    main_structural_gaps: list[VerificationGap] = field(default_factory=list)
    note_structural_gaps: list[VerificationGap] = field(default_factory=list)
    structural_diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationGap:
    level: VerificationLevel
    reason_code: str
    reason: str
    main_fact_id: str = ""
    total_fact_id: str = ""
    note_reference: str = ""
    candidate_fact_ids: tuple[str, ...] = ()
    details: tuple[str, ...] = ()
    table_id: str = ""
    column_index: int = -1


@dataclass(frozen=True)
class ProducerResult:
    level: VerificationLevel
    checks: list[CheckResult]
    gaps: list[VerificationGap]
    metrics: dict[str, Any]


class CheckProducer(Protocol):
    level: VerificationLevel

    def produce(self, evaluation: StructuralEvaluation) -> ProducerResult: ...


@dataclass
class ExecutionRunResult:
    checks: list[CheckResult] = field(default_factory=list)
    candidate_decisions: list[Any] = field(default_factory=list)
    relation_gaps: list[dict[str, Any]] = field(default_factory=list)
    note_gaps: list[dict[str, Any]] = field(default_factory=list)
    ledger: list[dict[str, Any]] = field(default_factory=list)
    ledger_summary: dict[str, Any] = field(default_factory=dict)
    level_metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
    gaps: list[VerificationGap] = field(default_factory=list)
    evaluation: StructuralEvaluation | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


__all__ = [
    "ACHIEVE_PROFILE",
    "CHECK_DOMAIN_DATA_VERIFICATION",
    "LEGACY_PROFILE",
    "CheckProducer",
    "ExecutionRunResult",
    "NoteResolution",
    "ProducerResult",
    "StructuralEvaluation",
    "StructuralTotalCheck",
    "VerificationGap",
    "VerificationLevel",
]
