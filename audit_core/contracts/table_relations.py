"""Stable report contract for R2 table-family and note relationships."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


TABLE_RELATION_SCHEMA_VERSION = 2


@dataclass
class TableFamily:
    table_family_id: str
    role: str
    statement_type: str
    scope: str
    periods: list[str] = field(default_factory=list)
    currency: str = ""
    unit: str = ""
    page_ranges: list[list[int]] = field(default_factory=list)
    table_ids: list[str] = field(default_factory=list)
    row_count: int = 0
    fact_count: int = 0
    note_reference_row_count: int = 0
    status: str = "candidate"
    identity_evidence_pages: list[int] = field(default_factory=list)
    missing_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableFamily":
        return cls(
            table_family_id=str(data.get("table_family_id") or ""),
            role=str(data.get("role") or "candidate"),
            statement_type=str(data.get("statement_type") or "未知表格"),
            scope=str(data.get("scope") or "unknown"),
            periods=[str(value) for value in data.get("periods") or []],
            currency=str(data.get("currency") or ""),
            unit=str(data.get("unit") or ""),
            page_ranges=[
                [int(value) for value in item]
                for item in data.get("page_ranges") or []
                if isinstance(item, (list, tuple))
            ],
            table_ids=[str(value) for value in data.get("table_ids") or []],
            row_count=int(data.get("row_count") or 0),
            fact_count=int(data.get("fact_count") or 0),
            note_reference_row_count=int(data.get("note_reference_row_count") or 0),
            status=str(data.get("status") or "candidate"),
            identity_evidence_pages=[
                int(value) for value in data.get("identity_evidence_pages") or []
                if value is not None
            ],
            missing_reasons=[str(value) for value in data.get("missing_reasons") or []],
        )


@dataclass
class TableRelationReport:
    schema_version: int = TABLE_RELATION_SCHEMA_VERSION
    main_statement_tables: list[dict[str, Any]] = field(default_factory=list)
    main_note_usage_ledger: list[dict[str, Any]] = field(default_factory=list)
    table_total_checks: list[dict[str, Any]] = field(default_factory=list)
    main_note_checks: list[dict[str, Any]] = field(default_factory=list)
    note_internal_sum_checks: list[dict[str, Any]] = field(default_factory=list)
    table_verification_summary: list[dict[str, Any]] = field(default_factory=list)
    relation_gap_ledger: list[dict[str, Any]] = field(default_factory=list)
    data_completeness: dict[str, Any] = field(default_factory=dict)
    amount_binding_gaps: list[dict[str, Any]] = field(default_factory=list)
    amount_binding_gap_summary: dict[str, Any] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "main_statement_tables": list(self.main_statement_tables),
            "main_note_usage_ledger": list(self.main_note_usage_ledger),
            "table_total_checks": list(self.table_total_checks),
            "main_note_checks": list(self.main_note_checks),
            "note_internal_sum_checks": list(self.note_internal_sum_checks),
            "table_verification_summary": list(self.table_verification_summary),
            "relation_gap_ledger": list(self.relation_gap_ledger),
            "data_completeness": dict(self.data_completeness),
            "amount_binding_gaps": list(self.amount_binding_gaps),
            "amount_binding_gap_summary": dict(self.amount_binding_gap_summary),
            "summary": dict(self.summary),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableRelationReport":
        return cls(
            schema_version=int(data.get("schema_version") or TABLE_RELATION_SCHEMA_VERSION),
            main_statement_tables=list(data.get("main_statement_tables") or []),
            main_note_usage_ledger=list(data.get("main_note_usage_ledger") or []),
            table_total_checks=list(data.get("table_total_checks") or []),
            main_note_checks=list(data.get("main_note_checks") or []),
            note_internal_sum_checks=list(data.get("note_internal_sum_checks") or []),
            table_verification_summary=list(data.get("table_verification_summary") or []),
            relation_gap_ledger=list(data.get("relation_gap_ledger") or []),
            data_completeness=dict(data.get("data_completeness") or {}),
            amount_binding_gaps=list(data.get("amount_binding_gaps") or []),
            amount_binding_gap_summary=dict(data.get("amount_binding_gap_summary") or {}),
            summary=dict(data.get("summary") or {}),
        )


__all__ = [
    "TABLE_RELATION_SCHEMA_VERSION",
    "TableFamily",
    "TableRelationReport",
]
