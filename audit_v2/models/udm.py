"""Unified Document Model (UDM) — format-agnostic representation of a financial report."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CellStyle:
    top_border: str = ""
    bottom_border: str = ""
    bold: bool = False
    indent_left: int = 0
    indent_first_line: int = 0
    indent_hanging: int = 0
    leading_spaces: int = 0
    alignment: str = ""

    @property
    def has_top_border(self) -> bool:
        return self.top_border in {"single", "double", "thick", "thinThickSmallGap", "thickThinSmallGap"}

    @property
    def has_bottom_border(self) -> bool:
        return self.bottom_border in {"single", "double", "thick", "thinThickSmallGap", "thickThinSmallGap"}

    @property
    def is_double_bottom(self) -> bool:
        return self.bottom_border in {"double", "thinThickSmallGap", "thickThinSmallGap"}

    @property
    def effective_indent(self) -> int:
        # Combine OOXML twips indent with a rough twip equivalent for leading ASCII/full-width spaces.
        return max(0, self.indent_left + self.indent_first_line - self.indent_hanging) + self.leading_spaces * 120


@dataclass
class GridCell:
    row: int
    col: int
    orig_row: int
    orig_col: int
    rowspan: int
    colspan: int
    text: str
    lines: tuple[str, ...] = ()
    style: CellStyle = field(default_factory=CellStyle)
    is_merged_continuation: bool = False


@dataclass
class RawTable:
    table_no: int
    section_idx: int
    active_header: str
    preceding_heading: str
    rows: int
    cols: int
    grid: list[list[GridCell]]
    raw_tc_count: int = 0
    grid_span_gt1: int = 0
    vmerge_count: int = 0
    currency: str = ""
    unit: str = ""
    context_lines: tuple[str, ...] = ()

    def row_texts(self, row_idx: int) -> list[str]:
        if 0 <= row_idx < len(self.grid):
            return [c.text for c in self.grid[row_idx]]
        return []


@dataclass
class ParagraphBlock:
    block_idx: int
    section_idx: int
    text: str
    raw_text: str
    style_id: str = ""
    style_name: str = ""
    outline_lvl: int | None = None
    num_label: str = ""
    num_ilvl: int | None = None
    bold: bool = False
    indent_left: int = 0
    leading_spaces: int = 0


@dataclass
class SectionInfo:
    section_idx: int
    active_header: str
    header_parts: tuple[str, ...] = ()
    currency: str = ""
    unit: str = ""


@dataclass
class ExtractionAudit:
    source_top_tables: int = 0
    parsed_tables: int = 0
    source_nested_tables: int = 0
    total_rows: int = 0
    raw_tc_cells: int = 0
    nonempty_logical_cells: int = 0
    active_headers: int = 0
    total_headers: int = 0
    zombie_headers: tuple[tuple[str, str], ...] = ()
    elapsed_seconds: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "source_top_tables": self.source_top_tables,
            "parsed_tables": self.parsed_tables,
            "source_nested_tables": self.source_nested_tables,
            "table_recovery_rate": (
                round(self.parsed_tables / self.source_top_tables, 4)
                if self.source_top_tables
                else 1.0
            ),
            "total_rows": self.total_rows,
            "raw_tc_cells": self.raw_tc_cells,
            "nonempty_logical_cells": self.nonempty_logical_cells,
            "active_headers": self.active_headers,
            "total_headers": self.total_headers,
            "zombie_header_count": len(self.zombie_headers),
            "elapsed_seconds": round(self.elapsed_seconds, 3),
        }


@dataclass
class DocumentModel:
    path: str
    filename: str
    sections: list[SectionInfo] = field(default_factory=list)
    blocks: list[ParagraphBlock | RawTable] = field(default_factory=list)
    tables: list[RawTable] = field(default_factory=list)
    audit: ExtractionAudit = field(default_factory=ExtractionAudit)
