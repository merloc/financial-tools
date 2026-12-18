"""Build complete TableGrid objects from native DOCX table snapshots."""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from audit_core.contracts.document import (
    TableGrid,
    TableGridCell,
    TableGridColumn,
    TableGridRow,
)
from audit_core.extraction.amounts import detect_currency_unit, parse_amount
from audit_core.note_refs import parse_reference

from .docx_structure import compact_text, node_docx_meta, stable_id
from .grammar import load_grammar
from .headers import (
    YEAR_RE,
    classify_statement,
    column_header_group,
    infer_period_kind,
    is_attribution_only_header,
    normalize_text,
    period_from_header_text,
    reporting_year_from_header,
    scope_from_text,
)
from .table_context import (
    infer_docx_table_statement,
    register_table_node,
    resolve_docx_table_context,
)


_DASHES = {"-", "－", "–", "—", "―"}
_EMPTY_AMOUNTS = {"", "/", "不适用", "不適用"}
_PURE_AMOUNT = re.compile(
    r"^[（(]?\s*[-−]?[\d,，]+(?:\.\d+)?\s*[)）]?\s*%?$"
)
_YEAR_ONLY = re.compile(r"^(?:19|20)\d{2}$")
_NOTE_HEADER = re.compile(
    r"^(?:附注|附註|注|註)(?:[一二三四五六七八九十百\d]+)?$|"
    r"^notes?(?:\s*(?:no\.?|number))?(?:\s+(?:to|of)\b.*)?$",
    re.IGNORECASE,
)
_NOTE_VALUE = re.compile(
    r"^(?:附注|附註|注|註)?\s*\d{1,3}"
    r"(?:\s*/\s*(?:\d{1,3}|[（(][A-Za-z0-9]{1,4}[）)]))?"
    r"(?:\s*[（(][A-Za-z0-9]{1,4}[）)])?$",
    re.IGNORECASE,
)
_CONTINUATION = re.compile(
    r"(?:续|續|continued)\s*$", re.IGNORECASE
)


def _value(page: Any, name: str, default: Any = None) -> Any:
    if isinstance(page, dict):
        return page.get(name, default)
    return getattr(page, name, default)


def _parse_cell_amount(text: str) -> tuple[Decimal | None, str]:
    raw = compact_text(text)
    if raw in _EMPTY_AMOUNTS:
        return None, "missing"
    if raw in _DASHES:
        return None, "dash"
    if not raw or not _PURE_AMOUNT.fullmatch(raw):
        return None, "missing"
    stripped = raw.replace(",", "").replace("，", "").strip()
    if _YEAR_ONLY.fullmatch(stripped):
        return None, "missing"
    percentage = stripped.endswith("%")
    candidate = stripped[:-1] if percentage else stripped
    value, _kind = parse_amount(candidate)
    if value is None:
        return None, "invalid"
    return value, "amount"


def _is_financial_cell(text: str) -> bool:
    value, kind = _parse_cell_amount(text)
    return value is not None or kind in {"dash", "invalid"}


def _row_is_data(row: dict[str, Any]) -> bool:
    logical = [compact_text(value) for value in row.get("logical_cells") or []]
    numeric = sum(_is_financial_cell(value) for value in logical)
    labels = sum(
        bool(value) and not _PURE_AMOUNT.fullmatch(value.replace(" ", ""))
        for value in logical
    )
    return numeric >= 1 and (labels >= 1 or numeric >= 2)


def _header_cells_from_rows(rows: list[dict[str, Any]], grid_columns: int) -> list[list[str]]:
    result = []
    for row in rows:
        logical = [""] * grid_columns
        for cell in row.get("cells") or []:
            column = int(cell.get("column") or 0)
            span = max(1, int(cell.get("grid_span") or 1))
            text = compact_text(cell.get("text") or "")
            for offset in range(span):
                target = column + offset
                if target < grid_columns:
                    logical[target] = text
        result.append(logical)
    return result


def _column_headers(
    header_rows: list[dict[str, Any]],
    grid_columns: int,
) -> tuple[list[list[str]], list[list[str]]]:
    raw_rows = []
    values: list[list[str]] = [[] for _ in range(grid_columns)]
    for row in header_rows:
        logical = [""] * grid_columns
        for cell in row.get("cells") or []:
            column = int(cell.get("column") or 0)
            span = max(1, int(cell.get("grid_span") or 1))
            text = compact_text(cell.get("text") or "")
            for offset in range(span):
                target = column + offset
                if target >= grid_columns:
                    continue
                logical[target] = text
                if text and text not in values[target]:
                    values[target].append(text)
        raw_rows.append(logical)
    return values, raw_rows


def _logical_column_value(row: dict[str, Any], column: int) -> str:
    logical = row.get("logical_cells") or []
    if 0 <= column < len(logical):
        return compact_text(logical[column])
    return ""


