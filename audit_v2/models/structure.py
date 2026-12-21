"""Structured financial document & table models built from UDM."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

from .udm import CellStyle, DocumentModel, ParagraphBlock


class TableArchetype(str, Enum):
    T1_VERTICAL_SUM = "T1_vertical_sum"
    T2_ROLLFORWARD = "T2_rollforward"
    T3_MATRIX_2D = "T3_matrix_2d"
    T4_MEASURE_COLUMNS = "T4_measure_columns"
    T5_NON_ARITHMETIC = "T5_non_arithmetic"


class ColumnRole(str, Enum):
    LABEL = "label"
    NOTE_REF = "note_ref"
    AMOUNT = "amount"
    RATIO = "ratio"
    RATE = "rate"
    TEXT = "text"


@dataclass(frozen=True)
class PeriodInfo:
    kind: str = "unknown"  # "point" | "duration" | "unknown"
    label: str = ""
    year: int | None = None
    end_date: str = ""
    start_date: str = ""
    balance_edge: str = ""  # "opening" | "closing" | ""


@dataclass
class TableColumn:
    col_idx: int
    role: ColumnRole
    header_path: tuple[str, ...] = ()
    scope: str = "unknown"  # "合并" | "母公司" | "单主体" | "unknown"
    period: PeriodInfo = field(default_factory=PeriodInfo)
    measure_role: str = "default"
    currency: str = ""
    unit: str = ""
    note_chapter_prefix: str = ""
    is_total_col: bool = False
    is_subtotal_col: bool = False
    group_key: tuple[str, ...] = ()

    @property
    def leaf_header(self) -> str:
        return self.header_path[-1] if self.header_path else ""


@dataclass
class TableRow:
    row_idx: int
    phys_table_no: int
    phys_row_idx: int
    label: str
    raw_label: str
    note_ref_raw: str = ""
    note_ref_by_col: dict[int, str] = field(default_factory=dict)
    values: dict[int, Decimal | None] = field(default_factory=dict)
    raw_cells: dict[int, str] = field(default_factory=dict)
    cell_styles: dict[int, CellStyle] = field(default_factory=dict)
    indent: int = 0
    bold: bool = False
    has_top_border: bool = False
    has_bottom_border: bool = False
    is_double_bottom: bool = False
    is_section_header: bool = False
    is_memo: bool = False
    is_total: bool = False
    is_subtotal: bool = False
    sign_hint: int = 1
    parent_row_idx: int | None = None
    block_name: str = ""

    @property
    def has_any_amount(self) -> bool:
        return any(v is not None for v in self.values.values())


@dataclass
class LogicalTable:
    table_id: str
    region: str  # "audit" | "main" | "note" | "supplementary"
    statement_type: str  # e.g. "资产负债表" | "利润表" | "全面收益表" | "股东权益变动表" | "现金流量表" | "附注"
    title: str
    subtitle: str = ""
    note_path: str = ""
    scope: str = "unknown"
    currency: str = ""
    unit: str = ""
    archetype: TableArchetype = TableArchetype.T1_VERTICAL_SUM
    phys_table_nos: tuple[int, ...] = ()
    header_row_count: int = 0
    columns: list[TableColumn] = field(default_factory=list)
    rows: list[TableRow] = field(default_factory=list)
    is_signed_expense_presentation: bool = False
    context_lines: tuple[str, ...] = ()

    @property
    def amount_columns(self) -> list[TableColumn]:
        return [c for c in self.columns if c.role == ColumnRole.AMOUNT]

    @property
    def note_ref_columns(self) -> list[TableColumn]:
        return [c for c in self.columns if c.role == ColumnRole.NOTE_REF]

    @property
    def label_columns(self) -> list[TableColumn]:
        return [c for c in self.columns if c.role == ColumnRole.LABEL]


@dataclass
class OutlineNode:
    node_id: str
    region: str  # "audit" | "main" | "note" | "supplementary"
    level: int
    raw_number: str
    canonical_path: str
    title: str
    scope: str = "unknown"
    currency: str = ""
    unit: str = ""
    parent_id: str | None = None
    children: list[str] = field(default_factory=list)
    tables: list[LogicalTable] = field(default_factory=list)
    paragraphs: list[ParagraphBlock] = field(default_factory=list)


@dataclass
class DocumentStructure:
    document: DocumentModel
    nodes: dict[str, OutlineNode] = field(default_factory=dict)
    root_ids: list[str] = field(default_factory=list)
    main_tables: list[LogicalTable] = field(default_factory=list)
    note_tables: list[LogicalTable] = field(default_factory=list)
    note_index: dict[str, list[OutlineNode]] = field(default_factory=dict)
    all_tables: list[LogicalTable] = field(default_factory=list)
    is_single_entity: bool = False
    default_currency: str = ""
    default_unit: str = ""
