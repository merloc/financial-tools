"""Project recovered table grids into a stable, fact-independent catalog."""
from __future__ import annotations

from typing import Any

from audit_core.contracts.document import TableGrid

from .facts import row_note_reference


def build_table_catalog(tables: list[TableGrid]) -> list[dict[str, Any]]:
    catalog = []
    for table in tables:
        note_reference_rows = [
            row.index
            for row in table.rows
            if row_note_reference(table, row.index).source in {"row_cell", "row_suffix"}
        ]
        catalog.append({
            "table_id": table.id,
            "page": table.page,
            "title": table.title,
            "statement_type": table.statement_type,
            "scope": table.scope,
            "currency": table.currency,
            "unit": table.unit,
            "context_kind": table.context_kind,
            "note_reference": table.note_reference,
            "note_child_reference": (
                (table.evidence[0].get("note_child_reference") if table.evidence else "")
                or ""
            ),
            "note_sequence_reference": (
                (
                    (table.evidence[0].get("note_identity") or {}).get(
                        "sequence_reference"
                    )
                    if table.evidence else ""
                )
                or ""
            ),
            "note_title": table.note_title,
            "parent_table_id": table.continuation_of or "",
            "context_path": list(table.context_path),
            "row_count": len(table.rows),
            "column_count": len(table.columns),
            "periods": sorted({
                str(column.period.get("year"))
                for column in table.columns
                if column.period.get("year")
            }),
            "column_roles": {
                str(column.index): column.role for column in table.columns
            },
            "note_reference_row_count": len(set(note_reference_rows)),
            "status": table.status,
            "confidence": table.confidence,
            "reasons": list(table.reasons),
            "evidence_pages": sorted({
                int(item.get("page"))
                for item in table.evidence or []
                if item.get("page") is not None
            } | ({int(table.page)} if table.page is not None else set())),
        })
    return catalog


__all__ = ["build_table_catalog"]