def _note_reference_like(text: str) -> tuple[bool, bool]:
    """Return ``(is_note_like, is_explicitly_marked)``."""

    compact = compact_text(text)
    if compact and _NOTE_VALUE.fullmatch(compact):
        explicit = bool(
            re.search(r"附注|附註|注|註|Notes?", compact, re.IGNORECASE)
            or re.search(r"[（(][A-Za-z0-9]{1,4}[）)]", compact)
            or "/" in compact
        )
        return True, explicit
    chinese_reference = re.fullmatch(
        r"(?:附注|附註|注|註)\s*[一二三四五六七八九十百\d]{1,3}"
        r"(?:\s*[（(][A-Za-z0-9]{1,4}[）)])?",
        compact,
        re.IGNORECASE,
    )
    return bool(chinese_reference), bool(chinese_reference)


def _note_columns(
    header_rows: list[dict[str, Any]],
    data_rows: list[dict[str, Any]],
    grid_columns: int,
) -> set[int]:
    columns: set[int] = set()
    for row in header_rows:
        for cell in row.get("cells") or []:
            text = compact_text(cell.get("text") or "")
            if not _NOTE_HEADER.fullmatch(text):
                continue
            column = int(cell.get("column") or 0)
            span = max(1, int(cell.get("grid_span") or 1))
            columns.update(range(column, min(grid_columns, column + span)))
    if columns:
        return columns
    if not data_rows:
        return columns
    label_columns = {
        column for column in range(grid_columns)
        if (
            values := [
                value for row in data_rows
                if (value := _logical_column_value(row, column))
            ]
        )
        and sum(
            bool(value)
            and not _is_financial_cell(value)
            and not _note_reference_like(value)[0]
            for value in values
        ) >= max(1, int(len(values) * 0.5))
    }
    candidates: list[tuple[tuple[int, int, int], int]] = []
    for column in range(grid_columns):
        values = [
            value
            for row in data_rows
            if (value := _logical_column_value(row, column))
        ]
        if not values:
            continue
        note_hits = 0
        explicit_hits = 0
        formatted_amounts = 0
        for value in values:
            is_note, is_explicit = _note_reference_like(value)
            if is_note:
                note_hits += 1
                explicit_hits += int(is_explicit)
            cleaned = value.replace(" ", "")
            if (
                _PURE_AMOUNT.fullmatch(cleaned)
                and not _YEAR_ONLY.fullmatch(cleaned)
                and not re.fullmatch(r"\d{1,3}", cleaned)
            ):
                formatted_amounts += 1
        if formatted_amounts or not note_hits:
            continue
        header_values = [
            value for row in header_rows
            if (value := _logical_column_value(row, column))
        ]
        if any(
            not (
                re.search(r"(?:19|20)\d{2}", value)
                or re.search(
                    r"人民币|人民幣|港元|港币|港幣|美元|千元|百万元|百萬元|"
                    r"万元|萬元|单位|單位|RMB|CNY|USD|HKD|['’]?000|thousand|million",
                    value,
                    re.IGNORECASE,
                )
            )
            for value in header_values
        ):
            continue
        if note_hits < max(1, int(len(values) * 0.5)):
            continue
        if len(set(values)) == 1 and len(values) > 1:
            continue
        if not explicit_hits and not any(
            0 < column - label_column <= 2
            for label_column in label_columns
        ):
            continue
        other_financial = any(
            _column_support(data_rows, candidate) > 0
            for candidate in range(grid_columns)
            if candidate != column
        )
        if not other_financial:
            continue
        candidates.append((
            (explicit_hits, note_hits, len(set(values))),
            column,
        ))
    if not candidates:
        return columns
    candidates.sort(reverse=True)
    best_score, best_column = candidates[0]
    if len(candidates) > 1 and candidates[1][0] == best_score:
        return columns
    columns.add(best_column)
    return columns


def _column_support(
    data_rows: list[dict[str, Any]],
    column: int,
    note_columns: set[int] | frozenset[int] = frozenset(),
) -> int:
    count = 0
    for row in data_rows:
        for cell in row.get("cells") or []:
            start = int(cell.get("column") or 0)
            span = max(1, int(cell.get("grid_span") or 1))
            if start <= column < start + span:
                text = compact_text(cell.get("text") or "")
                overlaps_note = any(
                    candidate in note_columns
                    for candidate in range(start, start + span)
                )
                if overlaps_note and _note_reference_like(text)[0]:
                    break
                if _is_financial_cell(text):
                    count += 1
                break
    return count


def _physical_cell_assignments(
    snapshot: dict[str, Any],
    *,
    grid_columns: int,
    note_columns: set[int],
    amount_columns: list[int],
    column_headers: list[list[str]],
) -> list[tuple[dict[str, Any], int, str]]:
    """Map each physical data cell to one semantic source column.

    Word rows may merge cells differently from the header row.  The grid is
    therefore an interval structure, not a matrix of independent logical
    columns.  Each physical cell contributes exactly one semantic item.
    """

    amount_set = set(amount_columns)
    assignments: list[tuple[dict[str, Any], int, str]] = []
    for cell in snapshot.get("cells") or []:
        text = compact_text(cell.get("text") or "")
        if not text:
            continue
        start = max(0, int(cell.get("column") or 0))
        span = max(1, int(cell.get("grid_span") or 1))
        covered = [
            column for column in range(start, start + span)
            if column < grid_columns
        ]
        if not covered:
            continue
        note_overlap = [column for column in covered if column in note_columns]
        if note_overlap and _note_reference_like(text)[0]:
            assignments.append((cell, note_overlap[0], "note"))
            continue
        amount_overlap = [column for column in covered if column in amount_set]
        if amount_overlap and _is_financial_cell(text):
            target = min(
                amount_overlap,
                key=lambda column: (
                    0 if column_headers[column] else 1,
                    abs(column - start),
                    column,
                ),
            )
            assignments.append((cell, target, "amount"))
    return assignments


