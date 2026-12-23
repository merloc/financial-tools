"""Phase F2 tests: bilingual HKEX annual report parsing & note table segmentation."""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from audit_v2.adapters import PdfAdapter
from audit_v2.checks import run_l1_checks, run_l2_checks, run_l3_checks
from audit_v2.models.structure import ColumnRole
from audit_v2.models.udm import CellStyle, GridCell, ParagraphBlock, RawTable
from audit_v2.structure.outline import _parse_note_heading, build_structure
from audit_v2.structure.table_parser import _is_note_ref_header, parse_raw_table

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TP_PDF = next((_REPO_ROOT / "年报" / "pdf").glob("*太平*.pdf"))
_AIA_PDF = next((_REPO_ROOT / "年报" / "pdf").glob("*友邦*.pdf"))


def _make_grid(data: list[list[str]]) -> list[list[GridCell]]:
    grid: list[list[GridCell]] = []
    for ri, row in enumerate(data):
        grid.append([
            GridCell(
                row=ri,
                col=ci,
                orig_row=ri,
                orig_col=ci,
                rowspan=1,
                colspan=1,
                text=txt,
                lines=(txt,) if txt else (),
                style=CellStyle(),
            )
            for ci, txt in enumerate(row)
        ])
    return grid


def test_bilingual_note_ref_header_whitelist_and_col0_guard() -> None:
    assert _is_note_ref_header("Notes 附注") == (True, "")
    assert _is_note_ref_header("Note 附注") == (True, "")
    assert _is_note_ref_header("附注 Notes") == (True, "")
    assert _is_note_ref_header("Note No. 附注") == (True, "")
    assert _is_note_ref_header("附注五 Notes") == (True, "五")
    assert _is_note_ref_header("Notes on revenue")[0] is False
    assert _is_note_ref_header("项目")[0] is False

    # Guard: col 0 containing narrative Chinese labels must NOT be misclassified as NOTE_REF.
    raw = RawTable(
        table_no=1,
        section_idx=0,
        active_header="附注",
        preceding_heading="测试表",
        rows=3,
        cols=3,
        grid=_make_grid([
            ["附注", "2025", "2024"],
            ["保险合同负债变动明细项目", "1,000", "900"],
            ["其他相关披露项目名称", "2,000", "1,800"],
        ]),
    )
    lt = parse_raw_table(raw, table_id="T1", region="note", statement_type="附注", title="测试表")
    assert lt.columns[0].role == ColumnRole.LABEL
    assert not lt.note_ref_columns


def test_bilingual_side_by_side_label_merge_and_wrapping() -> None:
    raw = RawTable(
        table_no=1,
        section_idx=0,
        active_header="综合损益表",
        preceding_heading="综合损益表",
        rows=6,
        cols=5,
        grid=_make_grid([
            ["", "", "Notes 附注", "2025 $’000 千元", "2024 $’000 千元"],
            ["Insurance revenue", "保险服务收入", "4", "112,267,068", "111,267,759"],
            ["Net expenses from reinsurance", "持有的再保合同净费用", "", "", ""],
            ["contracts held", "", "", "(1,437,069)", "(2,811,029)"],
            ["Interests in associates and", "于联营公司及合营公司的权益", "", "", ""],
            ["joint ventures", "", "23", "12,480,116", "28,918,673"],
        ]),
    )
    lt = parse_raw_table(raw, table_id="M001", region="main", statement_type="利润表", title="综合损益表")
    assert [c.col_idx for c in lt.note_ref_columns] == [2]
    assert lt.columns[0].role == ColumnRole.LABEL
    assert lt.columns[1].role == ColumnRole.LABEL
    assert [r.label for r in lt.rows] == [
        "保险服务收入",
        "持有的再保合同净费用",
        "于联营公司及合营公司的权益",
    ]
    assert lt.rows[0].note_ref_raw == "4"
    assert lt.rows[2].note_ref_raw == "23"
    assert "Net expenses from reinsurance contracts held" in lt.rows[1].raw_label
    assert "joint ventures" in lt.rows[2].raw_label


def test_bilingual_inline_note_heading_parsing() -> None:
    p_en = ParagraphBlock(
        block_idx=0,
        section_idx=0,
        text="4 INSURANCE REVENUE 4 保險服務收入",
        raw_text="4 INSURANCE REVENUE 4 保險服務收入",
    )
    assert _parse_note_heading(p_en) == (2, "4", "保险服务收入 (INSURANCE REVENUE)", "4")

    p_zh = ParagraphBlock(
        block_idx=1,
        section_idx=0,
        text="9 其他收益 9 OTHER INCOME (Continued)",
        raw_text="9 其他收益 9 OTHER INCOME (Continued)",
    )
    assert _parse_note_heading(p_zh) == (2, "9", "其他收益 (OTHER INCOME)", "9")

    p_long = ParagraphBlock(
        block_idx=2,
        section_idx=0,
        text="37 RECONCILIATION OF LIABILITIES ARISING 37 融資活動產生的負債對賬",
        raw_text="37 RECONCILIATION OF LIABILITIES ARISING 37 融資活動產生的負債對賬",
    )
    h_long = _parse_note_heading(p_long)
    assert h_long is not None and h_long[3] == "37" and "融资活动产生的负债对账" in h_long[2]

    # Reject pure numeric/symbol title like "2. 2".
    p_bad = ParagraphBlock(block_idx=3, section_idx=0, text="2. 2", raw_text="2. 2")
    assert _parse_note_heading(p_bad) is None


