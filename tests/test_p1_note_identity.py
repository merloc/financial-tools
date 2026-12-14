import unittest

from audit_core.contracts.document import DocumentPage
from audit_core.extractor.notes import (
    _heading,
    discover_note_heads,
    extract_note_tables,
    is_generic_note_title,
)


def _word(text, x0, y0, width=120, height=15):
    return {"text": text, "bbox": [x0, y0, x0 + width, y0 + height], "confidence": 0.94}


def _page(page_number, words, raw):
    return DocumentPage(
        page_number=page_number,
        width=1000,
        height=400,
        method="pdf-text",
        confidence=0.94,
        raw=raw,
        words=words,
        visual_table_evidence=[{"horizontal": 4, "vertical": 2}],
    )


class P1NoteIdentityTests(unittest.TestCase):
    def test_running_header_and_chapter_title_do_not_create_note_heads(self):
        page = _page(10, [
            _word("2025年度财务报表附注（续）", 230, 20, 320, 20),
            _word("十一、合并财务报表项目附注", 240, 55, 300, 18),
            _word("1.货币资金", 70, 95, 160, 18),
            _word("银行存款", 70, 145, 100),
            _word("1,000", 480, 145, 70),
            _word("900", 630, 145, 70),
            _word("库存现金", 70, 180, 100),
            _word("100", 480, 180, 70),
            _word("80", 630, 180, 70),
            _word("合计", 70, 215, 60),
            _word("1,100", 480, 215, 70),
            _word("980", 630, 215, 70),
            _word("2025年12月31日", 470, 125, 120),
            _word("2024年12月31日", 620, 125, 120),
        ], "2025年度财务报表附注（续）\n十一、合并财务报表项目附注\n1.货币资金")
        heads = discover_note_heads([page], [10])
        self.assertEqual(1, len(heads))
        self.assertEqual("11", heads[0].identity.explicit_reference)
        self.assertEqual("1", heads[0].child_reference)
        self.assertEqual("11(1)", heads[0].identity.sequence_reference)
        self.assertEqual("explicit", heads[0].identity.status)
        _, _, diagnostics = extract_note_tables([page], [10])
        diagnostics_records = diagnostics["title_structure_records"]
        self.assertEqual(
            ["running_header", "chapter_title", "body_title"],
            [item["kind"] for item in diagnostics_records],
        )

    def test_unnumbered_title_is_candidate_and_auto_is_only_physical(self):
        page = _page(20, [
            _word("财务报表附注", 220, 20, 180, 20),
            _word("货币资金", 70, 70, 120, 18),
            _word("银行存款", 70, 130, 100),
            _word("1,000", 450, 130, 70),
            _word("900", 620, 130, 70),
            _word("库存现金", 70, 165, 100),
            _word("20", 450, 165, 70),
            _word("10", 620, 165, 70),
            _word("合计", 70, 200, 60),
            _word("1,020", 450, 200, 70),
            _word("910", 620, 200, 70),
            _word("2025年12月31日", 440, 100, 120),
            _word("2024年12月31日", 610, 100, 120),
        ], "财务报表附注\n货币资金")
        heads = discover_note_heads([page], [20], fallback_scope="合并")
        self.assertEqual(1, len(heads))
        self.assertEqual("", heads[0].reference)
        self.assertEqual("candidate", heads[0].identity.status)
        self.assertTrue(heads[0].physical_reference.startswith("AUTO-"))
        tables, _, diagnostics = extract_note_tables(
            [page], [20], fallback_scope="合并",
            default_currency="人民币", default_unit="百万元",
        )
        self.assertEqual(1, len(tables))
        self.assertEqual("", tables[0].evidence[0]["note_reference"])
        self.assertTrue(tables[0].evidence[0]["note_physical_reference"].startswith("AUTO-"))
        self.assertEqual(1, diagnostics["title_identity_counts"]["candidate"])
        self.assertFalse(
            any(str(table.evidence[0].get("note_reference") or "").startswith("AUTO-")
                for table in tables)
        )

    def test_child_heading_and_page_continuation_keep_parent_identity(self):
        first = _page(30, [
            _word("十二、公司财务报表主要项目注释", 220, 20, 350, 18),
            _word("1.长期股权投资", 70, 70, 180, 18),
            _word("(1)子公司", 90, 110, 120, 18),
            _word("初始成本", 90, 150, 100),
            _word("500", 480, 150, 70),
            _word("450", 630, 150, 70),
            _word("追加投资", 90, 185, 100),
            _word("100", 480, 185, 70),
            _word("100", 630, 185, 70),
            _word("合计", 90, 220, 60),
            _word("600", 480, 220, 70),
            _word("550", 630, 220, 70),
            _word("2025年12月31日", 470, 95, 120),
            _word("2024年12月31日", 620, 95, 120),
        ], "十二、公司财务报表主要项目注释\n1.长期股权投资\n(1)子公司")
        continuation = _page(31, [
            _word("2025年度财务报表附注（续）", 230, 20, 320, 20),
            _word("其他说明", 70, 100, 100, 18),
        ], "2025年度财务报表附注（续）")
        heads = discover_note_heads([first, continuation], [30, 31])
        child = next(head for head in heads if head.title == "子公司")
        self.assertEqual("12", child.reference)
        self.assertEqual("1", child.child_reference)
        self.assertEqual("12(1)(1)", child.identity.sequence_reference)
        self.assertEqual("explicit", child.identity.status)
        inherited = next(head for head in heads if head.page == 31)
        self.assertEqual("continuation", inherited.identity.status)
        self.assertEqual("page_continuation", inherited.identity.basis)

    def test_heading_variants_and_generic_titles(self):
        self.assertEqual((1, "货币资金", "parent"), _heading("1、货币资金"))
        self.assertEqual((2, "其他应收款", "parent"), _heading("二.其他应收款"))
        self.assertEqual((1, "子公司", "child"), _heading("(1)子公司"))
        self.assertEqual((2, "合营企业", "child"), _heading("（二）合营企业"))
        self.assertEqual((23, "分部信息", "parent"), _heading("二十三.分部信息"))
        self.assertTrue(is_generic_note_title("财务报表附注（续）"))
        self.assertIsNone(_heading("1.财务报表附注（续）"))

    def test_two_unnumbered_note_tables_on_one_page_are_split(self):
        page = _page(40, [
            _word("2025年度财务报表附注（续）", 220, 15, 330, 20),
            _word("七、合并财务报表主要项目注释", 220, 45, 320, 18),
            _word("货币资金", 70, 75, 120, 18),
            _word("2025年12月31日", 450, 105, 120),
            _word("2024年12月31日", 620, 105, 120),
            _word("库存现金", 70, 135, 100),
            _word("100", 470, 135, 60),
            _word("90", 640, 135, 60),
            _word("银行存款", 70, 170, 100),
            _word("1,000", 470, 170, 60),
            _word("900", 640, 170, 60),
            _word("合计", 70, 205, 60),
            _word("1,100", 470, 205, 60),
            _word("990", 640, 205, 60),
            _word("买入返售金融资产", 70, 245, 180, 18),
            _word("2025年12月31日", 450, 275, 120),
            _word("2024年12月31日", 620, 275, 120),
            _word("债券", 70, 305, 80),
            _word("500", 470, 305, 60),
            _word("400", 640, 305, 60),
            _word("银行间市场", 70, 340, 120),
            _word("300", 470, 340, 60),
            _word("250", 640, 340, 60),
            _word("合计", 70, 375, 60),
            _word("800", 470, 375, 60),
            _word("650", 640, 375, 60),
        ], "2025年度财务报表附注（续）\n七、合并财务报表主要项目注释")
        heads = discover_note_heads([page], [40], fallback_scope="合并")

        self.assertEqual(
            ["货币资金", "买入返售金融资产"],
            [head.title for head in heads],
        )
        self.assertTrue(all(head.reference == "" for head in heads))
        self.assertEqual(2, len({head.physical_reference for head in heads}))

        tables, _, diagnostics = extract_note_tables(
            [page], [40], fallback_scope="合并",
            default_currency="人民币", default_unit="百万元",
        )
        self.assertEqual(2, len(tables))
        self.assertEqual(
            ["货币资金", "买入返售金融资产"],
            [table.title for table in tables],
        )
        self.assertEqual(2, len({table.id for table in tables}))
        self.assertEqual([40], diagnostics["multi_table_note_pages"])
        for table in tables:
            self.assertEqual(2, len(table.columns))
            self.assertEqual(
                [2025, 2024],
                [int(column.period["year"]) for column in table.columns],
            )
            self.assertFalse(
                str(table.evidence[0].get("note_reference") or "").startswith("AUTO-")
            )

    def test_ocr_numeral_and_prose_do_not_create_extra_heads(self):
        first_title = "\u4e8c\u8d27\u5e01\u8d44\u91d1"
        cash_title = "\u8d27\u5e01\u8d44\u91d1"
        buy_title = "\u4e70\u5165\u8fd4\u552e\u91d1\u878d\u8d44\u4ea7"
        date_label = "2025\u5e7412\u670831\u65e5 2024\u5e7412\u670831\u65e5"
        page = _page(41, [
            _word(first_title, 70, 75, 120, 18),
            _word(date_label, 450, 105, 140, 18),
            _word("\u5e93\u5b58\u73b0\u91d1", 70, 135, 100),
            _word("100", 470, 135, 60), _word("90", 640, 135, 60),
            _word("\u5408\u8ba1", 70, 170, 60),
            _word("100", 470, 170, 60), _word("90", 640, 170, 60),
            _word("\u672c\u5e74\u5229\u606f\u6536\u5165\u3002", 70, 205, 130, 18),
            _word("20", 470, 235, 60), _word("10", 640, 235, 60),
            _word(buy_title, 70, 265, 180, 18),
            _word(date_label, 450, 295, 140, 18),
            _word("\u4ea4\u6613\u6240\u5e02\u573a", 70, 325, 120),
            _word("50", 470, 325, 60), _word("40", 640, 325, 60),
            _word("\u5408\u8ba1", 70, 360, 60),
            _word("50", 470, 360, 60), _word("40", 640, 360, 60),
        ], "\u8d27\u5e01\u8d44\u91d1\n\u672c\u5e74\u5229\u606f\u6536\u5165\u3002\n\u4e70\u5165\u8fd4\u552e\u91d1\u878d\u8d44\u4ea7")
        heads = discover_note_heads([page], [41], fallback_scope="\u5408\u5e76")
        self.assertEqual([cash_title, buy_title], [head.title for head in heads])
        tables, _, _ = extract_note_tables(
            [page], [41], fallback_scope="\u5408\u5e76",
            default_currency="\u4eba\u6c11\u5e01", default_unit="\u767e\u4e07\u5143",
        )
        self.assertEqual([cash_title, buy_title], [table.title for table in tables])


if __name__ == "__main__":
    unittest.main()
