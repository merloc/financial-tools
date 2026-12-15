"""Resolve recovered tables into the document structure tree."""
from __future__ import annotations

import hashlib
import re
from typing import Any

from audit_core.contracts.document import TableGrid
from audit_core.contracts.structure import DocumentStructure, StructureNode

NOTE_CONTEXT_KINDS = {"note", "note_continuation"}


def _page_ranges(structure: DocumentStructure) -> list[tuple[int, int]]:
    ranges = []
    for section in structure.of_kind("note_section"):
        for item in section.context.get("page_ranges") or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                ranges.append((int(item[0]), int(item[1])))
    return ranges


def _page_in_note_section(structure: DocumentStructure, page: int | None) -> bool:
    if page is None:
        return False
    return any(start <= page <= end for start, end in _page_ranges(structure))


def _start_y(node: StructureNode) -> float:
    for evidence in node.evidence:
        if evidence.get("start_y") is not None:
            return float(evidence["start_y"])
    return 0.0


def _note_context_node(
    table: TableGrid,
    structure: DocumentStructure,
) -> tuple[StructureNode | None, str, list[dict[str, Any]]]:
    note_nodes = structure.of_kind("note_heading", "note_continuation")
    if not note_nodes:
        return None, "", []
    row_tops = [
        float(row.bbox[1]) for row in table.rows
        if row.bbox and len(row.bbox) >= 4
    ]
    table_top = min(row_tops) if row_tops else (
        float(table.bbox[1]) if table.bbox else None
    )
    same_page = [
        node for node in note_nodes
        if node.page == table.page
        and (table_top is None or _start_y(node) <= table_top + 1.0)
    ]
    same_page.sort(key=lambda node: (_start_y(node), node.node_id))
    prior = [
        node for node in note_nodes
        if node.page is not None
        and table.page is not None
        and node.page < table.page
    ]
    prior.sort(key=lambda node: (node.page or -1, _start_y(node), node.node_id))
    candidates = []
    if same_page:
        selected = same_page[-1]
        basis = "same_page_parent_heading"
    elif prior and _page_in_note_section(structure, table.page):
        selected = prior[-1]
        basis = "previous_note_heading_continuation"
    else:
        return None, "", [
            {
                "node_id": node.node_id,
                "kind": node.kind,
                "page": node.page,
                "basis": "note_table_without_unique_heading",
            }
            for node in prior[-3:]
        ]
    if selected.kind == "note_continuation":
        context_kind = "note_continuation"
    else:
        context_kind = "note"
    return selected, basis, candidates


def _main_context_node(
    table: TableGrid,
    structure: DocumentStructure,
) -> StructureNode | None:
    candidates = [
        node for node in structure.of_kind("main_statement")
        if node.page == table.page
        and (
            table.statement_type in {"", "未知表格"}
            or node.context.get("statement_type") == table.statement_type
            or node.title == table.title
        )
    ]
    return candidates[0] if len(candidates) == 1 else None


def _is_descendant(
    structure: DocumentStructure,
    node: StructureNode,
    ancestor_id: str,
) -> bool:
    current: StructureNode | None = node
    seen: set[str] = set()
    while current is not None and current.node_id not in seen:
        if current.node_id == ancestor_id:
            return True
        seen.add(current.node_id)
        current = structure.get(current.parent_id)
    return False


def _docx_note_section(
    table: TableGrid,
    structure: DocumentStructure,
) -> StructureNode | None:
    for node in structure.of_kind("note_section"):
        sections = {
            int(value)
            for value in node.context.get("section_indexes") or []
            if value is not None
        }
        block_start = node.context.get("block_start")
        block_end = node.context.get("block_end")
        if table.section_index is not None and table.section_index in sections:
            return node
        if (
            table.block_index is not None
            and block_start is not None
            and block_end is not None
            and int(block_start) <= table.block_index <= int(block_end)
        ):
            return node
    return None


