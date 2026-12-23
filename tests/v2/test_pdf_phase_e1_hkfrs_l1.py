"""Phase E1 tests: HKEX IFRS/HKFRS Chinese L1 coverage and 90° rotated-content pages."""
from __future__ import annotations

import copy
from decimal import Decimal
from pathlib import Path

import pytest

from audit_v2.adapters.pdf_reader import read_pdf
from audit_v2.checks.l1_main_statements import run_l1_checks
from audit_v2.models.checks import CheckStatus
from audit_v2.structure.outline import build_structure
from audit_v2.structure.text_utils import to_simplified_chars

ROOT = Path(__file__).resolve().parents[2]
PICC_PDF = ROOT / "年报" / "pdf" / "中国财险：2025年度报告.pdf"
CHINARE_PDF = ROOT / "年报" / "pdf" / "中国再保险：二O二五年年度报告.pdf"


def test_trad_to_simp_hkfrs_terms():
    cases = {
        "保險服務業績": "保险服务业绩",
        "影響": "影响",
        "貨幣資金": "货币资金",
        "贖回": "赎回",
        "應佔": "应占",
        "大災": "大灾",
        "除稅前溢利": "除税前溢利",
        "權益變動表": "权益变动表",
        "現金流量表": "现金流量表",
        "綜合收益總額": "综合收益总额",
    }
    for src, expected in cases.items():
        assert to_simplified_chars(src) == expected


@pytest.fixture(scope="module")
def picc_structure():
    assert PICC_PDF.exists(), f"Missing benchmark PDF: {PICC_PDF}"
    return build_structure(read_pdf(PICC_PDF))


@pytest.fixture(scope="module")
def chinare_structure():
    assert CHINARE_PDF.exists(), f"Missing benchmark PDF: {CHINARE_PDF}"
    return build_structure(read_pdf(CHINARE_PDF))


def _assert_mutation_detected(structure, *, statement_type: str, row_label_substr: str, delta: Decimal, table_idx: int = 0):
    mut = copy.deepcopy(structure)
    targets = [t for t in mut.main_tables if t.statement_type == statement_type]
    assert len(targets) > table_idx, f"No main table {statement_type}[{table_idx}]"
    tbl = targets[table_idx]
    target_row = next(
        (r for r in tbl.rows if row_label_substr in r.label and not r.is_section_header and r.has_any_amount),
        None,
    )
    assert target_row is not None, f"Row {row_label_substr!r} not found in {statement_type}"
    col_idx = next(c.col_idx for c in tbl.amount_columns if target_row.values.get(c.col_idx) is not None)
    base_checks = {c.check_id: c for c in run_l1_checks(structure)}
    target_row.values[col_idx] = target_row.values[col_idx] + delta
    mut_checks = run_l1_checks(mut)
    new_mismatches = [
        c for c in mut_checks
        if c.status == CheckStatus.MISMATCH
        and base_checks.get(c.check_id) is not None
        and base_checks[c.check_id].status != CheckStatus.MISMATCH
    ]
    assert new_mismatches, f"Mutation +{delta} on {statement_type}/{row_label_substr} was not detected!"
    assert any(abs(abs(c.difference) - abs(delta)) == Decimal("0") for c in new_mismatches if c.difference is not None), (
        f"Expected diff magnitude {abs(delta)}, got {[c.difference for c in new_mismatches]}"
    )


def test_picc_hkfrs_all_statements_l1(picc_structure):
    stmt_types = {t.statement_type for t in picc_structure.main_tables}
    assert {"资产负债表", "利润表", "全面收益表", "股东权益变动表", "现金流量表"}.issubset(stmt_types)

    eq_tables = [t for t in picc_structure.main_tables if t.statement_type == "股东权益变动表"]
    assert len(eq_tables) == 2
    assert all(len(t.phys_table_nos) == 2 for t in eq_tables)

    checks = run_l1_checks(picc_structure)
    assert len(checks) >= 18
    passed = [c for c in checks if c.status in {CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH}]
    assert len(passed) / len(checks) >= 0.95

    # Zero mismatches on core statements.
    for stype in ("资产负债表", "利润表", "全面收益表", "现金流量表"):
        st_checks = [c for c in checks if c.statement_or_note.startswith(stype)]
        assert st_checks, f"No L1 checks for {stype}"
        assert all(c.status in {CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH} for c in st_checks), (
            f"Unexpected mismatch in {stype}: {[c for c in st_checks if c.status == CheckStatus.MISMATCH]}"
        )

    # Rotated equity tables must emit both horizontal and vertical rollforward checks.
    eq_cats = {c.category for c in checks if c.statement_or_note.startswith("股东权益变动表")}
    assert "权益表横向勾稽" in eq_cats
    assert "权益表纵向勾稽" in eq_cats


def test_picc_l1_mutations_detected(picc_structure):
    _assert_mutation_detected(picc_structure, statement_type="资产负债表", row_label_substr="定期存款", delta=Decimal("10"))
    _assert_mutation_detected(picc_structure, statement_type="利润表", row_label_substr="保险服务收入", delta=Decimal("7"))
    _assert_mutation_detected(picc_structure, statement_type="现金流量表", row_label_substr="已收的利息", delta=Decimal("5"))
    _assert_mutation_detected(picc_structure, statement_type="股东权益变动表", row_label_substr="净利润", delta=Decimal("3"), table_idx=0)


def test_chinare_hkfrs_all_statements_l1(chinare_structure):
    stmt_types = {t.statement_type for t in chinare_structure.main_tables}
    assert {"资产负债表", "利润表", "全面收益表", "股东权益变动表", "现金流量表"}.issubset(stmt_types)

    checks = run_l1_checks(chinare_structure)
    assert len(checks) >= 80
    passed = [c for c in checks if c.status in {CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH}]
    assert len(passed) / len(checks) >= 0.95

    bs_checks = [c for c in checks if c.statement_or_note.startswith("资产负债表")]
    assert any("资产总计 == 负债及股东权益总计" in c.title for c in bs_checks)
    assert all(c.status == CheckStatus.EXACT_MATCH for c in bs_checks)

    cf_checks = [c for c in checks if c.statement_or_note.startswith("现金流量表")]
    assert any("汇率影响" in c.title for c in cf_checks)
    assert all(c.status == CheckStatus.EXACT_MATCH for c in cf_checks)


def test_chinare_l1_mutations_detected(chinare_structure):
    _assert_mutation_detected(chinare_structure, statement_type="资产负债表", row_label_substr="货币资金", delta=Decimal("13"))
    _assert_mutation_detected(chinare_structure, statement_type="股东权益变动表", row_label_substr="本年净利润", delta=Decimal("11"), table_idx=0)
