"""Phase F1 tests: HKEX Traditional Chinese lexicon, currency/unit, main statement classification & formal window."""
from __future__ import annotations

from pathlib import Path

from audit_v2.adapters.docx_reader import detect_currency_unit
from audit_v2.adapters.pdf_reader import PdfAdapter
from audit_v2.models.udm import ParagraphBlock
from audit_v2.pipeline import run_audit_v2
from audit_v2.structure.outline import _parse_note_heading, build_structure
from audit_v2.structure.text_utils import is_date_or_period_header, parse_period_info, to_simplified

AIA_2025_PDF = Path("年报/pdf/友邦保险：截至2025年12月31日止年度全年业绩.pdf")
TAIPING_2025_PDF = Path("年报/pdf/中国太平：2025年年报.pdf")


def test_traditional_to_simplified_hk_chars() -> None:
    assert to_simplified("精算技術與潛在訴訟") == "精算技术与潜在诉讼"
    assert to_simplified("暫時性差異課稅彌補") == "暂时性差异课税弥补"
    assert to_simplified("貶值虧損及匯率波動影響") == "贬值亏损及汇率波动影响"
    assert to_simplified("賬面值鑑別及慣例") == "账面值鉴别及惯例"
    assert to_simplified("資產負債表總額") == "资产负债表总额"


def test_detect_currency_unit_hk_formats() -> None:
    assert detect_currency_unit("百萬美元") == ("美元", "百万元")
    assert detect_currency_unit("百万港元，除另有说明外") == ("港元", "百万元")
    assert detect_currency_unit("(Expressed in Hong Kong dollars)") == ("港元", "")
    assert detect_currency_unit("2025 $’000 千元") == ("", "千元")
    assert detect_currency_unit("2024 HK$'000 千元") == ("港元", "千元")


def test_period_info_with_currency_unit_suffix() -> None:
    assert is_date_or_period_header("2025 $’000 千元")
    assert is_date_or_period_header("2024 HK$'000 千元")
    p_is = parse_period_info("2025 $’000 千元", statement_type="利润表")
    assert p_is.year == 2025 and p_is.kind == "duration"
    p_bs = parse_period_info("2024 $’000 千元", statement_type="资产负债表")
    assert p_bs.year == 2024 and p_bs.kind == "point" and p_bs.balance_edge == "closing"


def test_parse_note_heading_rejects_hk_noise() -> None:
    def _p(txt: str) -> ParagraphBlock:
        return ParagraphBlock(block_idx=0, section_idx=0, text=txt, raw_text=txt, bold=True)

    for bad in (
        "31 December 2025 于2025年12月31日",
        "100.00% 100.00% 100.00%",
        "0.64% to HIBOR plus 1.00%",
        "351.03亿美元的远期合约",
        "67.08亿美元的债务证券",
        "(1) (2)",
        "(1) (3)(4)",
        "(i) 71.01亿美元次级证券",
        "0 零元调整",
    ):
        assert _parse_note_heading(_p(bad)) is None, f"Should reject bogus heading: {bad!r}"


def test_aia_2025_formal_window_units_and_main_statements() -> None:
    res = run_audit_v2(AIA_2025_PDF)
    summary = res.structure_summary
    assert summary["default_currency"] == "美元"
    assert summary["default_unit"] == "百万元"

    details = summary["main_tables_detail"]
    types = {m["statement_type"] for m in details}
    assert {"利润表", "全面收益表", "资产负债表", "股东权益变动表", "现金流量表"}.issubset(types)
    assert len(details) == 6
    for m in details:
        assert "•" not in m["title"]
        assert "集团当地资本总和法" not in m["title"]
        assert "股本价格变动" not in m["title"]
        assert m["currency"] == "美元"
        assert m["unit"] == "百万元"
        if m["statement_type"] != "股东权益变动表":
            assert m["years"] == ["2025", "2024"]

    st = build_structure(PdfAdapter().parse(AIA_2025_PDF))
    assert "351" not in st.note_index
    assert "67" not in st.note_index


def test_taiping_2025_main_classification_years_units_and_outline() -> None:
    res = run_audit_v2(TAIPING_2025_PDF)
    summary = res.structure_summary
    assert summary["default_currency"] == "港元"
    assert summary["default_unit"] == "千元"

    details = summary["main_tables_detail"]
    types = {m["statement_type"] for m in details}
    assert {"利润表", "全面收益表", "资产负债表", "股东权益变动表", "现金流量表"}.issubset(types)
    for m in details:
        assert m["currency"] == "港元"
        assert m["unit"] == "千元"
        if "现金流量表" in m["title"]:
            assert m["statement_type"] == "现金流量表"
        if m["statement_type"] != "股东权益变动表":
            assert m["years"] == ["2025", "2024"]

    st = build_structure(PdfAdapter().parse(TAIPING_2025_PDF))
    assert "0" not in st.note_index
    assert "100" not in st.note_index
    # Real Note 31 ("已抵押及受限制银行存款") may be present after F2; only fake date nodes are forbidden.
    for n31 in st.note_index.get("31", []):
        assert "december" not in n31.title.lower()