def _source_grid_text(table: TableGrid) -> str:
    lines = []
    for row in table.source_grid or []:
        texts = [
            str(cell.get("text") or "")
            for cell in row.get("cells") or []
            if str(cell.get("text") or "").strip()
        ]
        if not texts:
            texts = [str(value) for value in row.get("logical_cells") or [] if str(value).strip()]
        if texts:
            lines.append(" | ".join(texts))
    return "\n".join(lines)


def _primary_note_node(
    structure: DocumentStructure,
    node: StructureNode,
) -> StructureNode:
    """Return the numbered note heading above a nested subheading."""

    current: StructureNode | None = node
    fallback = node
    seen: set[str] = set()
    while current is not None and current.node_id not in seen:
        seen.add(current.node_id)
        context = dict(current.context or {})
        source_kind = str(context.get("source_kind") or "")
        if source_kind == "note" and (
            context.get("note_child_reference")
            or context.get("note_reference")
            or context.get("normalized_reference")
        ):
            return current
        fallback = current
        current = structure.get(current.parent_id) if current.parent_id else None
    return fallback


_STATEMENT_HINTS = {
    "资产负债表": (
        "资产总计", "负债合计", "负债和股东权益总计", "负债及股东权益总计",
        "totalassets", "totalliabilities", "totalassetsandliabilities",
        "totalandequity", "totalassetsandequity", "totalandliabilities",
        "总资产", "总负债", "资产/负债", "权益andliabilities",
    ),
    "利润表": (
        "营业总收入", "营业收入", "营业利润", "利润总额", "净利润",
        "insurance revenue", "net profit for the year",
        "profit before income tax", "profit or loss",
    ),
    "全面收入表": (
        "综合收益总额", "其他综合收益", "total comprehensive income",
        "other comprehensive income",
    ),
    "现金流量表": (
        "经营活动产生的现金流量", "经营活动现金流入小计",
        "投资活动现金流入小计", "net cash flows", "netcashflows",
        "cash and cash equivalents at the end", "net increase in cash",
    ),
    "股东权益变动表": (
        "本年增减变动额", "股东权益变动", "年末余额", "期末余额",
        "statement of changes in equity", "changes in equity",
        "31 december 2025", "31 december 2024",
    ),
}


def infer_docx_table_statement(
    table: TableGrid,
    *,
    candidates: set[str] | None = None,
    grammar: dict[str, Any] | None = None,
) -> str:
    source = re.sub(r"\s+", "", _source_grid_text(table)).casefold()
    caption = re.sub(r"\s+", "", str(table.caption or "")).casefold()
    scores: dict[str, float] = {}
    allowed = set(candidates or ())
    for statement, hints in _STATEMENT_HINTS.items():
        if allowed and statement not in allowed:
            continue
        score = 0.0
        for hint in hints:
            compact_hint = re.sub(r"\s+", "", hint).casefold()
            if compact_hint and compact_hint in source:
                score += max(1.0, len(compact_hint) / 4.0)
            if compact_hint and compact_hint in caption:
                score += 2.0
        if score:
            scores[statement] = score
    if not scores:
        return ""
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    if len(ordered) == 1:
        return ordered[0][0]
    if ordered[0][1] >= ordered[1][1] * 1.15:
        return ordered[0][0]
    return ""


def _has_financial_values(table: TableGrid) -> bool:
    for row in table.source_grid or []:
        for cell in row.get("cells") or []:
            text = str(cell.get("text") or "").strip()
            compact = text.replace(",", "").replace("，", "").replace(" ", "")
            if compact in {"-", "—", "–", "－", "―"}:
                return True
            if re.fullmatch(r"[（(]?[-−]?\d+(?:\.\d+)?[)）]?%?", compact):
                if re.fullmatch(r"(?:19|20)\d{2}", compact):
                    continue
                return True
    return False


def _has_table_content(table: TableGrid) -> bool:
    return any(
        str(cell.get("text") or "").strip()
        for row in table.source_grid or []
        for cell in row.get("cells") or []
    )


