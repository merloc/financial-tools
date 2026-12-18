"""Isolated contracts for generic financial-table extraction.

These objects describe only document geometry, table structure and extracted
facts.  They deliberately contain no reconciliation status or audit verdict.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any


GENERIC_EXTRACTION_SCHEMA_VERSION = 1


def _bbox(value):
    if value is None:
        return None
    try:
        return [float(item) for item in value]
    except (TypeError, ValueError):
        return None


@dataclass
class DocumentPage:
    page_number: int | None
    location: str = ""
    text: str = ""
    raw: str = ""
    method: str = ""
    confidence: float = 0.0
    blocks: list[dict[str, Any]] = field(default_factory=list)
    words: list[dict[str, Any]] = field(default_factory=list)
    width: float = 0.0
    height: float = 0.0
    visual_table_evidence: list[dict[str, Any]] = field(default_factory=list)
    cells: list[str] = field(default_factory=list)
    table_index: int | None = None
    row_index: int | None = None
    node_type: str = ""
    source_version: str = ""
    original_text: str = ""
    original_raw: str = ""
    ocr_alternative: dict[str, Any] = field(default_factory=dict)
    ocr_merge: dict[str, Any] = field(default_factory=dict)
    token_sources: dict[str, Any] = field(default_factory=dict)
    coverage: dict[str, Any] = field(default_factory=dict)
    ocr_evidence: list[dict[str, Any]] = field(default_factory=list)
    geometry: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DocumentPage":
        return cls(
            page_number=data.get("page_number", data.get("page")),
            location=str(data.get("location") or ""),
            text=str(data.get("text") or ""),
            raw=str(data.get("raw") or ""),
            method=str(data.get("method") or ""),
            confidence=float(data.get("confidence") or 0),
            blocks=list(data.get("blocks") or []),
            words=list(data.get("words") or []),
            width=float(data.get("width") or 0),
            height=float(data.get("height") or 0),
            visual_table_evidence=list(data.get("visual_table_evidence", data.get("visual_tables")) or []),
            cells=list(data.get("cells") or []),
            table_index=data.get("table_index"),
            row_index=data.get("row_index"),
            node_type=str(data.get("node_type") or ""),
            source_version=str(data.get("source_version") or ""),
            original_text=str(data.get("original_text") or ""),
            original_raw=str(data.get("original_raw") or ""),
            ocr_alternative=dict(data.get("ocr_alternative") or {}),
            ocr_merge=dict(data.get("ocr_merge") or {}),
            token_sources=dict(data.get("token_sources") or {}),
            coverage=dict(data.get("coverage") or {}),
            ocr_evidence=list(data.get("ocr_evidence") or []),
            geometry=dict(data.get("geometry", data.get("page_geometry")) or {}),
            extra=dict(data.get("extra") or {}),
        )


@dataclass
class GridLine:
    """One visual text line used while reconstructing a table grid."""

    index: int
    text: str
    bbox: list[float] | None = None
    tokens: list[dict[str, Any]] = field(default_factory=list)
    numeric_tokens: list[dict[str, Any]] = field(default_factory=list)
    confidence: float = 0.0
    period_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TableGridCell:
    row: int
    column: int
    raw_text: str
    bbox: list[float] | None = None
    page: int | None = None
    method: str = ""
    confidence: float = 0.0
    normalized_value: Decimal | None = None
    amount_kind: str = "missing"
    status: str = "field_pending"
    reasons: list[str] = field(default_factory=list)
    label_source: str = ""
    amount_source: str = ""
    region_id: str = ""
    source_row: int | None = None
    source_column: int | None = None
    source_span: int = 1
    source_v_merge: str = ""

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["normalized_value"] = str(self.normalized_value) if self.normalized_value is not None else None
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableGridCell":
        value = data.get("normalized_value")
        return cls(
            row=int(data.get("row") or 0), column=int(data.get("column") or 0),
            raw_text=str(data.get("raw_text") or ""), bbox=_bbox(data.get("bbox")),
            page=data.get("page"), method=str(data.get("method") or ""),
            confidence=float(data.get("confidence") or 0),
            normalized_value=Decimal(str(value)) if value not in (None, "") else None,
            amount_kind=str(data.get("amount_kind") or "missing"),
            status=str(data.get("status") or "field_pending"),
            reasons=list(data.get("reasons") or []),
            label_source=str(data.get("label_source") or ""),
            amount_source=str(data.get("amount_source") or ""),
            region_id=str(data.get("region_id") or ""),
            source_row=data.get("source_row"),
            source_column=data.get("source_column"),
            source_span=max(1, int(data.get("source_span") or 1)),
            source_v_merge=str(data.get("source_v_merge") or ""),
        )


@dataclass
class TableGridRow:
    index: int
    label: str
    cells: list[TableGridCell] = field(default_factory=list)
    bbox: list[float] | None = None
    page: int | None = None
    role: str = "item"
    level: int = 0
    parent_row: int | None = None
    label_x: float | None = None
    status: str = "structure_recovered"
    reasons: list[str] = field(default_factory=list)
    source_row: int | None = None
    raw_cells: list[dict[str, Any]] = field(default_factory=list)
    period_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            **{key: value for key, value in asdict(self).items() if key != "cells"},
            "cells": [cell.to_dict() for cell in self.cells],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableGridRow":
        return cls(
            index=int(data.get("index") or 0), label=str(data.get("label") or ""),
            cells=[TableGridCell.from_dict(item) for item in data.get("cells") or []],
            bbox=_bbox(data.get("bbox")), page=data.get("page"),
            role=str(data.get("role") or "item"),
            level=int(data.get("level") or 0),
            parent_row=data.get("parent_row"),
            label_x=float(data["label_x"]) if data.get("label_x") is not None else None,
            status=str(data.get("status") or "structure_recovered"),
            reasons=list(data.get("reasons") or []),
            source_row=data.get("source_row"),
            raw_cells=[dict(item) for item in data.get("raw_cells") or []],
            period_text=str(data.get("period_text") or ""),
        )


@dataclass
class TableGridColumn:
    index: int
    header_texts: list[str] = field(default_factory=list)
    header_path: list[str] = field(default_factory=list)
    column_group: str = ""
    parent_column: int | None = None
    period: dict[str, Any] = field(default_factory=dict)
    scope: str = "unknown"
    role: str = "unknown"
    currency: str = ""
    unit: str = ""
    x_center: float | None = None
    support: int = 0
    confidence: float = 0.0
    status: str = "header_unbound"
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableGridColumn":
        return cls(
            index=int(data.get("index") or 0),
            header_texts=list(data.get("header_texts") or []),
            header_path=list(data.get("header_path") or []),
            column_group=str(data.get("column_group") or ""),
            parent_column=(
                int(data["parent_column"])
                if data.get("parent_column") is not None else None
            ),
            period=dict(data.get("period") or {}),
            scope=str(data.get("scope") or "unknown"),
            role=str(data.get("role") or "unknown"),
            currency=str(data.get("currency") or ""),
            unit=str(data.get("unit") or ""),
            x_center=float(data["x_center"]) if data.get("x_center") is not None else None,
            support=int(data.get("support") or 0),
            confidence=float(data.get("confidence") or 0),
            status=str(data.get("status") or "header_unbound"),
            reasons=list(data.get("reasons") or []),
        )


@dataclass(frozen=True)
class NoteReferenceEvidence:
    table_reference: str = ""
    row_reference: str = ""
    resolved_reference: str = ""
    source: str = "absent"
    confidence: str = "none"
    references: tuple[str, ...] = ()
    source_text: str = ""
    parse_basis: str = ""
    rejected_references: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["references"] = list(self.references)
        result["rejected_references"] = list(self.rejected_references)
        return result


@dataclass
class TableRegion:
    id: str
    page: int | None
    bbox: list[float] | None
    kind: str
    confidence: float
    method: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableRegion":
        return cls(
            id=str(data.get("id") or ""),
            page=data.get("page"),
            bbox=_bbox(data.get("bbox")),
            kind=str(data.get("kind") or "table_region"),
            confidence=float(data.get("confidence") or 0),
            method=str(data.get("method") or "deterministic"),
            evidence=dict(data.get("evidence") or {}),
        )


@dataclass
class TableGrid:
    id: str
    page: int | None
    title: str = ""
    statement_type: str = "未知表格"
    bbox: list[float] | None = None
    columns: list[TableGridColumn] = field(default_factory=list)
    rows: list[TableGridRow] = field(default_factory=list)
    header_rows: list[list[str]] = field(default_factory=list)
    scope: str = "unknown"
    currency: str = ""
    unit: str = ""
    source_method: str = ""
    confidence: float = 0.0
    status: str = "candidate_found"
    reasons: list[str] = field(default_factory=list)
    continuation_of: str | None = None
    node_id: str = ""
    parent_node_id: str | None = None
    context_kind: str = "unknown"
    note_reference: str = ""
    note_title: str = ""
    context_path: list[str] = field(default_factory=list)
    context_confidence: float = 0.0
    context_candidates: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    source_format: str = ""
    table_index: int | None = None
    section_index: int | None = None
    block_index: int | None = None
    caption: str = ""
    section_header_texts: list[str] = field(default_factory=list)
    source_columns: list[dict[str, Any]] = field(default_factory=list)
    source_grid: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            **{key: value for key, value in asdict(self).items() if key not in ("columns", "rows")},
            "columns": [column.to_dict() for column in self.columns],
            "rows": [row.to_dict() for row in self.rows],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TableGrid":
        return cls(
            id=str(data.get("id") or ""), page=data.get("page"),
            title=str(data.get("title") or ""),
            statement_type=str(data.get("statement_type") or "未知表格"),
            bbox=_bbox(data.get("bbox")),
            columns=[TableGridColumn.from_dict(item) for item in data.get("columns") or []],
            rows=[TableGridRow.from_dict(item) for item in data.get("rows") or []],
            header_rows=[list(row) for row in data.get("header_rows") or []],
            scope=str(data.get("scope") or "unknown"),
            currency=str(data.get("currency") or ""),
            unit=str(data.get("unit") or ""),
            source_method=str(data.get("source_method") or ""),
            confidence=float(data.get("confidence") or 0),
            status=str(data.get("status") or "candidate_found"),
            reasons=list(data.get("reasons") or []),
            continuation_of=data.get("continuation_of"),
            node_id=str(data.get("node_id") or ""),
            parent_node_id=data.get("parent_node_id"),
            context_kind=str(data.get("context_kind") or "unknown"),
            note_reference=str(data.get("note_reference") or ""),
            note_title=str(data.get("note_title") or ""),
            context_path=[str(value) for value in data.get("context_path") or []],
            context_confidence=float(data.get("context_confidence") or 0),
            context_candidates=list(data.get("context_candidates") or []),
            evidence=list(data.get("evidence") or []),
            source_format=str(data.get("source_format") or ""),
            table_index=data.get("table_index"),
            section_index=data.get("section_index"),
            block_index=data.get("block_index"),
            caption=str(data.get("caption") or ""),
            section_header_texts=[
                str(value) for value in data.get("section_header_texts") or []
            ],
            source_columns=[
                dict(item) for item in data.get("source_columns") or []
            ],
            source_grid=[
                dict(item) for item in data.get("source_grid") or []
            ],
        )


@dataclass
class StatementSection:
    statement_type: str
    title: str
    pages: list[int | None] = field(default_factory=list)
    table_ids: list[str] = field(default_factory=list)
    periods: list[str] = field(default_factory=list)
    scopes: list[str] = field(default_factory=list)
    currency: str = ""
    unit: str = ""
    confidence: float = 0.0
    status: str = "structure_recovered"
    reasons: list[str] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StatementSection":
        return cls(
            statement_type=str(data.get("statement_type") or "未知表格"),
            title=str(data.get("title") or ""),
            pages=list(data.get("pages") or []),
            table_ids=list(data.get("table_ids") or []),
            periods=list(data.get("periods") or []),
            scopes=list(data.get("scopes") or []),
            currency=str(data.get("currency") or ""),
            unit=str(data.get("unit") or ""),
            confidence=float(data.get("confidence") or 0),
            status=str(data.get("status") or "structure_recovered"),
            reasons=list(data.get("reasons") or []),
            evidence=list(data.get("evidence") or []),
        )


@dataclass
class AmountCell:
    """A parsed amount cell with all available semantic bindings."""

    table_id: str
    row: int
    column: int
    label: str
    raw_amount: str
    value: Decimal | None
    page: int | None = None
    bbox: list[float] | None = None
    period: dict[str, Any] = field(default_factory=dict)
    scope: str = "unknown"
    currency: str = ""
    unit: str = ""
    role: str = "reported_amount"
    concept_id: str = ""
    concept_name: str = ""
    concept_match_basis: str = ""
    concept_kind: str = "unresolved"
    binding_kind: str = "pending"
    row_role: str = "item"
    row_level: int = 0
    parent_row: int | None = None
    parent_label: str = ""
    method: str = ""
    confidence: float = 0.0
    status: str = "bound"
    reasons: list[str] = field(default_factory=list)
    label_source: str = ""
    amount_source: str = ""
    region_id: str = ""
    context_kind: str = "unknown"
    context_path: list[str] = field(default_factory=list)
    document_node_id: str = ""
    parent_table_id: str = ""
    note_reference: str = ""
    note_title: str = ""
    context_confidence: float = 0.0
    context_basis: str = ""
    binding: dict[str, Any] = field(default_factory=dict)
    source_row: int | None = None
    source_column: int | None = None
    source_span: int = 1

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["value"] = str(self.value) if self.value is not None else None
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AmountCell":
        return cls(
            table_id=str(data.get("table_id") or ""), row=int(data.get("row") or 0),
            column=int(data.get("column") or 0), label=str(data.get("label") or ""),
            raw_amount=str(data.get("raw_amount") or ""), value=(Decimal(str(data["value"])) if data.get("value") not in (None, "") else None),
            page=data.get("page"), bbox=_bbox(data.get("bbox")),
            period=dict(data.get("period") or {}), scope=str(data.get("scope") or "unknown"),
            currency=str(data.get("currency") or ""), unit=str(data.get("unit") or ""),
            role=str(data.get("role") or "reported_amount"),
            concept_id=str(data.get("concept_id") or ""),
            concept_name=str(data.get("concept_name") or ""),
            concept_match_basis=str(data.get("concept_match_basis") or ""),
            concept_kind=str(data.get("concept_kind") or "unresolved"),
            binding_kind=str(data.get("binding_kind") or "pending"),
            row_role=str(data.get("row_role") or "item"),
            row_level=int(data.get("row_level") or 0),
            parent_row=data.get("parent_row"),
            parent_label=str(data.get("parent_label") or ""),
            method=str(data.get("method") or ""), confidence=float(data.get("confidence") or 0),
            status=str(data.get("status") or "bound"), reasons=list(data.get("reasons") or []),
            label_source=str(data.get("label_source") or ""),
            amount_source=str(data.get("amount_source") or ""),
            region_id=str(data.get("region_id") or ""),
            context_kind=str(data.get("context_kind") or "unknown"),
            context_path=[str(value) for value in data.get("context_path") or []],
            document_node_id=str(data.get("document_node_id") or ""),
            parent_table_id=str(data.get("parent_table_id") or ""),
            note_reference=str(data.get("note_reference") or ""),
            note_title=str(data.get("note_title") or ""),
            context_confidence=float(data.get("context_confidence") or 0),
            context_basis=str(data.get("context_basis") or ""),
            binding=dict(data.get("binding") or {}),
            source_row=data.get("source_row"),
            source_column=data.get("source_column"),
            source_span=max(1, int(data.get("source_span") or 1)),
        )


@dataclass
class PendingAmount:
    table_id: str
    page: int | None
    row: int | None
    column: int | None
    label: str
    raw_amount: str
    reasons: list[str] = field(default_factory=list)
    bbox: list[float] | None = None
    method: str = ""
    confidence: float = 0.0
    evidence: dict[str, Any] = field(default_factory=dict)
    region_id: str = ""
    label_source: str = ""
    amount_source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PendingAmount":
        return cls(
            table_id=str(data.get("table_id") or ""), page=data.get("page"),
            row=data.get("row"), column=data.get("column"),
            label=str(data.get("label") or ""), raw_amount=str(data.get("raw_amount") or ""),
            reasons=list(data.get("reasons") or []), bbox=_bbox(data.get("bbox")),
            method=str(data.get("method") or ""), confidence=float(data.get("confidence") or 0),
            evidence=dict(data.get("evidence") or {}),
            region_id=str(data.get("region_id") or ""),
            label_source=str(data.get("label_source") or ""),
            amount_source=str(data.get("amount_source") or ""),
        )


@dataclass
class GenericExtractionResult:
    pages: list[DocumentPage] = field(default_factory=list)
    tables: list[TableGrid] = field(default_factory=list)
    sections: list[StatementSection] = field(default_factory=list)
    amount_cells: list[AmountCell] = field(default_factory=list)
    facts: list[Any] = field(default_factory=list)
    pending_items: list[PendingAmount] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: int = GENERIC_EXTRACTION_SCHEMA_VERSION
    page_coverage: list[dict[str, Any]] = field(default_factory=list)
    ocr_plan: dict[str, Any] = field(default_factory=dict)
    document_structure: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "pages": [page.to_dict() for page in self.pages],
            "tables": [table.to_dict() for table in self.tables],
            "sections": [section.to_dict() for section in self.sections],
            "amount_cells": [cell.to_dict() for cell in self.amount_cells],
            "facts": [fact.to_dict() if hasattr(fact, "to_dict") else dict(fact) for fact in self.facts],
            "pending_items": [item.to_dict() for item in self.pending_items],
            "diagnostics": self.diagnostics,
            "page_coverage": list(self.page_coverage),
            "ocr_plan": dict(self.ocr_plan),
            "document_structure": dict(self.document_structure),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GenericExtractionResult":
        # Facts intentionally stay as dictionaries here; they belong to the
        # shared AmountFact contract owned by the facts layer.
        return cls(
            pages=[DocumentPage.from_dict(item) for item in data.get("pages") or []],
            tables=[TableGrid.from_dict(item) for item in data.get("tables") or []],
            sections=[StatementSection.from_dict(item) for item in data.get("sections") or []],
            amount_cells=[AmountCell.from_dict(item) for item in data.get("amount_cells") or []],
            facts=list(data.get("facts") or []),
            pending_items=[PendingAmount.from_dict(item) for item in data.get("pending_items") or []],
            diagnostics=dict(data.get("diagnostics") or {}),
            schema_version=int(data.get("schema_version") or GENERIC_EXTRACTION_SCHEMA_VERSION),
            page_coverage=list(data.get("page_coverage") or []),
            ocr_plan=dict(data.get("ocr_plan") or {}),
            document_structure=dict(data.get("document_structure") or {}),
        )
