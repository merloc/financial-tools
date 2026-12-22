"""PDF Phase A acceptance tests: generic vector PdfAdapter + China Life 2025/2024 main statements & L1."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from audit_v2.adapters import DocumentAdapter, PdfAdapter
from audit_v2.checks.l1_main_statements import run_l1_checks
from audit_v2.models.checks import CheckStatus
from audit_v2.pipeline import run_audit_v2
from audit_v2.structure.outline import build_structure

PDF_DIR = Path(__file__).resolve().parents[2] / "年报" / "pdf"

CHINA_LIFE_SAMPLES = [
    ("中国人寿：中国人寿2025年年度报告.pdf", 8, 14, 170, "百万元"),
    ("中国人寿：中国人寿2024年年度报告.pdf", 10, 16, 276, "百万元"),
]


def test_pdf_adapter_implements_document_adapter_protocol() -> None:
    assert isinstance(PdfAdapter(), DocumentAdapter)


@pytest.mark.parametrize("filename,exp_main_logical,exp_main_phys,min_l1,exp_unit", CHINA_LIFE_SAMPLES)
def test_pdf_phase_a_main_tables_and_l1_exact(
    filename: str,
    exp_main_logical: int,
    exp_main_phys: int,
    min_l1: int,
    exp_unit: str,
) -> None:
    path = PDF_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample PDF: {path}")
    res = run_audit_v2(path)
    summary = res.structure_summary
    assert res.elapsed_seconds < 12.0, f"{filename}: too slow ({res.elapsed_seconds:.2f}s)"
    assert summary["main_logical_tables"] == exp_main_logical
    assert summary["main_physical_tables"] == exp_main_phys
    assert summary["default_unit"] == exp_unit

    l1 = res.level_stats("L1")
    assert l1["total"] >= min_l1
    assert l1["mismatch"] == 0, f"{filename}: unexpected L1 mismatches"
    assert l1["exact_match"] == l1["total"]


@pytest.mark.parametrize("filename", [s[0] for s in CHINA_LIFE_SAMPLES])
def test_pdf_phase_a_l1_mutation_detection(filename: str) -> None:
    path = PDF_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample PDF: {path}")
    structure = build_structure(PdfAdapter().parse(path))
    base_checks = run_l1_checks(structure, tolerance=Decimal("1"))
    assert base_checks
    assert all(c.status == CheckStatus.EXACT_MATCH for c in base_checks)

    # Pick diverse passed checks across Balance Sheet, Income Statement, Cash Flow, and Equity Statement.
    targets = []
    seen_stmt: set[str] = set()
    for c in base_checks:
        stmt_type = c.statement_or_note.split(" ")[0]
        if stmt_type not in seen_stmt and c.evidence:
            targets.append(c)
            seen_stmt.add(stmt_type)
    assert len(targets) >= 3

    delta = Decimal("777")
    for target in targets:
        ev = target.evidence[-1]
        mt = next(t for t in structure.main_tables if f"({t.table_id})" in target.statement_or_note)
        row = next(
            r for r in mt.rows
            if r.phys_table_no == ev.table_no and r.phys_row_idx == ev.row_idx
        )
        orig = row.values[ev.col_idx]
        assert orig is not None
        row.values[ev.col_idx] = orig + delta
        try:
            after = run_l1_checks(structure, tolerance=Decimal("1"))
        finally:
            row.values[ev.col_idx] = orig
        matched = [c for c in after if c.check_id == target.check_id]
        assert len(matched) == 1
        assert matched[0].status == CheckStatus.MISMATCH, (
            f"{filename}: mutation on {target.title} not detected!"
        )