def resolve_docx_table_context(
    table: TableGrid,
    structure: DocumentStructure,
    grammar: dict[str, Any] | None = None,
) -> None:
    """Resolve a DOCX table by section/block order and table row semantics."""

    evidence = table.evidence[0] if table.evidence else {}
    if not _has_table_content(table):
        table.context_kind = "unknown"
        table.context_basis = "docx_empty_table"
        table.title = table.caption or ""
        table.statement_type = "未知表格"
        evidence.update({
            "context_kind": table.context_kind,
            "context_basis": table.context_basis,
            "context_path": list(table.context_path),
        })
        return
    note_section = _docx_note_section(table, structure)
    if note_section is not None:
        candidates = [
            node for node in structure.of_kind("note_heading", "note_continuation")
            if _is_descendant(structure, node, note_section.node_id)
            and node.context.get("block_index") is not None
            and table.block_index is not None
            and int(node.context["block_index"]) <= int(table.block_index)
        ]
        candidates.sort(key=lambda node: (
            int(node.context.get("block_index") or 0),
            1 if node.kind == "note_continuation" else 0,
            node.node_id,
        ))
        selected = candidates[-1] if candidates else note_section
        context = dict(selected.context or {})
        primary = _primary_note_node(structure, selected)
        primary_context = dict(primary.context or {})
        selected_title = str(selected.title or context.get("title") or "")
        primary_title = str(
            primary_context.get("title")
            or primary.title
            or selected_title
        )
        table.parent_node_id = selected.node_id
        table.context_kind = (
            "note_continuation"
            if selected.kind == "note_continuation"
            or str(context.get("source_kind") or "").endswith("continuation")
            else "note"
        )
        table.context_basis = (
            "docx_block_order_note_continuation"
            if table.context_kind == "note_continuation"
            else "docx_block_order_note_heading"
        )
        table.context_path = structure.context_path(selected.node_id)
        table.statement_type = "附注"
        table.title = selected_title
        table.note_title = primary_title
        child_reference = str(context.get("note_child_reference") or "")
        parent_reference = str(
            context.get("note_reference")
            or context.get("section_reference")
            or ""
        )
        normalized = str(context.get("normalized_reference") or "")
        if not normalized:
            normalized = (
                combine_reference(parent_reference, child_reference)
                if parent_reference and child_reference
                else parent_reference
            )
        table.note_reference = parent_reference or normalized
        table.scope = str(context.get("scope") or note_section.context.get("scope") or "unknown")
        table.currency = str(context.get("currency") or table.currency or "")
        table.unit = str(context.get("unit") or table.unit or "")
        evidence.update({
            "note_reference": parent_reference,
            "note_child_reference": child_reference,
            "normalized_reference": normalized,
            "note_title": table.note_title,
            "parent_title": table.note_title,
            "table_title": table.title,
            "primary_note_title": table.note_title,
            "note_subtitle": (
                selected_title
                if selected.node_id != primary.node_id
                else ""
            ),
            "note_heading_level": int(
                primary_context.get("heading_level") or 1
            ),
            "note_subheading_level": int(
                context.get("heading_level") or 1
            ),
            "note_identity": {
                "explicit_reference": parent_reference,
                "child_reference": child_reference,
                "sequence_reference": normalized,
                "title": table.note_title,
                "parent_title": table.note_title,
                "subtitle": (
                    selected_title
                    if selected.node_id != primary.node_id
                    else ""
                ),
                "scope": table.scope,
            },
            "context_kind": table.context_kind,
            "context_basis": table.context_basis,
            "context_path": list(table.context_path),
        })
        return

    if not _has_financial_values(table):
        table.context_kind = "unknown"
        table.context_basis = "docx_table_without_financial_values"
        table.title = table.caption or ""
        table.statement_type = "未知表格"
        evidence.update({
            "context_kind": table.context_kind,
            "context_basis": table.context_basis,
            "context_path": list(table.context_path),
        })
        return

    main_nodes = list(structure.of_kind("main_statement"))
    same_section = [
        node for node in main_nodes
        if table.section_index is not None
        and int(node.context.get("section_index") or -1) == int(table.section_index)
    ]
    body_candidates = [
        node for node in same_section
        if node.context.get("source") == "docx_body_heading"
        and (table.block_index is None
             or int(node.context.get("block_index") or -1) <= int(table.block_index))
    ]
    if body_candidates:
        selected = max(
            body_candidates,
            key=lambda node: (int(node.context.get("block_index") or -1), node.node_id),
        )
    else:
        candidate_types = {
            str(node.context.get("statement_type") or "")
            for node in same_section
            if str(node.context.get("statement_type") or "")
        }
        inferred = infer_docx_table_statement(
            table, candidates=candidate_types or None, grammar=grammar,
        )
        matching = [
            node for node in same_section
            if not inferred or node.context.get("statement_type") == inferred
        ]
        if not matching and not same_section:
            preceding = [
                node for node in main_nodes
                if node.context.get("block_index") is not None
                and table.block_index is not None
                and int(node.context.get("block_index")) <= int(table.block_index)
            ]
            matching = sorted(
                preceding,
                key=lambda node: (
                    int(node.context.get("section_index") or -1),
                    int(node.context.get("block_index") or -1),
                    node.node_id,
                ),
            )[-1:]
        if not matching and same_section:
            matching = same_section
        selected = matching[0] if matching else None
    if selected is None:
        table.context_kind = "unknown"
        table.context_basis = "docx_main_statement_not_found"
        table.title = table.caption or ""
        table.statement_type = "未知表格"
        evidence["context_basis"] = table.context_basis
        return
    context = dict(selected.context or {})
    table.parent_node_id = selected.node_id
    table.context_kind = "main_statement"
    table.context_basis = (
        "docx_body_heading_order"
        if context.get("source") == "docx_body_heading"
        else "docx_section_header_and_row_semantics"
    )
    table.context_path = structure.context_path(selected.node_id)
    table.title = selected.title
    table.statement_type = str(context.get("statement_type") or "未知表格")
    table.scope = str(context.get("scope") or "unknown")
    table.currency = str(context.get("currency") or table.currency or "")
    table.unit = str(context.get("unit") or table.unit or "")
    evidence.update({
        "context_kind": table.context_kind,
        "context_basis": table.context_basis,
        "context_path": list(table.context_path),
    })


