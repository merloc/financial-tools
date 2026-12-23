"""Phase F3 tests: unlabeled rule subtotals, HKEX L1/L2/L3 accuracy, and mutation detection."""
from __future__ import annotations

import copy
from decimal import Decimal
from pathlib import Path

import pytest

from audit_v2.adapters import PdfAdapter
from audit_v2.checks import run_l1_checks, run_l2_checks, run_l3_checks
from audit_v2.checks.l2_main_to_note import _is_reins_text
from audit_v2.checks.l3_note_tables import _NON_ADDITIVE_TOTAL_RE, _check_horizontal_totals
from audit_v2.models.checks import CheckStatus
from audit_v2.models.structure import (
    ColumnRole,
    LogicalTable,
    PeriodInfo,
    TableArchetype,
    TableColumn,
    TableRow,
)
from audit_v2.structure.outline import build_structure
from audit_v2.structure.table_parser import _apply_unlabeled_rule_subtotals
from audit_v2.structure.text_utils import parse_period_info

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PDF_DIR = _REPO_ROOT / "年报" / "pdf"
_AIA_PDF = next(_PDF_DIR.glob("*友邦*.pdf"), None) if _PDF_DIR.exists() else None
_TP_PDF = next(_PDF_DIR.glob("*太平*.pdf"), None) if _PDF_DIR.exists() else None

_PASS_STATUSES = {CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH}


def _row(
    idx: int,
    label: str,
    vals: dict[int, str],
    *,
    is_section: bool = False,
    top: bool = False,
    bottom: bool = False,
    double_bottom: bool = False,
) -> TableRow:
    return TableRow(
        row_idx=idx,
        phys_table_no=1,
        phys_row_idx=idx,
        label=label,
        raw_label=label,
        values={k: Decimal(v) for k, v in vals.items()},
        raw_cells={k: v for k, v in vals.items()},
        is_section_header=is_section,
        has_top_border=top,
        has_bottom_border=bottom,
        is_double_bottom=double_bottom,
    )


def test_unlabeled_rule_subtotals_vs_totals_and_non_rule_rows() -> None:
    rows = [
        _row(0, "资产", {}, is_section=True),
        _row(1, "现金", {1: "100"}),
        _row(2, "存款", {1: "200"}),
        _row(3, "", {1: "300"}, top=True),  # mid-section rule -> 小计
        _row(4, "应收款", {1: "50"}),
        _row(5, "", {1: "350"}, top=True, double_bottom=True),  # double rule -> 合计
        _row(6, "负债", {}, is_section=True),
        _row(7, "应付账款", {1: "120"}),
        _row(8, "其他负债", {1: "80"}),
        _row(9, "", {1: "200"}),  # no border rule -> must stay unmarked
    ]
    _apply_unlabeled_rule_subtotals(rows)
    assert rows[3].is_subtotal is True and rows[3].is_total is False and rows[3].label == "小计"
    assert rows[5].is_total is True and rows[5].is_subtotal is False and rows[5].label == "合计"
    assert rows[9].is_total is False and rows[9].is_subtotal is False and rows[9].label == ""


def test_parse_period_info_trailing_year_bilingual_duration() -> None:
    p = parse_period_info("Year ended 31 December 截至12月31日止年度 2024 $’000 千元")
    assert p.kind == "duration"
    assert p.year == 2024
    assert p.label == "2024年度"
    assert p.start_date == "2024-01-01"
    assert p.end_date == "2024-12-31"


def test_non_additive_total_regex_keeps_variance_lines() -> None:
    assert _NON_ADDITIVE_TOTAL_RE.search("汇率变动的影响") is None
    assert _NON_ADDITIVE_TOTAL_RE.search("利率及其他财务假设变动的影响") is None
    assert _NON_ADDITIVE_TOTAL_RE.search("税率及法例变更") is None
    assert _NON_ADDITIVE_TOTAL_RE.search("加权平均净资产收益率") is not None
    assert _NON_ADDITIVE_TOTAL_RE.search("基本每股收益") is not None


