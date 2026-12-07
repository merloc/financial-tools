"""Resolve recovered tables into the document structure tree."""
from __future__ import annotations

import hashlib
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
        },
        confidence=float(table.context_confidence or table.confidence or 0),
        evidence=[{
            "source": "table_context_binding",
            "table_id": table.id,
            "bbox": list(table.bbox) if table.bbox else None,
            "context_basis": str(table.evidence[0].get("context", {}).get("context_basis") or ""),
        }],
    ))
    table.node_id = node_id


__all__ = ["NOTE_CONTEXT_KINDS", "bind_table_context"]
