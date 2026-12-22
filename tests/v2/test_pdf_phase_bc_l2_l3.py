"""PDF Phase B/C acceptance tests: China Life 2025/2024 note L3 and main-to-note L2 + mutation tests."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from audit_v2.adapters import PdfAdapter
from audit_v2.checks.l2_main_to_note import run_l2_checks
from audit_v2.checks.l3_note_tables import run_l3_checks
from audit_v2.models.checks import CheckStatus
from audit_v2.structure.outline import build_structure

PDF_DIR = Path(__file__).resolve().parents[2] / "年报" / "pdf"

PDF_SAMPLES = [
    ("中国人寿：中国人寿2025年年度报告.pdf", 0.88, 0.80, 0),
    ("中国人寿：中国人寿2024年年度报告.pdf", 0.77, 0.45, 0),  # 2024 BS/IS include 2022/2023 historical IFRS4 columns
]


@pytest.mark.parametrize("filename,min_l3_rate,min_l2_rate,max_fake_refs", PDF_SAMPLES)
def test_pdf_phase_bc_l3_and_l2_coverage(
    filename: str,
    min_l3_rate: float,
    min_l2_rate: float,
    max_fake_refs: int,
) -> None:
    path = PDF_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample PDF: {path}")
    structure = build_structure(PdfAdapter().parse(path))

    l3_checks = run_l3_checks(structure, tolerance=Decimal("1"))
    assert len(l3_checks) >= 800
    l3_passed = sum(1 for c in l3_checks if c.status in (CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH))
    l3_rate = l3_passed / len(l3_checks)
    assert l3_rate >= min_l3_rate, f"{filename}: L3 pass rate {l3_rate:.3f} < {min_l3_rate:.3f}"

    l2_checks = run_l2_checks(structure, tolerance=Decimal("1"))
    assert len(l2_checks) >= 120
    fake_refs = [c for c in l2_checks if c.reason == "note_node_not_found"]
    assert len(fake_refs) <= max_fake_refs, f"{filename}: unexpected missing note refs: {[c.title for c in fake_refs]}"
    l2_passed = sum(1 for c in l2_checks if c.status in (CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH))
    l2_rate = l2_passed / len(l2_checks)
    assert l2_rate >= min_l2_rate, f"{filename}: L2 pass rate {l2_rate:.3f} < {min_l2_rate:.3f}"


@pytest.mark.parametrize("filename", [s[0] for s in PDF_SAMPLES])
def test_pdf_phase_bc_l2_and_l3_mutation_detection(filename: str) -> None:
    path = PDF_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample PDF: {path}")
    structure = build_structure(PdfAdapter().parse(path))

    # L2 mutation test across 4 distinct note tables.
    l2_base = run_l2_checks(structure, tolerance=Decimal("1"))
    l2_targets = []
    seen_tbls: set[str] = set()
    for c in l2_base:
        tid = str(c.metadata.get("note_table_id") or "")
        if (
            c.status == CheckStatus.EXACT_MATCH
            and len(c.evidence) >= 2
            and c.evidence[1].role == "note"
            and tid
            and tid not in seen_tbls
        ):
            l2_targets.append(c)
            seen_tbls.add(tid)
            if len(l2_targets) >= 4:
                break
    assert len(l2_targets) == 4

    for target in l2_targets:
        ev = target.evidence[1]
        note_tbl = next(t for t in structure.note_tables if t.table_id == target.metadata["note_table_id"])
        row = next(r for r in note_tbl.rows if r.phys_table_no == ev.table_no and r.phys_row_idx == ev.row_idx)
        orig = row.values[ev.col_idx]
        assert orig is not None
        row.values[ev.col_idx] = orig + Decimal("9999")
        try:
            after = run_l2_checks(structure, tolerance=Decimal("1"))
        finally:
            row.values[ev.col_idx] = orig
        matched = [c for c in after if c.check_id == target.check_id]
        assert len(matched) == 1
        assert matched[0].status == CheckStatus.MISMATCH, (
            f"{filename}: L2 mutation on {target.title} not detected!"
        )

    # L3 mutation test across 3 distinct note tables.
    l3_base = run_l3_checks(structure, tolerance=Decimal("1"))
    l3_targets = []
    seen_l3: set[str] = set()
    for c in l3_base:
        if c.status == CheckStatus.EXACT_MATCH and c.evidence and c.statement_or_note not in seen_l3:
            l3_targets.append(c)
            seen_l3.add(c.statement_or_note)
            if len(l3_targets) >= 3:
                break
    assert len(l3_targets) == 3

    for target in l3_targets:
        ev = target.evidence[-1]
        note_tbl = next(t for t in structure.note_tables if f"({t.table_id})" in target.statement_or_note)
        row = next(r for r in note_tbl.rows if r.phys_table_no == ev.table_no and r.phys_row_idx == ev.row_idx)
        orig = row.values[ev.col_idx]
        assert orig is not None
        row.values[ev.col_idx] = orig + Decimal("999")
        try:
            after = run_l3_checks(structure, tolerance=Decimal("1"))
        finally:
            row.values[ev.col_idx] = orig
        matched = [c for c in after if c.check_id == target.check_id]
        assert len(matched) == 1
        assert matched[0].status == CheckStatus.MISMATCH, (
            f"{filename}: L3 mutation on {target.title} not detected!"
        )
