"""Phase E2 tests: PDF colored header fill bars, note outline completeness, foreign-currency tables & scope fixes."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from audit_v2.adapters.pdf_reader import read_pdf
from audit_v2.pipeline import run_audit_v2
from audit_v2.structure.outline import build_structure
from audit_v2.structure.text_utils import detect_scope

PDF_DIR = Path(__file__).resolve().parents[2] / "年报" / "pdf"


def test_detect_scope_no_false_parent_on_account_names() -> None:
    """Account/note titles mentioning '银行' or '公司' must not be falsely tagged as 母公司."""
    assert detect_scope("银行同业及其他金融机构存放款项") == "unknown"
    assert detect_scope("银行业务利息净收入") == "unknown"
    assert detect_scope("非银行业务利息收入") == "unknown"
    assert detect_scope("于联营公司和合营公司的投资") == "unknown"
    assert detect_scope("子公司权益") == "unknown"
    assert detect_scope("保险公司") == "unknown"

    # Legitimate single-entity / dual-entity titles keep exact expected classification.
    assert detect_scope("公司资产负债表") == "母公司"
    assert detect_scope("公司财务报表主要项目附注") == "母公司"
    assert detect_scope("公司") == "母公司"
    assert detect_scope("本公司") == "母公司"
    assert detect_scope("母公司") == "母公司"
    assert detect_scope("本行") == "母公司"
    assert detect_scope("银行资产负债表") == "母公司"
    assert detect_scope("合并及公司资产负债表") == "unknown"


def test_cpic_2025_outline_and_foreign_currency_tables() -> None:
    """CPIC 2025: 6.28+ outline restored (note_node_not_found drops >= 70% from 57), 6.1/8.1/6.11/6.12 exact_match."""
    path = PDF_DIR / "中国太保：中国太保2025年年度报告.pdf"
    doc = read_pdf(path)
    structure = build_structure(doc)
    for expected_key in ("6.28", "6.29", "6.33", "6.48"):
        assert expected_key in structure.note_index, f"missing note node {expected_key}"

    res = run_audit_v2(path)
    l2 = [c for c in res.checks if c.level == "L2"]
    not_found = [c for c in l2 if c.reason == "note_node_not_found"]
    assert len(not_found) <= 15, f"expected <= 15 note_node_not_found, got {len(not_found)}"

    for note_path, label_kw in (
        ("6.1", "货币资金"),
        ("8.1", "货币资金"),
        ("6.11", "投资性房地产"),
        ("6.12", "固定资产"),
        ("6.28", "资本公积"),
        ("6.33", "保险服务收入"),
    ):
        matches = [
            c for c in l2
            if c.metadata.get("note_path") == note_path
            and label_kw in c.title
            and c.status == "exact_match"
        ]
        assert matches, f"expected exact_match for CPIC {note_path} ({label_kw})"


def test_picc_2025_colored_header_fill_tables() -> None:
    """PICC 2025: colored fill-bar tables segmented (note_has_no_tables <= 6), L1 stays 118/118."""
    path = PDF_DIR / "中国财险：2025年度报告.pdf"
    res = run_audit_v2(path)

    l1 = [c for c in res.checks if c.level == "L1"]
    l1_bad = [c for c in l1 if c.status != "exact_match"]
    assert len(l1) == 118 and not l1_bad, f"PICC L1 regressed: {len(l1) - len(l1_bad)}/{len(l1)}"

    l2 = [c for c in res.checks if c.level == "L2"]
    no_tables = [c for c in l2 if c.reason == "note_has_no_tables"]
    assert len(no_tables) <= 6, f"expected <= 6 note_has_no_tables, got {len(no_tables)}"

    for note_path, label_kw in (("5", "保险服务收入"), ("17", "现金及现金等价物")):
        matches = [
            c for c in l2
            if c.metadata.get("note_path") == note_path
            and label_kw in c.title
            and c.status == "exact_match"
        ]
        assert matches, f"expected exact_match for PICC note {note_path} ({label_kw})"


def test_nci_2025_note8_and_note46_restored() -> None:
    """NCI 2025: Note 8 & 56(1) foreign-currency tables match; Note 46 restored with 0 note_node_not_found."""
    path = PDF_DIR / "新华保险：新华保险2025年年度报告.pdf"
    doc = read_pdf(path)
    structure = build_structure(doc)
    assert "46" in structure.note_index

    res = run_audit_v2(path)
    l2 = [c for c in res.checks if c.level == "L2"]
    not_found = [c for c in l2 if c.reason == "note_node_not_found"]
    assert len(not_found) == 0, f"expected 0 note_node_not_found, got {Counter(c.title for c in not_found)}"

    for note_path, label_kw in (("8", "货币资金"), ("56(1)", "货币资金"), ("46", "税金及附加"), ("46", "业务及管理费")):
        matches = [
            c for c in l2
            if c.metadata.get("note_path") == note_path
            and label_kw in c.title
            and c.status == "exact_match"
        ]
        assert matches, f"expected exact_match for NCI note {note_path} ({label_kw})"


def test_pingan_2025_scope_and_thumb_tab_fixes() -> None:
    """Ping An 2025: 8.2/8.24/8.25 (both years)/8.43 net exact_match; L1 stays 48/48."""
    path = PDF_DIR / "中国平安：中国平安2025年年度报告.pdf"
    res = run_audit_v2(path)

    l1 = [c for c in res.checks if c.level == "L1"]
    l1_bad = [c for c in l1 if c.status != "exact_match"]
    assert len(l1) == 48 and not l1_bad, f"Ping An L1 regressed: {len(l1) - len(l1_bad)}/{len(l1)}"

    l2 = [c for c in res.checks if c.level == "L2"]
    for note_path, label_kw, min_hits in (
        ("8.2", "结算备付金", 2),
        ("8.24", "银行同业及其他金融机构存放款项", 2),
        ("8.25", "拆入资金", 2),
        ("8.43", "银行业务利息净收入", 2),
    ):
        matches = [
            c for c in l2
            if c.metadata.get("note_path") == note_path
            and label_kw in c.title
            and c.status == "exact_match"
        ]
        assert len(matches) >= min_hits, f"expected >= {min_hits} exact_match for Ping An {note_path} ({label_kw}), got {len(matches)}"


def test_chinare_2025_note37_restored() -> None:
    """ChinaRe 2025: Note 37 restored with 0 note_node_not_found; L1 stays 114/114."""
    path = PDF_DIR / "中国再保险：二O二五年年度报告.pdf"
    doc = read_pdf(path)
    structure = build_structure(doc)
    assert "37" in structure.note_index

    res = run_audit_v2(path)
    l1 = [c for c in res.checks if c.level == "L1"]
    l1_bad = [c for c in l1 if c.status != "exact_match"]
    assert len(l1) == 114 and not l1_bad, f"ChinaRe L1 regressed: {len(l1) - len(l1_bad)}/{len(l1)}"

    l2 = [c for c in res.checks if c.level == "L2"]
    not_found = [c for c in l2 if c.reason == "note_node_not_found"]
    assert len(not_found) == 0, f"expected 0 note_node_not_found, got {len(not_found)}"
    matches = [
        c for c in l2
        if c.metadata.get("note_path") == "37"
        and "其他资产" in c.title
        and c.status == "exact_match"
    ]
    assert len(matches) >= 2