def test_horizontal_totals_facing_spread_and_csm_subtotal() -> None:
    # Case 1: Unlabeled facing-spread right-hand page with two subtotals and grand total.
    spread_tbl = LogicalTable(
        table_id="SP1",
        region="note",
        statement_type="附注",
        title="保险和再保险合同",
        archetype=TableArchetype.T3_MATRIX_2D,
        columns=[
            TableColumn(0, ColumnRole.LABEL, ()),
            TableColumn(1, ColumnRole.AMOUNT, ("Subtotal 小计",), is_subtotal_col=True),
            TableColumn(2, ColumnRole.AMOUNT, ("LRC", "Excl"), group_key=("LRC",)),
            TableColumn(3, ColumnRole.AMOUNT, ("LRC", "Loss"), group_key=("LRC",)),
            TableColumn(4, ColumnRole.AMOUNT, ("Subtotal 小计",), is_subtotal_col=True),
            TableColumn(5, ColumnRole.AMOUNT, ("Total 合计",), is_total_col=True),
        ],
        rows=[
            TableRow(
                row_idx=0,
                phys_table_no=1,
                phys_row_idx=0,
                label="",
                raw_label="",
                values={1: Decimal("1000"), 2: Decimal("120"), 3: Decimal("30"), 4: Decimal("150"), 5: Decimal("1150")},
                raw_cells={1: "1,000", 2: "120", 3: "30", 4: "150", 5: "1,150"},
            )
        ],
    )
    spread_checks = _check_horizontal_totals(spread_tbl, Decimal("1"))
    # First subtotal (col 1) skipped on unlabeled right spread; col 4 = col 2+3 and col 5 = col 1+4 checked.
    assert len(spread_checks) == 2
    assert all(c.status == CheckStatus.EXACT_MATCH for c in spread_checks)

    # Case 2: IFRS 17 CSM transition-method subtotal inside flat root group ().
    csm_tbl = LogicalTable(
        table_id="CSM1",
        region="note",
        statement_type="附注",
        title="保险和再保险合同",
        archetype=TableArchetype.T2_ROLLFORWARD,
        columns=[
            TableColumn(0, ColumnRole.LABEL, ()),
            TableColumn(1, ColumnRole.AMOUNT, ("未来现金流量 现值的估计",)),
            TableColumn(2, ColumnRole.AMOUNT, ("非金融风险 调整",)),
            TableColumn(3, ColumnRole.AMOUNT, ("公允价值法 的保险合同",)),
            TableColumn(4, ColumnRole.AMOUNT, ("修正追溯调整法 的保险合同",)),
            TableColumn(5, ColumnRole.AMOUNT, ("其他 保险合同",)),
            TableColumn(6, ColumnRole.AMOUNT, ("Subtotal 小计",), is_subtotal_col=True),
            TableColumn(7, ColumnRole.AMOUNT, ("Total 合计",), is_total_col=True),
        ],
        rows=[
            TableRow(
                row_idx=0,
                phys_table_no=1,
                phys_row_idx=0,
                label="于1月1日的保险合同负债",
                raw_label="于1月1日的保险合同负债",
                values={
                    1: Decimal("500"),
                    2: Decimal("50"),
                    3: Decimal("10"),
                    4: Decimal("20"),
                    5: Decimal("30"),
                    6: Decimal("60"),
                    7: Decimal("610"),
                },
                raw_cells={1: "500", 2: "50", 3: "10", 4: "20", 5: "30", 6: "60", 7: "610"},
            )
        ],
    )
    csm_checks = _check_horizontal_totals(csm_tbl, Decimal("1"))
    assert len(csm_checks) == 2
    assert all(c.status == CheckStatus.EXACT_MATCH for c in csm_checks)


def test_is_reins_text_distinguishes_direct_vs_reinsurance() -> None:
    assert _is_reins_text("再保险合约资产") is True
    assert _is_reins_text("再保合同负债") is True
    assert _is_reins_text("所持再保险合约的财务收入净额") is True
    assert _is_reins_text("Reinsurance contracts held") is True
    assert _is_reins_text("保险合约资产") is False
    assert _is_reins_text("保险合同负债") is False