def register_table_node(
    table: TableGrid,
    structure: DocumentStructure,
) -> None:
    """Register a table into a structure after context resolution."""

    node_id = "NODE-TABLE-" + hashlib.sha256(table.id.encode("utf-8")).hexdigest()[:16]
    if structure.get(node_id) is not None:
        table.node_id = node_id
        return
    if table.context_kind == "note_continuation":
        kind = "continuation_table"
    elif table.context_kind == "unknown":
        kind = "unknown_table"
    else:
        kind = "table"
    parent_id = table.parent_node_id or next(
        (node.node_id for node in structure.of_kind("report_section")),
        None,
    )
    context_basis = str(
        (table.evidence[0].get("context") or {}).get("context_basis")
        if table.evidence else ""
    )
    if not context_basis and table.evidence:
        context_basis = str(table.evidence[0].get("context_basis") or "")
    structure.add_node(StructureNode(
        node_id=node_id,
        kind=kind,
        title=table.title or table.note_title or "未命名表格",
        page=table.page,
        parent_id=parent_id,
        span=[table.page, table.page] if table.page is not None else [],
        context={
            "statement_type": table.statement_type,
            "context_kind": table.context_kind,
            "note_reference": table.note_reference,
            "note_title": table.note_title,
            "scope": table.scope,
            "currency": table.currency,
            "unit": table.unit,
            "context_path": list(table.context_path),
            "section_index": table.section_index,
            "block_index": table.block_index,
            "table_index": table.table_index,
        },
        confidence=float(table.context_confidence or table.confidence or 0),
        evidence=[{
            "source": "table_context_binding",
            "table_id": table.id,
            "bbox": list(table.bbox) if table.bbox else None,
            "context_basis": context_basis,
        }],
    ))
    table.node_id = node_id


