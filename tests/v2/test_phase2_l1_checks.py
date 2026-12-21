"""Phase 2 tests: L1 main-statement internal audit checks + mutation tests."""
from __future__ import annotations

import copy
from decimal import Decimal
from pathlib import Path

import pytest

from audit_v2.adapters.docx_reader import read_docx
from audit_v2.checks.l1_main_statements import run_l1_checks
from audit_v2.models.checks import CheckStatus
from audit_v2.structure.outline import build_structure

WORD_DIR = Path(__file__).resolve().parents[2] / "年报" / "word"
WORD_FILES = [
    "1.新华人寿2025年PRC审计报告-A股-final for print.docx",
    "ZhongAn 2025 HKFRS Report-final.docx",
    "ZhongAn 2025 PRC report (17+9) - final.docx",
    "ZhongAn 2025 PRC report (4+39) -Final.docx",
]


@pytest.mark.parametrize("filename", WORD_FILES)
def test_phase2_l1_all_word_docs(filename: str) -> None:
    path = WORD_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample report: {path}")
    struct = build_structure(read_docx(path))
    checks = run_l1_checks(struct, tolerance=Decimal("1"))
    assert len(checks) >= 20, f"{filename}: too few L1 checks ({len(checks)})"
    mismatches = [c for c in checks if c.status == CheckStatus.MISMATCH]
    assert not mismatches, (
        f"{filename}: {len(mismatches)} unexpected L1 mismatches:\n"
        + "\n".join(
            f"  {c.statement_or_note} | {c.scope} | {c.period} | {c.title} | "
            f"calc={c.calculated} vs disc={c.disclosed} diff={c.difference} | {c.formula}"
            for c in mismatches[:15]
        )
    )


@pytest.mark.parametrize("filename", WORD_FILES)
def test_phase2_l1_mutation_detection(filename: str) -> None:
    """Mutating a single number in any main statement MUST trigger MISMATCH (zero numeric-closure hiding)."""
    path = WORD_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample report: {path}")
    struct = build_structure(read_docx(path))
    base_checks = run_l1_checks(struct, tolerance=Decimal("1"))
    assert base_checks

    # Mutate 1 balance sheet asset row by +1000, 1 income statement row by +1000, 1 cash flow row by +1000.
    mutated_any = 0
    for stmt_type in ("资产负债表", "利润表", "现金流量表", "股东权益变动表"):
        tbl = next((t for t in struct.main_tables if t.statement_type == stmt_type), None)
        if tbl is None:
            continue
        # Pick a non-zero detail row in the first amount column.
        amt_col = tbl.amount_columns[0]
        target_row = next(
            (
                r for r in tbl.rows
                if not r.is_section_header and not r.is_memo and not r.is_total and not r.is_subtotal
                and r.values.get(amt_col.col_idx) not in (None, Decimal("0"))
            ),
            None,
        )
        if target_row is None:
            continue
        orig_val = target_row.values[amt_col.col_idx]
        target_row.values[amt_col.col_idx] = orig_val + Decimal("1000")
        mut_checks = run_l1_checks(struct, tolerance=Decimal("1"))
        target_row.values[amt_col.col_idx] = orig_val
        mut_mismatches = [c for c in mut_checks if c.status == CheckStatus.MISMATCH]
        assert mut_mismatches, f"{filename}: mutation in {stmt_type} row '{target_row.label}' NOT detected!"
        mutated_any += 1
    assert mutated_any >= 3