def _scope_for_column(
    header_text: str,
    title: str,
    table_scope: str,
) -> str:
    explicit = scope_from_text(header_text)
    if len(set(explicit)) == 1:
        return explicit[0]
    if explicit:
        return "unknown"
    # Only fall back to the table title when the column header itself carries
    # no scope.  Joining an ambiguous title such as "合并及公司资产负债表"
    # into an explicit "合并" header would otherwise erase the column scope.
    title_scope = scope_from_text(title)
    if len(title_scope) == 1:
        return title_scope[0]
    return table_scope or "unknown"


def _year_from_header(text: str) -> str:
    match = re.search(r"(?<!\d)(20\d{2})(?!\d)", text or "")
    return match.group(1) if match else ""


def _source_row_cell(row: dict[str, Any], source_column: int) -> dict[str, Any] | None:
    for cell in row.get("cells") or []:
        start = int(cell.get("column") or 0)
        span = max(1, int(cell.get("grid_span") or 1))
        if start <= source_column < start + span:
            return cell
    return None


def _row_texts(row: dict[str, Any], grid_columns: int) -> list[str]:
    values = [""] * grid_columns
    for cell in row.get("cells") or []:
        start = int(cell.get("column") or 0)
        span = max(1, int(cell.get("grid_span") or 1))
        text = compact_text(cell.get("text") or "")
        for offset in range(span):
            if start + offset < grid_columns:
                values[start + offset] = text
    return values


def _row_role(label: str, grammar: dict[str, Any]) -> str:
    compact = normalize_text(label).casefold()
    compact = re.sub(
        r"^(?:[一二三四五六七八九十百]+|\d{1,3})[、.．](?=\D)",
        "",
        compact,
    )
    markers = grammar.get("row_markers") or {}
    blocked_total = any(
        token in compact
        for token in ("归属于", "少数股东", "其中", "attributable", "non-controlling")
    )
    if any(
        normalize_text(marker).casefold() in compact
        for marker in markers.get("subtotal", [])
    ):
        return "subtotal"
    if (
        compact.endswith(("净额", "淨額"))
        and "其他综合收益" in compact
    ):
        return "subtotal"
    structural_markers = {"合计", "合計", "总计", "總計", "总额", "總額", "total"}
    semantic_markers = {
        "净利润", "淨利潤", "利润总额", "利潤總額", "营业利润", "營業利潤",
        "综合收益总额", "綜合收益總額", "净增加额", "淨增加額",
        "现金流量净额", "現金流量淨額",
        "期末现金及现金等价物余额", "年末现金及现金等价物余额",
        "期末余额", "年末余额", "netprofit", "profitbeforetax",
        "netcashflows", "netincrease",
    }
    for marker in markers.get("total", []):
        normalized = normalize_text(marker).casefold()
        if blocked_total:
            break
        if normalized in structural_markers:
            if normalized in compact:
                return "total"
            continue
        if normalized in semantic_markers:
            if (
                (compact == normalized or compact.endswith(normalized))
                and not any(
                    token in compact
                    for token in ("归属于", "少数股东", "其中", "attributable", "non-controlling")
                )
            ):
                return "total"
    for role in ("note", "negative", "continuation"):
        if any(
            normalize_text(marker).casefold() in compact
            for marker in markers.get(role, [])
        ):
            return role
    return "item"


def _column_total_role(column: Any) -> str:
    headers = [
        normalize_text(value)
        for value in getattr(column, "header_texts", []) or []
        if normalize_text(value)
    ]
    if not headers:
        return ""
    leaf = headers[-1].casefold()
    if (
        leaf in {"合计", "合計", "总计", "總計", "总额", "總額", "total"}
        or leaf.endswith(("合计", "合計", "总计", "總計"))
    ):
        return "note_total"
    if leaf in {"小计", "小計", "subtotal", "sub-total"} or leaf.endswith(
        ("小计", "小計")
    ):
        return "note_subtotal"
    return ""


def _row_hierarchy(rows: list[TableGridRow]) -> None:
    section_parent: int | None = None
    for row in rows:
        compact = normalize_text(row.label).casefold()
        if row.role in {"total", "subtotal"}:
            row.level = 0
            section_parent = None
        elif re.match(
            r"^(?:[一二三四五六七八九十百]+[、.．]|[（(][一二三四五六七八九十\d]+[）)])",
            row.label,
        ):
            row.level = 0
            section_parent = row.index if row.cells else None
        elif section_parent is not None and row.cells:
            row.level = 1
            row.parent_row = section_parent
        elif compact.startswith(("其中", "减:", "减：", "加:", "加：", "- ", "– ")):
            row.level = 1
            row.parent_row = None
        else:
            row.level = 0
    group_parent: int | None = None
    for row in rows:
        compact = compact_text(row.label)
        if row.role in {"total", "subtotal"}:
            group_parent = None
            continue
        if not row.cells and compact:
            if (
                not re.fullmatch(r"(?:19|20)\d{2}(?:年|年度)?", compact)
                and not compact.endswith(("。", "；", ";"))
            ):
                group_parent = row.index
            continue
        if row.cells and group_parent is not None and row.parent_row is None:
            row.parent_row = group_parent
            row.level = max(row.level, 1)