def _apply_context(
    table: TableGrid,
    node: StructureNode,
    structure: DocumentStructure,
    *,
    context_kind: str,
    context_basis: str,
    candidates: list[dict[str, Any]],
) -> None:
    context = dict(node.context or {})
    table.parent_node_id = node.node_id
    table.context_kind = context_kind
    context_note_reference = str(context.get("note_reference") or "")
    context_note_title = str(context.get("note_title") or "")
    table.note_reference = context_note_reference or table.note_reference
    table.note_title = context_note_title or table.note_title
    table.context_path = structure.context_path(node.node_id)
    table.context_confidence = min(
        float(table.confidence or 0),
        float(node.confidence or 0.9),
    )
    table.context_candidates = list(candidates)
    table.scope = table.scope if table.scope not in {"", "unknown"} else str(
        context.get("scope") or "unknown"
    )
    table.currency = table.currency or str(context.get("currency") or "")
    table.unit = table.unit or str(context.get("unit") or "")
    if context_kind in NOTE_CONTEXT_KINDS:
        table.statement_type = "附注"
        if not table.title:
            table.title = table.note_title
        table.reasons = [
            reason for reason in table.reasons
            if reason not in {"statement_title_unbound", "statement_title_ambiguous"}
        ]
        for column in table.columns:
            if column.scope in {"", "unknown"} and table.scope != "unknown":
                column.scope = table.scope
            column.currency = column.currency or table.currency
            column.unit = column.unit or table.unit
            column.reasons = [
                reason for reason in column.reasons
                if not (
                    reason == "scope_unbound" and column.scope != "unknown"
                ) and not (
                    reason == "currency_unbound" and column.currency
                ) and not (
                    reason == "unit_unbound" and column.unit
                )
            ]
    else:
        statement_type = str(context.get("statement_type") or "")
        if statement_type:
            table.statement_type = statement_type
    table.evidence[0]["context"] = {
        "context_kind": context_kind,
        "context_basis": context_basis,
        "context_path": list(table.context_path),
        "parent_node_id": node.node_id,
        "note_reference": table.note_reference,
        "note_title": table.note_title,
        "context_confidence": table.context_confidence,
        "context_candidates": list(candidates),
    }


def bind_table_context(table: TableGrid, structure: DocumentStructure) -> None:
    """Bind and register a table node; never infer main-statement identity from rows."""
    if not structure.nodes:
        return
    note_node = None
    note_basis = ""
    candidates: list[dict[str, Any]] = []
    if _page_in_note_section(structure, table.page):
        note_node, note_basis, candidates = _note_context_node(table, structure)
    main_node = None
    if note_node is None:
        main_node = _main_context_node(table, structure)
    if note_node is not None:
        page_continuation = any(
            node.kind == "note_continuation" and node.page == note_node.page
            for node in structure.of_kind("note_continuation")
        )
        _apply_context(
            table, note_node, structure,
            context_kind=(
                "note_continuation"
                if note_node.kind == "note_continuation" or page_continuation
                else "note"
            ),
            context_basis=(
                "same_page_child_of_continuation"
                if page_continuation else note_basis
            ),
            candidates=candidates,
        )
    elif main_node is not None:
        _apply_context(
            table, main_node, structure,
            context_kind="main_statement",
            context_basis="same_page_statement_title",
            candidates=[],
        )
    else:
        table.context_kind = "unknown"
        table.context_candidates = candidates
    register_table_node(table, structure)


__all__ = [
    "NOTE_CONTEXT_KINDS",
    "bind_table_context",
    "infer_docx_table_statement",
    "register_table_node",
    "resolve_docx_table_context",
]
