"""End-to-end V2 structured audit pipeline (offline, deterministic, format-agnostic UDM core)."""
from __future__ import annotations

import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

from audit_v2.adapters import DocxAdapter, PdfAdapter
from audit_v2.checks import run_l1_checks, run_l2_checks, run_l3_checks
from audit_v2.models.checks import DocumentAuditResult
from audit_v2.structure.outline import build_structure


def run_audit_v2(
    path: str | Path,
    *,
    tolerance: Decimal = Decimal("1"),
) -> DocumentAuditResult:
    """Run the full V2 extraction + structure + L1/L2/L3 audit pipeline on a DOCX or text PDF file."""
    started = time.perf_counter()
    doc_path = Path(path)
    ext = doc_path.suffix.lower()
    adapter = PdfAdapter() if ext == ".pdf" else DocxAdapter()
    doc = adapter.parse(doc_path)
    structure = build_structure(doc)
    l1 = run_l1_checks(structure, tolerance=tolerance)
    l3 = run_l3_checks(structure, tolerance=tolerance)
    l2 = run_l2_checks(structure, tolerance=tolerance)
    all_checks = [*l1, *l2, *l3]
    elapsed = time.perf_counter() - started
    arch_counts = Counter(t.archetype.value for t in structure.note_tables)
    summary = {
        "engine": "v2",
        "is_single_entity": structure.is_single_entity,
        "default_currency": structure.default_currency,
        "default_unit": structure.default_unit,
        "main_logical_tables": len(structure.main_tables),
        "main_physical_tables": sum(len(t.phys_table_nos) for t in structure.main_tables),
        "note_logical_tables": len(structure.note_tables),
        "note_outline_nodes": len(structure.note_index),
        "note_archetypes": dict(arch_counts),
        "main_tables_detail": [
            {
                "table_id": t.table_id,
                "statement_type": t.statement_type,
                "title": t.title,
                "scope": t.scope,
                "scopes": sorted(
                    {
                        sc
                        for sc in [t.scope, *(c.scope for c in t.amount_columns)]
                        if sc and sc not in {"unknown"}
                    }
                ),
                "years": sorted(
                    {str(c.period.year) for c in t.amount_columns if c.period.year},
                    reverse=True,
                ),
                "currency": t.currency or structure.default_currency,
                "unit": t.unit or structure.default_unit,
                "phys_table_nos": list(t.phys_table_nos),
                "archetype": t.archetype.value,
                "row_count": len(t.rows),
                "amount_col_count": len(t.amount_columns),
            }
            for t in structure.main_tables
        ],
    }
    return DocumentAuditResult(
        filename=doc.filename,
        path=doc.path,
        audit=doc.audit,
        structure_summary=summary,
        checks=all_checks,
        elapsed_seconds=round(elapsed, 3),
    )
