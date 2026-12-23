"""Logical merging of page-split physical tables for main statements and note continuations."""
from __future__ import annotations

import re

from audit_v2.models.structure import ColumnRole, LogicalTable, TableArchetype
from .table_parser import _classify_archetype, _detect_signed_expense
from .text_utils import compact, to_simplified

_MERGEABLE_MAIN_TYPES = {"资产负债表", "利润表", "全面收益表", "现金流量表"}
_CONT_HINT_RE = re.compile(r"续|continued|cont\.", re.IGNORECASE)


def _column_signature(table: LogicalTable) -> list[tuple[str, str, str, str]]:
    """Semantic signature of AMOUNT columns for safe continuation merging."""
    return [
        (
            c.scope,
            c.period.label or "",
            c.measure_role,
            c.leaf_header,
        )
        for c in table.amount_columns
    ]


_OPENING_ROW_RE = re.compile(r"1月1日|年初余额|期初余额|at1january", re.IGNORECASE)
_CLOSING_ROW_RE = re.compile(r"12月31日|年末余额|期末余额|at31december", re.IGNORECASE)


def _can_merge_pair(prev: LogicalTable, curr: LogicalTable) -> bool:
    if prev.region != curr.region:
        return False
    # Allow merging a single reporting year's equity change table split vertically across consecutive pages,
    # while never merging separate years or differing column layouts.
    if prev.statement_type == "股东权益变动表" or curr.statement_type == "股东权益变动表":
        if (
            prev.region == "main"
            and prev.statement_type == "股东权益变动表"
            and curr.statement_type == "股东权益变动表"
            and prev.scope == curr.scope
            and len(prev.amount_columns) == len(curr.amount_columns) >= 4
            and curr.phys_table_nos[0] - prev.phys_table_nos[-1] <= 1
        ):
            prev_has_open = any(not r.is_section_header and _OPENING_ROW_RE.search(compact(r.label)) for r in prev.rows)
            prev_has_close = any(not r.is_section_header and _CLOSING_ROW_RE.search(compact(r.label)) for r in prev.rows)
            curr_has_open = any(not r.is_section_header and _OPENING_ROW_RE.search(compact(r.label)) for r in curr.rows)
            if prev_has_open and not prev_has_close and not curr_has_open:
                prev_years = {c.period.year for c in prev.columns if c.period.year}
                curr_years = {c.period.year for c in curr.columns if c.period.year}
                if prev_years and curr_years and prev_years != curr_years:
                    return False
                return True
        return False
    if len(prev.amount_columns) != len(curr.amount_columns) or not prev.amount_columns:
        return False

    if prev.region == "main":
        if prev.statement_type != curr.statement_type or prev.statement_type not in _MERGEABLE_MAIN_TYPES:
            return False
        if prev.scope != curr.scope:
            return False
        # Must be consecutive physical tables (allow small gap for blank spacer only).
        if curr.phys_table_nos[0] - prev.phys_table_nos[-1] > 1:
            return False
        # Compare scopes & periods if curr has explicit headers.
        curr_periods = [c.period.label for c in curr.amount_columns if c.period.label]
        prev_periods = [c.period.label for c in prev.amount_columns if c.period.label]
        if curr_periods and prev_periods and curr_periods != prev_periods:
            return False
        return True

    # Never merge two T2 rollforward tables representing different reporting years (e.g. 2025 vs 2024).
    if prev.archetype == TableArchetype.T2_ROLLFORWARD or curr.archetype == TableArchetype.T2_ROLLFORWARD:
        prev_yr_lbl = next((c.period.label for c in prev.columns if c.period.year), "")
        curr_yr_lbl = next((c.period.label for c in curr.columns if c.period.year), "")
        if prev_yr_lbl and curr_yr_lbl and prev_yr_lbl != curr_yr_lbl:
            return False
    # For note tables: only merge when explicitly a continuation table or same note_path with matching columns & no new subtitle.
    if prev.note_path != curr.note_path or not prev.note_path:
        return False
    if curr.phys_table_nos[0] - prev.phys_table_nos[-1] > 1:
        return False
    if curr.subtitle and curr.subtitle != prev.subtitle and not _CONT_HINT_RE.search(curr.subtitle):
        return False
    # Must match column semantics (e.g. same periods & measure roles, or curr has empty header).
    curr_has_headers = any(c.header_path for c in curr.amount_columns)
    if curr_has_headers:
        if _column_signature(prev) != _column_signature(curr):
            # Allow matching period+measure ignoring minor blank formatting differences.
            p_pm = [(c.period.label, c.measure_role, compact(c.leaf_header)) for c in prev.amount_columns]
            c_pm = [(c.period.label, c.measure_role, compact(c.leaf_header)) for c in curr.amount_columns]
            if p_pm != c_pm:
                return False
    else:
        if not _CONT_HINT_RE.search(curr.title) and not _CONT_HINT_RE.search(curr.subtitle):
            return False
    return True


def _merge_two(prev: LogicalTable, curr: LogicalTable) -> LogicalTable:
    # Align curr's amount columns positionally onto prev's column indices.
    prev_amts = prev.amount_columns
    curr_amts = curr.amount_columns
    col_map: dict[int, int] = {
        ca.col_idx: pa.col_idx for pa, ca in zip(prev_amts, curr_amts)
    }
    prev_notes = prev.note_ref_columns
    curr_notes = curr.note_ref_columns
    note_map: dict[int, int] = {}
    if prev_notes and curr_notes:
        for pn, cn in zip(prev_notes, curr_notes):
            note_map[cn.col_idx] = pn.col_idx

    next_row_idx = len(prev.rows)
    # Propagate block name if curr starts without a block header in a rollforward table.
    last_block = prev.rows[-1].block_name if prev.rows else ""
    for row in curr.rows:
        new_values = {col_map[k]: v for k, v in row.values.items() if k in col_map}
        new_raw = {col_map[k]: v for k, v in row.raw_cells.items() if k in col_map}
        new_styles = {col_map[k]: v for k, v in row.cell_styles.items() if k in col_map}
        new_note_by_col = {note_map.get(k, k): v for k, v in row.note_ref_by_col.items()}
        row.row_idx = next_row_idx
        row.values = new_values
        row.raw_cells = new_raw
        row.cell_styles = new_styles
        row.note_ref_by_col = new_note_by_col
        if not row.block_name and last_block and not row.is_section_header:
            row.block_name = last_block
        elif row.block_name:
            last_block = row.block_name
        prev.rows.append(row)
        next_row_idx += 1

    prev.phys_table_nos = prev.phys_table_nos + curr.phys_table_nos
    prev.archetype = _classify_archetype(prev.rows, prev.columns, prev.statement_type)
    prev.is_signed_expense_presentation = (
        prev.is_signed_expense_presentation
        or _detect_signed_expense(prev.rows, prev.statement_type)
    )
    return prev


def merge_main_tables(tables: list[LogicalTable]) -> list[LogicalTable]:
    merged: list[LogicalTable] = []
    for tbl in tables:
        if merged and _can_merge_pair(merged[-1], tbl):
            _merge_two(merged[-1], tbl)
        else:
            merged.append(tbl)
    return merged


def merge_note_tables(tables: list[LogicalTable]) -> list[LogicalTable]:
    merged: list[LogicalTable] = []
    for tbl in tables:
        if merged and _can_merge_pair(merged[-1], tbl):
            _merge_two(merged[-1], tbl)
        else:
            merged.append(tbl)
    return merged
