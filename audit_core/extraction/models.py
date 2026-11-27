"""Stable data contracts for document extraction."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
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
