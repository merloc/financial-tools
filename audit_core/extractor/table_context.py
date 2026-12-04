"""Assign document-tree context to recovered tables before fact projection."""
from __future__ import annotations

import hashlib
from typing import Any, Iterable

from audit_core.contracts.document import TableGrid
from audit_core.contracts.structure import DocumentStructure, StructureNode, TableContext


NOTE_STATEMENT = "附注"


def _node_id(kind: str, key: str) -> str:
    digest = hashlib.sha256(f"{kind}:{key}".encode("utf-8")).hexdigest()[:16]
    return f"NODE-{digest}"


def _table_period(table: TableGrid) -> str:
    for column in table.columns:
        year = str((column.period or {}).get("year") or "")
        if year:
            return year
    return ""


def _table_value(table: TableGrid, field: str) -> str:
    value = str(getattr(table, field, "") or "")
    if value:
        return value
    return next(
        (str(getattr(column, field, "") or "") for column in table.columns
         if str(getattr(column, field, "") or "")),
        "",
    )


def _note_fields(table: TableGrid) -> tuple[str, str, bool]:
    evidence = table.evidence[0] if table.evidence else {}
    reference = str(
        evidence.get("note_reference")
        or getattr(table, "note_reference", "")
        or ""
    )
    title = str(
        evidence.get("note_title")
        or getattr(table, "note_title", "")
        or table.title
        or ""
    )
    continuation = bool(
        table.continuation_of
        or evidence.get("continuation")
        or evidence.get("continuation_link")
    )
    return reference, title, continuation


def _context_for_table(
    table: TableGrid,
    parent: TableGrid | None = None,
) -> TableContext:
    statement = str(table.statement_type or "未知表格")
    period = _table_period(table)
    scope = str(table.scope or "unknown")
    currency = str(table.currency or "")
    unit = str(table.unit or "")
    inheritance = ""
    if parent is not None:
        scope = scope if scope != "unknown" else str(parent.scope or "unknown")
        currency = currency or _table_value(parent, "currency")
        unit = unit or _table_value(parent, "unit")
        period = period or _table_period(parent)
        inheritance = "parent_table"
    if statement == NOTE_STATEMENT:
        reference, title, continuation = _note_fields(table)
        path = ["财务报表附注"]
        if reference or title:
            label = ".".join(item for item in (reference, title) if item)
            path.append(label)
        if continuation:
            path.append("续表")
        return TableContext(
            context_kind="note_continuation" if continuation else "note_table",
            statement_type=NOTE_STATEMENT,
            note_reference=reference,
            note_title=title,
            parent_table_id=table.continuation_of or "",
            context_path=path,
            scope=scope,
            period=period,
            currency=currency,
            unit=unit,
            inheritance_basis=inheritance,
        )
    if statement == "未知表格" or not statement:
        return TableContext(
            context_kind="unknown",
            statement_type="未知表格",
            context_path=[],
            scope=scope,
            period=period,
            currency=currency,
            unit=unit,
        )
    return TableContext(
        context_kind="main_statement",
        statement_type=statement,
        context_path=[table.title or statement],
        scope=scope,
        period=period,
        currency=currency,
        unit=unit,
    )


def _apply_context_fields(table: TableGrid, context: TableContext) -> None:
    if context.scope != "unknown":
        table.scope = context.scope
    table.currency = table.currency or context.currency
    table.unit = table.unit or context.unit
    for column in table.columns:
        if column.scope == "unknown" and context.scope != "unknown":
            column.scope = context.scope
        column.currency = column.currency or context.currency
        column.unit = column.unit or context.unit
        if not column.period.get("year") and context.period:
            column.period = {"year": context.period}
    table.context_kind = context.context_kind
    table.note_reference = context.note_reference
    table.note_title = context.note_title
    table.context_path = list(context.context_path)
    table.context_confidence = 0.95 if context.context_kind != "unknown" else 0.2
    if table.evidence:
        table.evidence[0].update({
            "context_kind": context.context_kind,
            "context_path": list(context.context_path),
            "note_reference": context.note_reference or table.evidence[0].get("note_reference", ""),
            "note_title": context.note_title or table.evidence[0].get("note_title", ""),
            "context_basis": context.inheritance_basis or "explicit_table_context",
            "context_confidence": table.context_confidence,
        })