def test_taiping_2025_bilingual_notes_and_l2_activation() -> None:
    doc = PdfAdapter().parse(_TP_PDF)
    s = build_structure(doc)
    l2 = run_l2_checks(s)

    # Explicit bilingual note-ref columns recognized with zero fake note refs.
    by_stmt = {t.statement_type: t for t in s.main_tables if t.note_ref_columns}
    assert {"利润表", "资产负债表", "现金流量表"}.issubset(by_stmt.keys())
    assert len(l2) > 0
    assert any(c.status == "exact_match" for c in l2)

    for t in s.main_tables:
        for r in t.rows:
            if r.note_ref_raw:
                assert re.match(
                    r"^\d{1,3}(?:[A-Z])?(?:\([a-z0-9]+\))?(?:[,/\s]+\d{1,3}(?:[A-Z])?(?:\([a-z0-9]+\))?)*$",
                    r.note_ref_raw,
                ), f"unexpected note ref {r.note_ref_raw!r} in {t.table_id}"

    # Complete Chinese labels on main statements (no orphaned English wrapped halves).
    m1_labels = {r.label for r in by_stmt["利润表"].rows}
    assert "保险服务收入" in m1_labels
    assert "持有的再保合同净费用" in m1_labels
    m3_labels = {r.label for r in by_stmt["资产负债表"].rows}
    assert "于联营公司及合营公司的权益" in m3_labels
    assert "contracts held" not in m1_labels
    assert "joint ventures" not in m3_labels

    # Note table count significantly increased; Note 4 & 28 restored; key notes present without fake '2'.
    assert len(s.note_tables) >= 100
    assert len(s.note_index["4"][0].tables) >= 2
    assert len(s.note_index["28"][0].tables) >= 10
    n4_totals = {
        v
        for t in s.note_index["4"][0].tables
        for r in t.rows
        if "保险服务收入合计" in r.label
        for v in r.values.values()
        if v is not None
    }
    assert Decimal("112267068") in n4_totals
    assert Decimal("111267759") in n4_totals

    for key in ("2", "4", "9", "31", "37", "38"):
        assert key in s.note_index and len(s.note_index[key]) == 1
    assert not any(re.fullmatch(r"[\d\W_]+", n.title.strip()) for n in s.nodes.values())


def test_aia_2025_note17_single_col_and_note10_split() -> None:
    doc = PdfAdapter().parse(_AIA_PDF)
    s = build_structure(doc)
    _ = run_l1_checks(s)
    l3 = run_l3_checks(s)
    assert len(l3) > 900

    # Note 17: single-column fair value rollforward table restored & separated from lease maturity table.
    n17_tables = s.note_index["17"][0].tables
    assert len(n17_tables) >= 2
    rf_tbl = next(t for t in n17_tables if len(t.amount_columns) == 1)
    rf_vals = {v for r in rf_tbl.rows for v in r.values.values() if v is not None}
    assert {Decimal("4504"), Decimal("4570"), Decimal("4508")}.issubset(rf_vals)

    lease_tbl = next(t for t in n17_tables if len(t.amount_columns) >= 2)
    lease_vals = {v for r in lease_tbl.rows for v in r.values.values() if v is not None}
    assert {Decimal("398"), Decimal("376")}.issubset(lease_vals)

    # Note 10: glued sub-tables split into 6 independent tables (p116: 2, p117: 4).
    n10_tables = s.note_index["10"][0].tables
    assert len(n10_tables) == 6
    totals_sets = [
        {v for r in t.rows if "总计" in r.label or "保险服务及其他开支" in r.label for v in r.values.values() if v is not None}
        for t in n10_tables
    ]
    assert {Decimal("34"), Decimal("32")} in [ts & {Decimal("34"), Decimal("32")} for ts in totals_sets]
    assert {Decimal("221"), Decimal("217")} in [ts & {Decimal("221"), Decimal("217")} for ts in totals_sets]
    assert {Decimal("710"), Decimal("615")} in [ts & {Decimal("710"), Decimal("615")} for ts in totals_sets]
    assert {Decimal("2451"), Decimal("2321")} in [ts & {Decimal("2451"), Decimal("2321")} for ts in totals_sets]
