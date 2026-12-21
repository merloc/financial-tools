"""Phase 1 tests: native DOCX reader, UDM, outline tree, table merger, and 2D table parser."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from decimal import Decimal

import pytest

from audit_v2.adapters.docx_reader import read_docx
from audit_v2.models.structure import ColumnRole, TableArchetype
from audit_v2.structure.outline import build_structure
from audit_v2.structure.text_utils import (
    canonicalize_note_path,
    parse_cell_value,
    parse_period_info,
    unit_multiplier,
)

WORD_DIR = Path(__file__).resolve().parents[2] / "年报" / "word"
EXPECTED_FILES = {
    "1.新华人寿2025年PRC审计报告-A股-final for print.docx": (168, 10),
    "ZhongAn 2025 HKFRS Report-final.docx": (141, 7),
    "ZhongAn 2025 PRC report (17+9) - final.docx": (163, 15),
    "ZhongAn 2025 PRC report (4+39) -Final.docx": (167, 15),
}


def test_text_utils_basics() -> None:
    assert canonicalize_note_path("附注六.17(a)") == "6.17(a)"
    assert canonicalize_note_path("十一.1") == "11.1"
    assert canonicalize_note_path("56 (6)") == "56(6)"
    assert canonicalize_note_path("39(a)") == "39(a)"
    assert parse_cell_value("-") == (Decimal("0"), "dash_zero")
    assert parse_cell_value("—") == (Decimal("0"), "dash_zero")
    assert parse_cell_value("(12,345.67)") == (Decimal("-12345.67"), "amount")
    assert parse_cell_value("42,923") == (Decimal("42923"), "amount")
    assert parse_cell_value("4.5%") == (Decimal("4.5"), "percent")
    assert parse_cell_value("2025年12月31日")[1] == "text"
    p1 = parse_period_info("2025年12月31日")
    assert p1.kind == "point" and p1.end_date == "2025-12-31" and p1.balance_edge == "closing"
    p2 = parse_period_info("31 December 2024")
    assert p2.kind == "point" and p2.end_date == "2024-12-31"
    p3 = parse_period_info("2025年度")
    assert p3.kind == "duration" and p3.year == 2025
    assert unit_multiplier("百万元", "元") == Decimal("1000000")
    assert unit_multiplier("千元", "元") == Decimal("1000")


@pytest.mark.parametrize("filename,expected", sorted(EXPECTED_FILES.items()))
def test_phase1_docx_structure_on_word_corpus(filename: str, expected: tuple[int, int]) -> None:
    path = WORD_DIR / filename
    if not path.is_file():
        pytest.skip(f"Missing sample report: {path}")
    exp_tbls, exp_main_phys = expected

    doc = read_docx(path)
    assert doc.audit.source_top_tables == exp_tbls
    assert doc.audit.parsed_tables == exp_tbls
    assert doc.audit.elapsed_seconds < 3.0, f"Too slow: {doc.audit.elapsed_seconds:.2f}s"

    struct = build_structure(doc)
    actual_main_phys = sum(len(t.phys_table_nos) for t in struct.main_tables)
    assert actual_main_phys == exp_main_phys, (
        f"{filename}: expected {exp_main_phys} main physical tables, got {actual_main_phys}: "
        f"{[(t.table_id, t.statement_type, t.phys_table_nos, t.title) for t in struct.main_tables]}"
    )

    # Every main table must have a known statement type and at least 1 amount column.
    for mt in struct.main_tables:
        assert mt.statement_type in {"资产负债表", "利润表", "全面收益表", "股东权益变动表", "现金流量表"}, mt.statement_type
        assert mt.amount_columns, f"{mt.table_id} ({mt.statement_type}) has no amount columns"

    # Must have built a non-empty note outline index.
    assert len(struct.note_index) >= 20, f"{filename}: note_index too small: {len(struct.note_index)}"
    # No note reference may come from a LABEL column; all come strictly from NOTE_REF columns.
    note_ref_count = sum(
        len(r.note_ref_by_col)
        for mt in struct.main_tables
        for r in mt.rows
        if r.note_ref_by_col
    )
    assert note_ref_count >= 40, f"{filename}: unexpectedly few note refs: {note_ref_count}"
    # No Chinese sentence/label leakage inside note_ref_by_col.
    for mt in struct.main_tables:
        for r in mt.rows:
            for val in r.note_ref_by_col.values():
                assert not any(bad in val for bad in ("一般风险", "营业收入", "营业支出", "货币资金")), val


def test_zhongan_prc_mislabelled_balance_sheet_header_corrected() -> None:
    """Verify body-feature classification overrides author copy-pasted '利润表' headers."""
    for fn in ("ZhongAn 2025 PRC report (17+9) - final.docx", "ZhongAn 2025 PRC report (4+39) -Final.docx"):
        path = WORD_DIR / fn
        if not path.is_file():
            pytest.skip(f"Missing sample report: {path}")
        struct = build_structure(read_docx(path))
        by_phys = {p: t for t in struct.main_tables for p in t.phys_table_nos}
        assert by_phys[13].statement_type == "资产负债表"
        assert by_phys[14].statement_type == "资产负债表"
        assert by_phys[15].statement_type == "利润表"