def _ensure_report_parent(structure: DocumentStructure) -> StructureNode:
    for node in structure.nodes:
        if node.kind == "report_section" and node.title == "财务报告":
            return node
    roots = [node for node in structure.nodes if not node.parent_id]
    root = roots[0] if roots else StructureNode(
        node_id=_node_id("document", structure.document_id),
        kind="document",
        title=structure.document_id,
    )
    if not roots:
        structure.nodes.append(root)
        structure.root_node_ids = [root.node_id]
    report = StructureNode(
        node_id=_node_id("report_section", f"{structure.document_id}:financial_report"),
        kind="report_section",
        title="财务报告",
        parent_id=root.node_id,
        confidence=0.7,
    )
    root.children.append(report.node_id)
    structure.nodes.append(report)
    return report


def _find_or_create_parent(
    structure: DocumentStructure,
    table: TableGrid,
    context: TableContext,
    report: StructureNode,
) -> StructureNode:
    if context.context_kind == "main_statement":
        for node in structure.nodes:
            if node.kind == "main_statement" and (
                node.context.get("statement_type") == context.statement_type
                or node.title == context.statement_type
            ):
                return node
        node = StructureNode(
            node_id=_node_id("main_statement", f"{structure.document_id}:{context.statement_type}"),
            kind="main_statement",
            title=table.title or context.statement_type,
            page=table.page,
            parent_id=report.node_id,
            span=[table.page, table.page] if table.page is not None else [],
            context={"statement_type": context.statement_type},
            confidence=0.8,
        )
        report.children.append(node.node_id)
        structure.nodes.append(node)
        return node
    if context.context_kind in {"note_table", "note_continuation"}:
        section = next((node for node in structure.nodes if node.kind == "note_section"), None)
        if section is None:
            section = StructureNode(
                node_id=_node_id("note_section", f"{structure.document_id}:notes"),
                kind="note_section",
                title="财务报表附注",
                parent_id=report.node_id,
                context={"statement_type": "附注"},
                confidence=0.7,
            )
            report.children.append(section.node_id)
            structure.nodes.append(section)
        heading_key = context.note_reference or context.note_title or str(table.page)
        heading_id = _node_id("note_heading", f"{structure.document_id}:{heading_key}")
        heading = next((node for node in structure.nodes if node.node_id == heading_id), None)
        if heading is None:
            heading = StructureNode(
                node_id=heading_id,
                kind="note_heading",
                title=context.note_title or context.note_reference or "未命名附注",
                page=table.page,
                parent_id=section.node_id,
                span=[table.page, table.page] if table.page is not None else [],
                context={
                    "statement_type": "附注",
                    "note_reference": context.note_reference,
                },
                confidence=0.85,
            )
            section.children.append(heading.node_id)
            structure.nodes.append(heading)
        return heading
    return report


def apply_table_contexts(
    tables: Iterable[TableGrid],
    structure_data: dict[str, Any] | None,
) -> dict[str, Any]:
    """Attach deterministic table nodes and return the final structure payload."""
    tables = list(tables)
    if not structure_data:
        return {}
    structure = DocumentStructure.from_dict(structure_data)
    report = _ensure_report_parent(structure)
    table_by_id = {table.id: table for table in tables}
    for table in tables:
        parent_table = table_by_id.get(table.continuation_of or "")
        context = _context_for_table(table, parent_table)
        _apply_context_fields(table, context)
        parent = _find_or_create_parent(structure, table, context, report)
        kind = (
            "unknown_table" if context.context_kind == "unknown"
            else "continuation_table" if context.context_kind == "note_continuation"
            else "table"
        )
        node_id = _node_id("table", f"{structure.document_id}:{table.id}")
        existing = next((node for node in structure.nodes if node.node_id == node_id), None)
        if existing is None:
            node = StructureNode(
                node_id=node_id,
                kind=kind,
                title=table.title,
                page=table.page,
                parent_id=parent.node_id,
                span=[table.page, table.page] if table.page is not None else [],
                context=context.to_dict(),
                confidence=table.confidence,
                evidence=[{
                    "basis": "table_context",
                    "table_id": table.id,
                    "statement_type": table.statement_type,
                }],
            )
            parent.children.append(node.node_id)
            structure.nodes.append(node)
        else:
            node = existing
        table.node_id = node.node_id
        table.parent_node_id = parent.node_id
    structure.status = "final"
    return structure.require_valid().to_dict()


__all__ = ["apply_table_contexts"]