def _assert_doc_thresholds_and_mutations(
    pdf_path: Path,
    *,
    l1_min: float,
    l2_min: float,
    l3_min: float,
) -> None:
    doc = PdfAdapter().parse(str(pdf_path))
    st = build_structure(doc)

    stmt_types = {t.statement_type for t in st.main_tables}
    assert {"资产负债表", "利润表", "全面收益表", "股东权益变动表", "现金流量表"}.issubset(stmt_types)

    l1 = run_l1_checks(st)
    l2 = run_l2_checks(st)
    l3 = run_l3_checks(st)

    l1_pass = sum(1 for c in l1 if c.status in _PASS_STATUSES)
    l2_pass = sum(1 for c in l2 if c.status in _PASS_STATUSES)
    l3_pass = sum(1 for c in l3 if c.status in _PASS_STATUSES)
    assert l1 and l1_pass / len(l1) >= l1_min, f"L1 {l1_pass}/{len(l1)}"
    assert l2 and l2_pass / len(l2) >= l2_min, f"L2 {l2_pass}/{len(l2)}"
    assert l3 and l3_pass / len(l3) >= l3_min, f"L3 {l3_pass}/{len(l3)}"

    # Zero fake note references: every L2 check must come from a real NOTE_REF cell.
    for chk in l2:
        raw_ref = str(chk.metadata.get("raw_ref", "")).strip()
        assert raw_ref, f"L2 check missing raw_ref: {chk.title}"

    # Mutation tests: tamper 1 L1 cell, 1 L2 main cell, and 1 L3 note cell by +1000.
    l1_target = next(c for c in l1 if c.status == CheckStatus.EXACT_MATCH and c.evidence)
    st_l1 = copy.deepcopy(st)
    ev1 = l1_target.evidence[0]
    mt1 = next(t for t in st_l1.main_tables if any(r.phys_table_no == ev1.table_no and r.phys_row_idx == ev1.row_idx for r in t.rows))
    mr1 = next(r for r in mt1.rows if r.phys_table_no == ev1.table_no and r.phys_row_idx == ev1.row_idx)
    mr1.values[ev1.col_idx] = (mr1.values[ev1.col_idx] or Decimal("0")) + Decimal("1000")
    l1_mut = {c.check_id: c for c in run_l1_checks(st_l1)}
    assert l1_mut[l1_target.check_id].status == CheckStatus.MISMATCH

    l2_target = next(
        c for c in l2
        if c.status == CheckStatus.EXACT_MATCH and c.evidence and not c.metadata.get("composite_mode")
    )
    st_l2 = copy.deepcopy(st)
    ev2 = next(e for e in l2_target.evidence if e.role == "main")
    mt2 = next(t for t in st_l2.main_tables if any(r.phys_table_no == ev2.table_no and r.phys_row_idx == ev2.row_idx for r in t.rows))
    mr2 = next(r for r in mt2.rows if r.phys_table_no == ev2.table_no and r.phys_row_idx == ev2.row_idx)
    mr2.values[ev2.col_idx] = (mr2.values[ev2.col_idx] or Decimal("0")) + Decimal("1000")
    l2_mut = {c.check_id: c for c in run_l2_checks(st_l2)}
    assert l2_mut[l2_target.check_id].status == CheckStatus.MISMATCH

    l3_target = next(c for c in l3 if c.status == CheckStatus.EXACT_MATCH and c.evidence)
    st_l3 = copy.deepcopy(st)
    ev3 = l3_target.evidence[0]
    nt3 = next(t for t in st_l3.note_tables if any(r.phys_table_no == ev3.table_no and r.phys_row_idx == ev3.row_idx for r in t.rows))
    nr3 = next(r for r in nt3.rows if r.phys_table_no == ev3.table_no and r.phys_row_idx == ev3.row_idx)
    nr3.values[ev3.col_idx] = (nr3.values[ev3.col_idx] or Decimal("0")) + Decimal("1000")
    l3_mut = {c.check_id: c for c in run_l3_checks(st_l3)}
    assert l3_mut[l3_target.check_id].status == CheckStatus.MISMATCH


@pytest.mark.skipif(_AIA_PDF is None, reason="AIA 2025 PDF sample not present")
def test_aia_2025_phase_f3_thresholds_and_mutations() -> None:
    assert _AIA_PDF is not None
    _assert_doc_thresholds_and_mutations(_AIA_PDF, l1_min=0.95, l2_min=0.70, l3_min=0.90)


@pytest.mark.skipif(_TP_PDF is None, reason="Taiping 2025 PDF sample not present")
def test_taiping_2025_phase_f3_thresholds_and_mutations() -> None:
    assert _TP_PDF is not None
    _assert_doc_thresholds_and_mutations(_TP_PDF, l1_min=0.90, l2_min=0.65, l3_min=0.88)
