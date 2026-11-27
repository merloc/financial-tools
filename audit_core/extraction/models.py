"""Stable data contracts for document extraction."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any


SCHEMA_VERSION = 1


@dataclass
class Evidence:
    page: int | None = None
    location: str = ""
    text: str = ""
    method: str = ""
    confidence: float = 0.0
    block_ids: list[str] = field(default_factory=list)


@dataclass
class CandidateRegion:
    id: str
    page: int | None
    location: str
    bbox: list[float] | None = None
    title: str = ""
    statement: str = "未知表格"
    status: str = "candidate_found"
    signals: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    method: str = ""
    source_version: str = ""
    confidence: float = 0.0
    raw_text: str = ""
    quality: dict[str, Any] = field(default_factory=dict)
    recovery: dict[str, Any] = field(default_factory=dict)
    table_rows: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


@dataclass
class SourceCell:
    row: int
    column: int
    raw_text: str
    page: int | None = None
    location: str = ""
    bbox: list[float] | None = None
    method: str = ""
    source_version: str = ""
    normalized_value: str | None = None
    status: str = "field_pending"
    pending_reasons: list[str] = field(default_factory=list)
    alternatives: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


@dataclass
class ExtractionRecord:
    id: str
    source_id: str
    source_name: str
    raw_subject: str
    standard_concept: str = ""
    concept_candidates: list[dict[str, Any]] = field(default_factory=list)
    raw_amount: str = ""
    normalized_value: str | None = None
    statement: str = ""
    report_category: str = ""
    period: str = ""
    scope: str = ""
    currency: str = ""
    unit: str = ""
    note_reference: str = ""
    page: int | None = None
    location: str = ""
    method: str = ""
    confidence: float = 0.0
    status: str = "review_required"
    match_basis: str = ""
    conversion: dict[str, str] | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    pending_reasons: list[str] = field(default_factory=list)
    review: dict[str, Any] | None = None
    schema_version: int = SCHEMA_VERSION

    def to_dict(self):
        return asdict(self)


@dataclass
class StatementSection:
    name: str
    raw_title: str
    pages: list[int | None] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    periods: list[str] = field(default_factory=list)
    scopes: list[str] = field(default_factory=list)
    columns: list[dict[str, str]] = field(default_factory=list)
    currency: str = ""
    unit: str = ""
    header_rows: list[list[str]] = field(default_factory=list)
    continuation_of: str | None = None
    confidence: float = 0.0
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)
@dataclass
class TableCell:
    """One value-bearing cell in a note table."""

    row: int
    column: int
    raw_text: str
    label: str = ""
    value: Decimal | None = None
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    method: str = ""
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["value"] = str(self.value) if self.value is not None else None
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableCell":
        return cls(
            row=int(data.get("row") or 0), column=int(data.get("column") or 0),
            raw_text=str(data.get("raw_text") or ""), label=str(data.get("label") or ""),
            value=Decimal(str(data["value"])) if data.get("value") not in (None, "") else None,
            page=data.get("page"), bbox=tuple(data["bbox"]) if data.get("bbox") else None,
            method=str(data.get("method") or ""), confidence=float(data.get("confidence") or 0),
        )


@dataclass
class TableColumn:
    """Semantic description of a note table column."""

    index: int
    headers: list[str] = field(default_factory=list)
    period: dict[str, Any] = field(default_factory=dict)
    scope: str = "unknown"
    role: str = "unknown"
    currency: str = ""
    unit: str = ""
    header_page: int | None = None
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableColumn":
        return cls(
            index=int(data.get("index") or 0), headers=list(data.get("headers") or []),
            period=dict(data.get("period") or {}), scope=str(data.get("scope") or "unknown"),
            role=str(data.get("role") or "unknown"), currency=str(data.get("currency") or ""),
            unit=str(data.get("unit") or ""), header_page=data.get("header_page"),
            evidence=list(data.get("evidence") or []),
        )


@dataclass
class Table:
    """Structured note table with explicit columns and cells."""

    id: str
    note_path: list[str]
    page: int | None
    title: str
    columns: list[TableColumn] = field(default_factory=list)
    cells: list[TableCell] = field(default_factory=list)
    continuation_of: str | None = None
    source_method: str = ""
    quality: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        return {**result, "cells": [cell.to_dict() for cell in self.cells]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Table":
        return cls(
            id=str(data.get("id") or ""), note_path=list(data.get("note_path") or []),
            page=data.get("page"), title=str(data.get("title") or ""),
            columns=[TableColumn.from_dict(item) for item in data.get("columns") or []],
            cells=[TableCell.from_dict(item) for item in data.get("cells") or []],
            continuation_of=data.get("continuation_of"),
            source_method=str(data.get("source_method") or ""), quality=str(data.get("quality") or "unknown"),
        )