def _inherit_continued_row_labels(
    rows: list[TableGridRow],
    grammar: dict[str, Any],
) -> None:
    """Join vertically split labels such as ``其中：对联营企业`` + ``的投资收益``."""

    continuation_prefixes = ("的", "及", "和", "与", "或", "、", "（续）", "(续)", "continued")
    for previous, current in zip(rows, rows[1:]):
        if not previous.label or previous.cells or not current.cells:
            continue
        if current.label.startswith(continuation_prefixes):
            current.label = compact_text(previous.label + current.label)
        elif not current.label:
            current.label = previous.label
        else:
            continue
        current.role = _row_role(current.label, grammar)


def _base_statement_title(value: str) -> str:
    text = compact_text(value)
    text = re.sub(
        r"(?:\s*[-－—–]\s*(?:续|續)|\s*[（(]\s*(?:续|續|continued)\s*[）)]|"
        r"\s*[-－—–]\s*continued)\s*$",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return normalize_text(text).casefold()


def _is_continuation_title(value: str) -> bool:
    return bool(_CONTINUATION.search(compact_text(value)))


def _inherit_docx_continuation(
    table: TableGrid,
    previous_tables: list[TableGrid],
) -> None:
    if not previous_tables:
        return
    current_base = _base_statement_title(table.title)
    explicit_continuation = _is_continuation_title(table.title)
    missing_header = not table.header_rows or not any(
        str(header or "").strip()
        for column in table.columns
        if column.role != "note_reference"
        for header in column.header_texts
    )
    parent = None
    for candidate in reversed(previous_tables):
        if candidate.context_kind != table.context_kind:
            continue
        if candidate.statement_type != table.statement_type:
            continue
        if candidate.table_index is None or table.table_index is None:
            continue
        if table.table_index - candidate.table_index > 8:
            continue
        if _base_statement_title(candidate.title) != current_base:
            continue
        if (
            table.section_index is not None
            and candidate.section_index is not None
            and table.section_index not in {
                candidate.section_index,
                candidate.section_index + 1,
            }
        ):
            continue
        parent = candidate
        break
    if parent is None:
        return
    if not (
        explicit_continuation
        or missing_header
        or table.context_kind == "note_continuation"
        or (
            table.context_kind == "main_statement"
            and table.table_index == (parent.table_index or -1) + 1
            and table.section_index == parent.section_index
        )
    ):
        return
    table.continuation_of = parent.id
    table.evidence[0]["continuation_link"] = {
        "parent_table_id": parent.id,
        "parent_table_index": parent.table_index,
        "title_signature": normalize_text(table.title),
        "basis": (
            "explicit_continuation"
            if explicit_continuation
            else "missing_header_inheritance"
        ),
    }
    if not table.note_reference and parent.note_reference:
        table.note_reference = parent.note_reference
        table.evidence[0]["note_reference"] = parent.note_reference
    parent_sources = {
        int(item.get("source_index")): item
        for item in parent.source_columns
        if item.get("source_index") is not None
    }
    parent_columns = {column.index: column for column in parent.columns}
    for source_entry in table.source_columns:
        parent_entry = parent_sources.get(int(source_entry.get("source_index")))
        if parent_entry is None:
            continue
        if not source_entry.get("header_texts") and parent_entry.get("header_texts"):
            source_entry["header_texts"] = list(parent_entry["header_texts"])
        current_index = source_entry.get("semantic_index")
        parent_index = parent_entry.get("semantic_index")
        if current_index is None or parent_index is None:
            continue
        current = table.columns[int(current_index)]
        inherited = parent_columns.get(int(parent_index))
        if inherited is None:
            continue
        if not current.header_texts:
            current.header_texts = list(inherited.header_texts)
        if not current.period.get("year") and inherited.period.get("year"):
            current.period = dict(inherited.period)
        if current.scope in {"", "unknown"} and inherited.scope not in {"", "unknown", "reference"}:
            current.scope = inherited.scope
        if not current.currency:
            current.currency = inherited.currency
        if not current.unit:
            current.unit = inherited.unit
        if current.role == "unknown" and inherited.role != "unknown":
            current.role = inherited.role
        current.reasons = [
            reason for reason in current.reasons
            if not (
                (reason == "period_unbound" and current.period.get("year"))
                or (reason == "scope_unbound" and current.scope != "unknown")
                or (reason == "currency_unbound" and current.currency)
                or (reason == "unit_unbound" and current.unit)
            )
        ]
        current.status = "header_bound" if not current.reasons else "header_pending"
        current.confidence = max(current.confidence, inherited.confidence * 0.95)
    table.scope = table.scope if table.scope != "unknown" else parent.scope
    table.currency = table.currency or parent.currency
    table.unit = table.unit or parent.unit


def _caption_for_table(
    pages: list[Any],
    *,
    section_index: int | None,
    block_index: int | None,
) -> str:
    if block_index is None:
        return ""
    candidates = []
    for page in pages:
        if str(_value(page, "node_type", "")) != "paragraph":
            continue
        meta = node_docx_meta(page)
        if section_index is not None and int(meta.get("section_index") or 0) != section_index:
            continue
        node_block = meta.get("block_index")
        if node_block is None or int(node_block) >= block_index:
            continue
        candidates.append((int(node_block), compact_text(_value(page, "text", "") or _value(page, "raw", ""))))
    if not candidates:
        return ""
    return max(candidates, key=lambda item: item[0])[1]


def _fallback_rows(
    rows: list[tuple[int, Any]],
) -> tuple[int, list[dict[str, Any]], dict[str, Any]]:
    snapshots = []
    row_meta: dict[str, Any] = {}
    grid_columns = 0
    for row_index, page in rows:
        cells = [compact_text(value) for value in _value(page, "cells", []) or []]
        grid_columns = max(grid_columns, len(cells))
        snapshots.append({
            "row_index": row_index,
            "logical_cells": cells,
            "cells": [
                {
                    "physical_index": index,
                    "column": index,
                    "grid_span": 1,
                    "v_merge": "",
                    "text": text,
                }
                for index, text in enumerate(cells)
            ],
        })
        if not row_meta:
            row_meta = node_docx_meta(page)
    return grid_columns, snapshots, row_meta


def build_docx_table_grids(
    pages: Iterable[Any],
    grammar: dict[str, Any] | None = None,
    structure: Any | None = None,
) -> tuple[list[TableGrid], dict[str, Any]]:
    grammar = grammar or load_grammar()[0]
    materialized = list(pages)
    grouped: dict[int, list[tuple[int, Any, int]]] = defaultdict(list)
    for index, page in enumerate(materialized):
        if str(_value(page, "node_type", "")) != "table_row":
            continue
        table_index = _value(page, "table_index")
        if table_index is None:
            continue
        row_index = _value(page, "row_index")
        grouped[int(table_index)].append((
            int(row_index if row_index is not None else index),
            page,
            index,
        ))

    tables: list[TableGrid] = []
    source_row_total = 0
    source_cell_total = 0
    context_counts: Counter[str] = Counter()
    table_reasons: Counter[str] = Counter()

    for table_index in sorted(grouped):
        items = sorted(grouped[table_index], key=lambda item: item[0])
        first_page = items[0][1]
        first_meta = node_docx_meta(first_page)
        block_index = first_meta.get("block_index")
        section_index = first_meta.get("section_index")
        if block_index is None:
            block_index = items[0][2]
        if section_index is None:
            section_index = 0
        grid_columns = int(
            first_meta.get("grid_columns")
            or max(
                (len(_value(page, "cells", []) or []) for _, page, _pos in items),
                default=0,
            )
        )
        snapshots = []
        for row_index, page, _position in items:
            meta = node_docx_meta(page)
            raw_cells = list(meta.get("row_cells") or [])
            logical = list(
                meta.get("row_logical_cells")
                or _value(page, "cells", [])
                or []
            )
            if not raw_cells:
                raw_cells = [
                    {
                        "physical_index": index,
                        "column": index,
                        "grid_span": 1,
                        "v_merge": "",
                        "text": compact_text(value),
                    }
                    for index, value in enumerate(logical)
                ]
            for cell in raw_cells:
                start = int(cell.get("column") or 0)
                span = max(1, int(cell.get("grid_span") or 1))
                if len(logical) < start + span:
                    logical.extend([""] * (start + span - len(logical)))
                for offset in range(span):
                    if not logical[start + offset]:
                        logical[start + offset] = compact_text(cell.get("text") or "")
            grid_columns = max(grid_columns, len(logical))
            snapshots.append({
                "row_index": row_index,
                "cells": raw_cells,
                "logical_cells": logical,
            })
        source_row_total += len(snapshots)
        source_cell_total += sum(len(row["cells"]) for row in snapshots)
        if not snapshots:
            snapshots = [{
                "row_index": 0,
                "cells": [],
                "logical_cells": [],
            }]

        caption = _caption_for_table(
            materialized,
            section_index=int(section_index) if section_index is not None else None,
            block_index=int(block_index) if block_index is not None else None,
        )
        table_id = stable_id(
            "GT-DOCX",
            table_index,
            section_index,
            block_index,
            caption,
        )
        table = TableGrid(
            id=table_id,
            page=None,
            title="",
            statement_type="未知表格",
            columns=[],
            rows=[],
            header_rows=[],
            scope="unknown",
            currency="",
            unit="",
            source_method="python-docx",
            confidence=0.95,
            status="candidate_found",
            source_format="docx",
            table_index=table_index,
            section_index=int(section_index) if section_index is not None else None,
            block_index=int(block_index) if block_index is not None else None,
            caption=caption,
            section_header_texts=[
                str(value)
                for value in first_meta.get("section_header_texts") or []
            ],
            source_grid=snapshots,
            evidence=[{
                "source": "docx_table_snapshot",
                "table_index": table_index,
                "section_index": section_index,
                "block_index": block_index,
                "source_rows": len(snapshots),
                "grid_columns": grid_columns,
                "caption": caption,
                "section_header_texts": list(first_meta.get("section_header_texts") or []),
            }],
        )
        if structure is not None:
            resolve_docx_table_context(table, structure, grammar)

        first_data = next(
            (index for index, row in enumerate(snapshots) if _row_is_data(row)),
            len(snapshots),
        )
        header_snapshots = snapshots[:first_data]
        data_snapshots = snapshots[first_data:]
        column_headers, raw_header_rows = _column_headers(
            header_snapshots, grid_columns,
        )
        table.header_rows = raw_header_rows
        note_columns = _note_columns(
            header_snapshots, data_snapshots, grid_columns,
        )
        amount_columns = [
            column for column in range(grid_columns)
            if column not in note_columns
            and _column_support(
                data_snapshots, column, note_columns=note_columns,
            ) > 0
        ]
        assignments_by_row: dict[int, list[tuple[dict[str, Any], int, str]]] = {}
        used_amount_columns: set[int] = set()
        for snapshot in data_snapshots:
            assignments = _physical_cell_assignments(
                snapshot,
                grid_columns=grid_columns,
                note_columns=note_columns,
                amount_columns=amount_columns,
                column_headers=column_headers,
            )
            assignments_by_row[int(snapshot.get("row_index") or 0)] = assignments
            used_amount_columns.update(
                target
                for _cell, target, kind in assignments
                if kind == "amount"
            )
        semantic_source_columns = sorted([
            *note_columns,
            *used_amount_columns,
        ])
        source_to_semantic = {
            source: index for index, source in enumerate(semantic_source_columns)
        }
        used_source_columns = set(note_columns) | used_amount_columns
        label_columns = sorted(
            set(range(grid_columns)) - used_source_columns
        )

        all_header_text = "\n".join(
            " ".join(column_headers[column])
            for column in range(grid_columns)
            if column_headers[column]
        )
        context_text = "\n".join([
            table.title,
            table.caption,
            *table.section_header_texts,
            all_header_text,
        ])
        currency, unit = detect_currency_unit(context_text)
        if not table.currency:
            table.currency = currency
        if not table.unit:
            table.unit = unit
        period_kind = infer_period_kind(table.statement_type, all_header_text)
        title_scopes = scope_from_text(table.title)
        if table.scope == "unknown" and len(title_scopes) == 1:
            table.scope = title_scopes[0]

        columns: list[TableGridColumn] = []
        source_columns: list[dict[str, Any]] = []
        unique_header_years = list(dict.fromkeys(
            reporting_year_from_header(" ".join(column_headers[column]))
            for column in sorted(used_amount_columns)
            if reporting_year_from_header(" ".join(column_headers[column]))
        ))
        for source_column in range(grid_columns):
            if source_column in note_columns:
                role = "note_reference"
            elif source_column in used_amount_columns:
                role = "amount"
            elif any(compact_text(value) for value in (
                _row_texts(snapshot, grid_columns)[source_column]
                for snapshot in data_snapshots
            )):
                role = "label"
            else:
                role = "other"
            source_columns.append({
                "source_index": source_column,
                "header_texts": list(column_headers[source_column]),
                "role": role,
                "semantic_index": source_to_semantic.get(source_column),
            })

        for source_column in semantic_source_columns:
            semantic_index = source_to_semantic[source_column]
            header_texts = list(column_headers[source_column])
            header_path = list(header_texts)
            column = TableGridColumn(
                index=semantic_index,
                header_texts=header_texts,
                header_path=header_path,
                column_group=column_header_group(" ".join(header_path)),
                x_center=source_column * 180.0 + 85.0,
                support=_column_support(
                    data_snapshots, source_column, note_columns=note_columns,
                ),
                confidence=0.95,
            )
            if source_column in note_columns:
                column.role = "note_reference"
                column.scope = "reference"
                column.status = "header_bound"
                column.confidence = 0.98
                columns.append(column)
                source_columns[source_column]["semantic_index"] = semantic_index
                continue
            header_join = " ".join(header_texts)
            header_period = period_from_header_text(header_join, period_kind)
            if header_period:
                column.period = header_period
            elif is_attribution_only_header(header_join):
                column.period = {
                    "kind": "attribution",
                    "restatement": "unknown",
                }
            elif len(unique_header_years) == 1:
                column.period = {
                    "year": unique_header_years[0],
                    "kind": period_kind,
                    "restatement": "unknown",
                }
            elif len(unique_header_years) == len(used_amount_columns):
                offset = sorted(used_amount_columns).index(source_column)
                if offset < len(unique_header_years):
                    column.period = {
                        "year": unique_header_years[offset],
                        "kind": period_kind,
                        "restatement": "unknown",
                    }
            if column.period.get("year") and re.search(
                r"重述|重列|restated", " ".join([header_join, table.title]), re.I,
            ):
                column.period["restatement"] = "restated"
            column.scope = _scope_for_column(
                header_join,
                table.title,
                table.scope,
            )
            if table.statement_type == "股东权益变动表" and header_texts:
                column.role = "equity_component:" + normalize_text(header_texts[-1])
            elif is_attribution_only_header(header_join):
                column.role = "attribution"
            elif column.period.get("year"):
                column.role = period_kind
            else:
                column.role = "unknown"
            column.currency = table.currency
            column.unit = table.unit
            reasons = []
            if not column.period.get("year"):
                reasons.append("period_unbound")
            if column.scope in {"", "unknown"}:
                reasons.append("scope_unbound")
            if not column.currency:
                reasons.append("currency_unbound")
            if not column.unit:
                reasons.append("unit_unbound")
            column.reasons = reasons
            column.status = "header_bound" if not reasons else "header_pending"
            column.confidence = round(0.95 * (1.0 - 0.12 * len(reasons)), 3)
            columns.append(column)
            source_columns[source_column]["semantic_index"] = semantic_index

        table.columns = columns
        table.source_columns = source_columns
        for snapshot in header_snapshots:
            for cell in snapshot.get("cells") or []:
                start = int(cell.get("column") or 0)
                span = max(1, int(cell.get("grid_span") or 1))
                if span < 2:
                    continue
                covered = [
                    source_to_semantic[column]
                    for column in range(start, start + span)
                    if column in source_to_semantic
                ]
                covered = [
                    index for index in covered
                    if table.columns[index].role != "note_reference"
                ]
                if len(covered) < 2:
                    continue
                for index in covered[1:]:
                    if table.columns[index].parent_column is None:
                        table.columns[index].parent_column = covered[0]
        if table.context_kind == "main_statement":
            note_prefixes = {
                parse_reference(text)[0]
                for source_column in note_columns
                for text in column_headers[source_column]
                if parse_reference(text)[0] and not parse_reference(text)[1]
            }
            if len(note_prefixes) == 1:
                table.note_reference = next(iter(note_prefixes))
                table.evidence[0]["note_reference"] = table.note_reference
        table.currency = table.currency or currency
        table.unit = table.unit or unit
        _inherit_docx_continuation(table, tables)
        table.scope = table.scope if table.scope != "unknown" else (
            Counter(
                column.scope for column in columns
                if column.scope not in {"", "unknown", "reference"}
            ).most_common(1)[0][0]
            if any(column.scope not in {"", "unknown", "reference"} for column in columns)
            else "unknown"
        )

        rows: list[TableGridRow] = []
        value_rows = []
        for snapshot in snapshots:
            row_values = _row_texts(snapshot, grid_columns)
            if any(
                _is_financial_cell(row_values[column])
                for column in used_amount_columns
                if column < len(row_values)
            ):
                value_rows.append(int(snapshot.get("row_index") or 0))
        last_value_row = max(value_rows) if value_rows else None
        clean_table_title = re.sub(
            r"^\s*(?:\d{1,3}|[一二三四五六七八九十百]+)[、.．]\s*",
            "",
            table.note_title or table.title or "",
        ).strip()
        for snapshot in snapshots:
            source_row = int(snapshot.get("row_index") or 0)
            assignments = assignments_by_row.get(source_row)
            if assignments is None:
                assignments = _physical_cell_assignments(
                    snapshot,
                    grid_columns=grid_columns,
                    note_columns=note_columns,
                    amount_columns=amount_columns,
                    column_headers=column_headers,
                )
            label_parts = []
            for physical in snapshot.get("cells") or []:
                text = compact_text(physical.get("text") or "")
                if not text:
                    continue
                start = max(0, int(physical.get("column") or 0))
                span = max(1, int(physical.get("grid_span") or 1))
                covered = range(start, start + span)
                if start in used_source_columns:
                    continue
                if (
                    any(column in note_columns for column in covered)
                    and _note_reference_like(text)[0]
                ):
                    continue
                if (
                    any(column in used_amount_columns for column in covered)
                    and _is_financial_cell(text)
                ):
                    continue
                if not _is_financial_cell(text):
                    label_parts.append(text)
            label = compact_text(" ".join(dict.fromkeys(
                part for part in label_parts if part
            )))
            has_data_value = source_row >= (
                int(snapshots[first_data].get("row_index") or 0)
                if first_data < len(snapshots) else 10**9
            ) and any(kind == "amount" for _cell, _column, kind in assignments)
            if not label and has_data_value:
                if source_row == last_value_row and clean_table_title:
                    label = f"{clean_table_title}合计"
                else:
                    label = "合计"
            role = _row_role(label, grammar) if label else "item"
            if (
                table.statement_type == "股东权益变动表"
                and role == "total"
                and not label.endswith(("合计", "合計", "总计", "總計", "总额", "總額", "余额", "餘額"))
            ):
                role = "item"
            cells: list[TableGridCell] = []
            for physical, source_column, cell_kind in sorted(
                assignments,
                key=lambda item: (
                    int(item[0].get("column") or 0),
                    int(item[0].get("physical_index") or 0),
                ),
            ):
                text = compact_text(physical.get("text") or "")
                semantic_index = source_to_semantic[source_column]
                if cell_kind == "note":
                    cells.append(TableGridCell(
                        row=source_row,
                        column=semantic_index,
                        raw_text=text,
                        bbox=[
                            float(source_column * 180),
                            float(source_row * 24),
                            float((source_column + max(1, int((physical or {}).get("grid_span") or 1))) * 180),
                            float(source_row * 24 + 20),
                        ],
                        page=None,
                        method="python-docx",
                        confidence=0.98,
                        normalized_value=None,
                        amount_kind="note_reference",
                        status="structure_recovered",
                        reasons=[],
                        label_source="docx_table_cell",
                        amount_source="docx_table_cell",
                        region_id=f"DOCX-T{table_index}",
                        source_row=source_row,
                        source_column=int(physical.get("column") or 0),
                        source_span=max(1, int((physical or {}).get("grid_span") or 1)),
                        source_v_merge=str((physical or {}).get("v_merge") or ""),
                    ))
                    continue
                value, amount_kind = _parse_cell_amount(text)
                if amount_kind == "missing" and value is None:
                    continue
                column = columns[semantic_index]
                reasons = list(column.reasons)
                if amount_kind in {"invalid", "dash"}:
                    reasons.append("invalid_amount")
                cells.append(TableGridCell(
                    row=source_row,
                    column=semantic_index,
                    raw_text=text,
                    bbox=[
                        float(source_column * 180),
                        float(source_row * 24),
                        float((source_column + max(1, int((physical or {}).get("grid_span") or 1))) * 180),
                        float(source_row * 24 + 20),
                    ],
                    page=None,
                    method="python-docx",
                    confidence=0.95,
                    normalized_value=value,
                    amount_kind=amount_kind,
                    status="structure_recovered" if not column.reasons else "field_pending",
                    reasons=list(dict.fromkeys(reasons)),
                    label_source="docx_table_cell",
                    amount_source="docx_table_cell",
                    region_id=f"DOCX-T{table_index}",
                    source_row=source_row,
                    source_column=int(physical.get("column") or 0),
                    source_span=max(1, int((physical or {}).get("grid_span") or 1)),
                    source_v_merge=str((physical or {}).get("v_merge") or ""),
                ))
            rows.append(TableGridRow(
                index=source_row,
                source_row=source_row,
                label=label,
                cells=cells,
                bbox=[
                    0.0,
                    float(source_row * 24),
                    float(grid_columns * 180),
                    float(source_row * 24 + 20),
                ],
                page=None,
                role=role,
                level=0,
                parent_row=None,
                label_x=0.0 if label else None,
                status="structure_recovered" if cells or not label else "candidate_found",
                raw_cells=list(snapshot.get("cells") or []),
            ))
        _inherit_continued_row_labels(rows, grammar)
        _row_hierarchy(rows)
        table.rows = rows
        table.header_rows = raw_header_rows

        data_amount_cells = sum(
            cell.amount_kind not in {"note_reference"}
            for row in rows
            for cell in row.cells
        )
        if not data_amount_cells and not used_amount_columns:
            table.reasons.append("no_numeric_rows")
            table_reasons["no_numeric_rows"] += 1
            table.status = "candidate_found"
        elif not columns:
            table.reasons.append("no_semantic_columns")
            table_reasons["no_semantic_columns"] += 1
            table.status = "candidate_found"
        else:
            table.status = "structure_recovered" if any(
                column.status == "header_bound" and column.role != "note_reference"
                for column in columns
            ) else "field_pending"
        semantic_columns = [
            column for column in columns if column.role != "note_reference"
        ]
        table.confidence = round(
            sum(column.confidence for column in semantic_columns)
            / max(1, len(semantic_columns)),
            3,
        ) if semantic_columns else 0.55
        table.evidence[0].update({
            "grid_columns": grid_columns,
            "source_rows": len(snapshots),
            "data_start_row": snapshots[first_data].get("row_index") if first_data < len(snapshots) else None,
            "note_columns": sorted(note_columns),
            "amount_columns": sorted(amount_columns),
            "label_columns": sorted(label_columns),
            "column_x_tolerance": 180.0,
            "numeric_rows": sum(bool(row.cells) for row in rows),
            "text_geometry_estimated": False,
            "header_signature": normalize_text(all_header_text),
            "currency": table.currency,
            "unit": table.unit,
        })
        if structure is not None:
            register_table_node(table, structure)
        context_counts[table.context_kind] += 1
        tables.append(table)

    diagnostics = {
        "pages_seen": len(materialized),
        "source_table_count": len(grouped),
        "tables_recovered": len(tables),
        "table_candidates": len(grouped),
        "rejected_tables": [],
        "rejection_reasons": dict(table_reasons),
        "table_context_counts": dict(context_counts),
        "source_row_count": source_row_total,
        "source_cell_count": source_cell_total,
        "source_format": "docx",
    }
    return tables, diagnostics


__all__ = ["build_docx_table_grids"]
