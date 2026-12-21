"""Phase 3 tests: L3 note-table internal audit checks + mutation tests."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from audit_v2.adapters.docx_reader import read_docx
from audit_v2.checks.l3_note_tables import run_l3_checks
from audit_v2.models.checks import CheckStatus
from audit_v2.models.structure import TableArchetype
from audit_v2.structure.outline import build_structure

WORD_DIR = Path(__file__).resolve().parents[2] / "年报" / "word"
WORD_FILES = [
    "1.新华人寿2025年PRC审计报告-A股-final for print.docx",
    "ZhongAn 2025 HKFRS Report-final.docx",
    "ZhongAn 2025 PRC report (17+9) - final.docx",
    "ZhongAn 2025 PRC report (4+39) -Final.docx",
]


@pytest.mark.parametrize("filename", WORD_FILES)
def test_phase3_l3_pass_rate(filename: str) -> None:
    path = WORD_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample report: {path}")
    struct = build_structure(read_docx(path))
    checks = run_l3_checks(struct, tolerance=Decimal("1"))
    assert len(checks) >= 400
    passed = sum(1 for c in checks if c.status in (CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH))
    rate = passed / len(checks)
    assert rate >= 0.92, f"{filename}: L3 pass rate too low: {passed}/{len(checks)} ({rate:.1%})"


@pytest.mark.parametrize("filename", WORD_FILES)
def test_phase3_l3_mutation_detection(filename: str) -> None:
    """Mutating a component cell in a passed L3 check MUST trigger MISMATCH."""
    path = WORD_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample report: {path}")
    struct = build_structure(read_docx(path))
    checks = run_l3_checks(struct, tolerance=Decimal("1"))
    assert len(checks) >= 100
    # Find passed vertical/horizontal/rollforward/measure checks and mutate 1 component each.
    tested_cats: set[str] = set()
    by_phys = {(r.phys_table_no, r.phys_row_idx): r for t in struct.note_tables for r in t.rows}
    for chk in checks:
        if chk.status != CheckStatus.EXACT_MATCH or chk.category in tested_cats:
            continue
        comp_ev = next((e for e in chk.evidence if e.role == "component" and e.value is not None), None)
        if comp_ev is None:
            continue
        row = by_phys.get((comp_ev.table_no, comp_ev.row_idx))
        if row is None or comp_ev.col_idx not in row.values or row.values[comp_ev.col_idx] is None:
            continue
        orig = row.values[comp_ev.col_idx]
        row.values[comp_ev.col_idx] = orig + Decimal("1000")
        mut_checks = run_l3_checks(struct, tolerance=Decimal("1"))
        row.values[comp_ev.col_idx] = orig
        hit = next((c for c in mut_checks if c.check_id == chk.check_id), None)
        assert hit is not None and hit.status == CheckStatus.MISMATCH, (
            f"{filename}: mutation in {chk.category} ({chk.title}) NOT detected! got {hit.status if hit else None}"
        )
        tested_cats.add(chk.category)
    assert len(tested_cats) >= 2, f"{filename}: only tested {tested_cats}"
