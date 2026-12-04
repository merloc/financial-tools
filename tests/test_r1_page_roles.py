import unittest
from unittest.mock import patch

from audit_core.contracts.document import (
    DocumentPage,
    GridLine,
    TableGrid,
    TableGridColumn,
)
from audit_core.extractor.grammar import load_grammar
from audit_core.extractor.grid import (
    _data_groups,
    _make_grid,
    _tabular_row_blocks,
    visual_lines,
)
from audit_core.extractor.headers import _assign_periods
from audit_core.extractor.notes import NoteHead, _note_tables_from_head
from audit_core.extraction.navigation import (
    TARGET_ALIASES,
    _discover_body_target_entries,
    _target_ranges,
)
from audit_core.extraction.page_roles import (
    classify_page_role,
    structured_statement_target,
)


def statement_page(number, title, rows=4):
    body = [title, "项目 2025年 2024年"]
    body.extend(f"项目{index} {100 + index} {90 + index}" for index in range(rows))
    text = "\n".join(body)
    return {
        "page": number, "raw": text, "text": text,
        "method": "pdf-text", "confidence": 0.95, "words": [],
    }


class PageRoleTests(unittest.TestCase):
    def test_note_geometry_gate_rejects_prose_numbers(self):
        page = DocumentPage(
            page_number=1, width=600, height=800,
            raw="根据《公司法》国办发[2002]2576号文件\n本公司注册资本为人民币100万元",
            text="根据《公司法》国办发[2002]2576号文件\n本公司注册资本为人民币100万元",
            words=[],
        )
        table, reason = _make_grid(
            visual_lines(page, load_grammar()[0]), 1, "pdf-text",
            load_grammar()[0], supplied_title="公司基本情况",
            supplied_statement="附注", width=page.width,
            require_table_geometry=True,
        )
        self.assertIsNone(table)
        self.assertIn(reason, {
            "no_numeric_rows", "too_few_numeric_rows", "too_few_data_columns",
            "not_tabular_evidence", "prose_not_table",
        })

    def test_note_geometry_gate_accepts_aligned_rows(self):
        words = []
        for row_index, label in enumerate(("货币资金", "应收账款", "其他应收款")):
            y = 100 + row_index * 30
            words.extend([
                {"text": label, "bbox": [40, y, 120, y + 12]},
                {"text": str(100 + row_index), "bbox": [300, y, 350, y + 12]},
                {"text": str(90 + row_index), "bbox": [430, y, 480, y + 12]},
            ])
        page = DocumentPage(
            page_number=1, width=600, height=800,
            raw="货币资金 100 90\n应收账款 101 91\n其他应收款 102 92",
            text="货币资金 100 90\n应收账款 101 91\n其他应收款 102 92",
            words=words,
        )
        table, reason = _make_grid(
            visual_lines(page, load_grammar()[0]), 1, "pdf-text",
            load_grammar()[0], supplied_title="货币资金",
            supplied_statement="附注", width=page.width,
            require_table_geometry=True,
        )
        self.assertEqual("", reason)
        self.assertIsNotNone(table)
        self.assertEqual(3, len(table.rows))

    def test_long_date_scope_statement_title_is_structured(self):
        self.assertEqual(
            "资产负债表",
            structured_statement_target(
                "2024年12月31日公司资产负债表", TARGET_ALIASES,
            ),
        )

    def test_financial_statement_index_is_not_a_statement_page(self):
        text = "\n".join((
            "已审财务报表",
            "合并资产负债表",
            "合并利润表",
            "合并股东权益变动表",
            "合并现金流量表",
            "财务报表附注",
            "P1", "P5", "P7", "P9",
        ))
        page = {"page": 153, "raw": text, "text": text, "words": []}
        role = classify_page_role(page, aliases_by_target=TARGET_ALIASES)
        self.assertEqual("financial_statement_index", role["role"])

    def test_management_heading_is_not_a_statement_page(self):
        text = "经营业绩\n管理层讨论与分析\n（一）现金流量表\n现金流量净额 100 90"
        page = {"page": 58, "raw": text, "text": text, "words": []}
        role = classify_page_role(page, aliases_by_target=TARGET_ALIASES)
        self.assertEqual("management_discussion", role["role"])

    def test_supplement_heading_is_not_a_main_statement(self):
        text = (
            "2024年度补充资料\n"
            "一、扣除非经常性损益后的净利润\n"
            "净利润 108,940 52,707\n"
            "每股收益 3.78 1.81"
        )
        page = {"page": 254, "raw": text, "text": text, "words": []}
        role = classify_page_role(page, aliases_by_target=TARGET_ALIASES)
        self.assertEqual("supplement", role["role"])

    def test_discovery_rejects_index_and_management_pages(self):
        pages = [
            {"page": 58, "raw": "经营业绩\n（一）现金流量表\n现金流净额 100 90", "text": "经营业绩\n（一）现金流量表\n现金流净额 100 90", "words": []},
            {"page": 153, "raw": "已审财务报表\n合并资产负债表\n合并利润表\n合并现金流量表\nP1 P5 P9", "text": "已审财务报表\n合并资产负债表\n合并利润表\n合并现金流量表\nP1 P5 P9", "words": []},
            statement_page(158, "合并资产负债表"),
            statement_page(163, "合并现金流量表"),
        ]
        discovered = _discover_body_target_entries(pages, lower_page=1)
        by_name = {item["category"]: item for item in discovered}
        self.assertEqual(158, by_name["资产负债表"]["source_pdf_page"])
        self.assertEqual(163, by_name["现金流量表"]["source_pdf_page"])

    def test_duplicate_start_pages_are_invalid_not_reversed(self):
        pages = [{"page": number, "raw": "", "text": "", "words": []} for number in range(1, 201)]
        entries = [
            {"category": "资产负债表", "raw_title": "合并资产负债表"},
            {"category": "利润表", "raw_title": "合并利润表"},
            {"category": "附注", "raw_title": "财务报表附注"},
        ]
        with patch(
            "audit_core.extraction.navigation._search_target_page",
            return_value=(153, "global_fallback"),
        ):
            ranges, mapping = _target_ranges(
                pages, entries, 3, None, entries,
            )
        self.assertTrue(any(
            item.get("reason") == "duplicate_start_page"
            for item in mapping["range_issues"]
        ))
        invalid = [item for item in ranges if item.get("range_status") == "invalid"]
        self.assertEqual(3, len(invalid))
        self.assertTrue(all(
            item.get("pdf_end_page") is None
            for item in invalid
        ))

    def test_merged_period_header_partitions_component_columns(self):
        table = TableGrid(
            id="T1",
            page=1,
            columns=[
                TableGridColumn(index=index, x_center=x)
                for index, x in enumerate((230, 282, 347, 409, 460, 526))
            ],
        )
        header = GridLine(
            index=0,
            text="2024年12月31日2023年12月31日",
            numeric_tokens=[
                {"raw": "2024", "kind": "period", "x_center": 248, "text": "2024年"},
                {"raw": "2023", "kind": "period", "x_center": 427, "text": "2023年"},
            ],
        )
        assigned = _assign_periods(table, [header], "未知表格", tolerance=10.7)
        self.assertEqual(
            ["2024", "2024", "2024", "2023", "2023", "2023"],
            [year for _, year, _ in assigned],
        )

    def test_note_head_can_produce_multiple_tabular_blocks(self):
        def word(text, x, y, width=90):
            return {"text": text, "bbox": [x, y, x + width, y + 14]}

        words = [
            word("1.主要项目", 40, 20, 160),
            word("2025年12月31日", 430, 45, 120),
            word("2024年12月31日", 590, 45, 120),
            word("第一组", 40, 75, 70),
            word("资产甲", 40, 100, 70), word("100", 430, 100), word("90", 590, 100),
            word("资产乙", 40, 125, 70), word("120", 430, 125), word("110", 590, 125),
            word("合计", 40, 150, 50), word("220", 430, 150), word("200", 590, 150),
            word("以下为第二组说明", 40, 175, 160),
            word("第二组采用相同口径", 40, 190, 180),
            word("资产丙", 40, 220, 70), word("300", 430, 220), word("280", 590, 220),
            word("资产丁", 40, 245, 70), word("320", 430, 245), word("300", 590, 245),
            word("合计", 40, 270, 50), word("620", 430, 270), word("580", 590, 270),
        ]
        page = DocumentPage(
            page_number=1, width=800, height=400, method="pdf-text",
            confidence=0.95,
            raw="1.主要项目\n2025年12月31日 2024年12月31日",
            words=words,
            visual_table_evidence=[{"horizontal": 8, "vertical": 3}],
        )
        grammar = load_grammar()[0]
        head = NoteHead(
            reference="1", title="主要项目", scope="合并", page=1, start=0,
            lines=visual_lines(page, grammar), source_method="pdf-text",
        )
        groups = _data_groups(head.lines)
        self.assertEqual(
            6,
            len(groups),
            [(line.text, label) for line, label in groups],
        )
        self.assertEqual(
            2,
            len(_tabular_row_blocks(groups, allow_single_amount=True)),
        )
        tables, reason = _note_tables_from_head(head, page, grammar)
        self.assertEqual("", reason)
        self.assertEqual(2, len(tables))
        self.assertEqual({3, 3}, {len(table.rows) for table in tables})


if __name__ == "__main__":
    unittest.main()
