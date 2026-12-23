"""PDF Phase E3 tests: pure-semantic L2 multi-table disambiguation, IFRS 17, unit safety, and mutation tests."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from audit_v2.adapters.pdf_reader import PdfAdapter
from audit_v2.checks.l2_main_to_note import _collect_node_and_descendants, run_l2_checks
from audit_v2.models.checks import CheckStatus
from audit_v2.pipeline import run_audit_v2
from audit_v2.structure.outline import build_structure
from audit_v2.structure.table_parser import _detect_table_currency_unit

PDF_DIR = Path(__file__).resolve().parents[2] / "年报" / "pdf"


def _pdf(name: str) -> Path:
    path = PDF_DIR / name
    assert path.exists(), f"Missing benchmark PDF: {path}"
    return path


def _l2_map(result) -> dict[tuple[str, str, str], object]:
    out = {}
    for c in result.checks:
        if c.level == "L2":
            key = (c.metadata.get("note_path", ""), c.title, c.period)
            if key not in out or c.scope == "合并":
                out[key] = c
    return out


def test_table_currency_unit_rejects_prose_and_broken_fragments() -> None:
    # Narrative prose with concrete amounts must NOT override default table unit.
    assert _detect_table_currency_unit(
        "财务报表附注",
        ("31日：人民币14百万元）。管理层认为本集团有权合法占用上述建筑物。", "33 租赁"),
    ) == ("", "")
    # Broken line-wrapped unit fragment must NOT override default table unit.
    assert _detect_table_currency_unit(
        "财务报表附注",
        ("于2025年12月31日，货币资金为人民币1,566百", "万元）。", "10 其他应收款"),
    ) == ("", "")
    # Explicit standalone unit declarations MUST still be respected.
    assert _detect_table_currency_unit(
        "财务报表附注",
        ("10 其他应收款", "（除特别注明外，金额单位为人民币万元）"),
    ) == ("人民币", "万元")
    assert _detect_table_currency_unit(
        "附注（单位：人民币千元）",
        ("10 其他应收款",),
    ) == ("人民币", "千元")


def test_chinalife_2025_l2_exceeds_85_and_resolves_10_23() -> None:
    res = run_audit_v2(_pdf("中国人寿：中国人寿2025年年度报告.pdf"))
    l2 = [c for c in res.checks if c.level == "L2"]
    assert not [c for c in l2 if c.reason == "note_node_not_found"]
    exact = [c for c in l2 if c.status == CheckStatus.EXACT_MATCH]
    ambig = [c for c in l2 if c.status == CheckStatus.AMBIGUOUS]
    assert len(exact) / len(l2) >= 0.85, f"ChinaLife 2025 L2 {len(exact)}/{len(l2)} < 85%"
    assert len(ambig) == 0, f"Unexpected ambiguous L2 checks: {[c.title for c in ambig]}"

    by_key = _l2_map(res)
    for note_path, label, period in [
        ("10.23", "分出再保险合同资产 ↔ 附注 10.23", "2025-12-31"),
        ("10.23", "分出再保险合同资产 ↔ 附注 10.23", "2024-12-31"),
        ("10.23", "保险合同负债 ↔ 附注 10.23", "2025-12-31"),
        ("10.23", "保险合同负债 ↔ 附注 10.23", "2024-12-31"),
        ("10.36", "承保财务损益 ↔ 附注 10.36", "2025年度"),
        ("10.29", "未分配利润 ↔ 附注 10.29", "2025-12-31"),
        ("10.46(2)", "加：期初现金及现金等价物余额 ↔ 附注 10.46(2)", "2025年度"),
        ("10.46(2)", "六、期末现金及现金等价物余额 ↔ 附注 10.46(2)", "2025年度"),
        ("10.16", "递延所得税资产 ↔ 附注 10.16", "2025-12-31"),
        ("10.28", "一般风险准备 ↔ 附注 10.28", "2025-12-31"),
    ]:
        chk = by_key[(note_path, label, period)]
        assert chk.status == CheckStatus.EXACT_MATCH, f"{label} ({period}): {chk.status} {chk.reason}"


@pytest.mark.parametrize(
    "filename,min_exact,required_matches,check_zero_missing",
    [
        (
            "中国平安：中国平安2025年年度报告.pdf",
            98,
            [
                ("8.5", "衍生金融资产 ↔ 附注 8.5", "2025-12-31"),
                ("8.5", "衍生金融负债 ↔ 附注 8.5", "2025-12-31"),
                ("8.7", "发放贷款及垫款 ↔ 附注 8.7", "2025-12-31"),
                ("8.13", "长期股权投资 ↔ 附注 8.13", "2025-12-31"),
                ("8.20", "递延所得税资产 ↔ 附注 8.20", "2025-12-31"),
                ("8.31", "保险合同负债 ↔ 附注 8.31", "2025-12-31"),
                ("8.42", "保险服务收入 ↔ 附注 8.42", "2025年度"),
                ("8.43", "银行业务利息收入 ↔ 附注 8.43", "2025年度"),
                ("8.43", "银行业务利息支出 ↔ 附注 8.43", "2025年度"),
                ("8.44", "非保险业务手续费及佣金收入 ↔ 附注 8.44", "2025年度"),
                ("8.44", "非保险业务手续费及佣金支出 ↔ 附注 8.44", "2025年度"),
                ("8.58", "其他综合收益 ↔ 附注 8.58", "2025-12-31"),
            ],
            True,
        ),
        (
            "中国太保：中国太保2025年年度报告.pdf",
            115,
            [
                ("6.2", "衍生金融资产 ↔ 附注 6.2", "2025-12-31"),
                ("6.2", "衍生金融负债 ↔ 附注 6.2", "2025-12-31"),
                ("6.13", "在建工程 ↔ 附注 6.13", "2025-12-31"),
                ("6.24", "保险合同负债 ↔ 附注 6.24", "2025-12-31"),
                ("6.25", "分出再保险合同资产 ↔ 附注 6.25", "2025-12-31"),
                ("6.39", "承保财务损失 ↔ 附注 6.39", "2025年度"),
                ("6.39", "减：分出再保险财务收益 ↔ 附注 6.39", "2025年度"),
                ("6.47", "减：所得税 ↔ 附注 6.47", "2025年度"),
            ],
            True,
        ),
        (
            "新华保险：新华保险2025年年度报告.pdf",
            101,
            [
                ("10", "其他应收款 ↔ 附注 10", "2025-12-31"),
                ("23", "无形资产 ↔ 附注 23", "2024-12-31"),
                ("24", "递延所得税资产 ↔ 附注 24", "2025-12-31"),
            ],
            True,
        ),
        (
            "中国财险：2025年度报告.pdf",
            56,
            [
                ("9", "信用减值（损失）╱转回 ↔ 附注 9", "2025年度"),
                ("12", "所得税费用 ↔ 附注 12", "2025年度"),
                ("25", "投资物业 ↔ 附注 25", "2025-12-31"),
                ("28", "递延所得税资产 ↔ 附注 28", "2025-12-31"),
            ],
            True,
        ),
        (
            "中国再保险：二O二五年年度报告.pdf",
            60,
            [
                ("10", "承保财务损失 ↔ 附注 10", "2025年度"),
                ("10", "分出再保险财务收益 ↔ 附注 10", "2025年度"),
                ("33", "租赁负债 ↔ 附注 33", "2025-12-31"),
            ],
            True,
        ),
    ],
)
def test_cross_insurer_l2_improvements(
    filename: str,
    min_exact: int,
    required_matches: list[tuple[str, str, str]],
    check_zero_missing: bool,
) -> None:
    res = run_audit_v2(_pdf(filename))
    l2 = [c for c in res.checks if c.level == "L2"]
    exact = [c for c in l2 if c.status == CheckStatus.EXACT_MATCH]
    if check_zero_missing:
        missing = [c for c in l2 if c.reason == "note_node_not_found"]
        assert len(missing) == 0, f"{filename}: note_node_not_found={[c.title for c in missing]}"
    assert len(exact) >= min_exact, f"{filename}: L2 exact {len(exact)} < {min_exact}"
    by_key = _l2_map(res)
    for note_path, label, period in required_matches:
        chk = by_key[(note_path, label, period)]
        assert chk.status == CheckStatus.EXACT_MATCH, f"{filename} {label} ({period}): {chk.status} {chk.reason}"


def test_chinalife_10_23_gmm_and_paa_mutation_detection() -> None:
    # Mutating EITHER the GMM sub-table (4 amount cols) OR the PAA sub-table (5 amount cols) must trigger MISMATCH.
    row_kw = "2025年12月31日的保险合同负债"
    for n_amt_cols, kind_lbl in [(4, "GMM"), (5, "PAA")]:
        st = build_structure(PdfAdapter().parse(_pdf("中国人寿：中国人寿2025年年度报告.pdf")))
        _, tbls, _ = _collect_node_and_descendants(st, "10.23")
        candidates = [
            t for t in tbls
            if len(t.amount_columns) == n_amt_cols
            and any(row_kw in r.label for r in t.rows)
            and any(c.is_total_col for c in t.amount_columns)
        ]
        # Prefer the first matching table (liabilities rollforward) with a non-null closing balance.
        tbl = next(t for t in candidates if any(row_kw in r.label and r.values.get(next(c.col_idx for c in t.amount_columns if c.is_total_col)) is not None for r in t.rows))
        tot_col = next(c for c in tbl.amount_columns if c.is_total_col)
        row = next(r for r in tbl.rows if row_kw in r.label)
        assert row.values[tot_col.col_idx] is not None
        row.values[tot_col.col_idx] = row.values[tot_col.col_idx] + Decimal("100")

        checks = run_l2_checks(st, tolerance=Decimal("1"))
        hit = [c for c in checks if c.metadata.get("note_path") == "10.23" and c.title == "保险合同负债 ↔ 附注 10.23" and c.period == "2025-12-31"]
        assert len(hit) == 1
        assert hit[0].status == CheckStatus.MISMATCH, f"Mutation on {kind_lbl} ({tbl.table_id}) was not caught: {hit[0].status}"


def test_pingan_disambiguated_notes_mutation_detection() -> None:
    for note_path, title, col_kw, row_kw in [
        ("8.7", "发放贷款及垫款 ↔ 附注 8.7", "2025年12月31日", "发放贷款及垫款账面价值"),
        ("8.5", "衍生金融资产 ↔ 附注 8.5", "公允价值", "合计"),
    ]:
        st = build_structure(PdfAdapter().parse(_pdf("中国平安：中国平安2025年年度报告.pdf")))
        checks_ok = run_l2_checks(st, tolerance=Decimal("1"))
        target = next(c for c in checks_ok if c.metadata.get("note_path") == note_path and c.title == title and c.period == "2025-12-31")
        assert target.status == CheckStatus.EXACT_MATCH
        tid = target.metadata["note_table_id"]
        _, tbls, _ = _collect_node_and_descendants(st, note_path)
        tbl = next(t for t in tbls if t.table_id == tid)
        ev = target.evidence[1]
        row = next(r for r in tbl.rows if r.phys_row_idx == ev.row_idx and row_kw in r.label)
        assert col_kw in next(c.leaf_header for c in tbl.amount_columns if c.col_idx == ev.col_idx)
        row.values[ev.col_idx] = row.values[ev.col_idx] + Decimal("50")

        checks_mut = run_l2_checks(st, tolerance=Decimal("1"))
        hit = [c for c in checks_mut if c.metadata.get("note_path") == note_path and c.title == title and c.period == "2025-12-31"]
        assert len(hit) == 1
        assert hit[0].status == CheckStatus.MISMATCH, f"Mutation on {note_path} was not caught: {hit[0].status}"
