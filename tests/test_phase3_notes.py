import ast
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from audit_core.contracts.document import (
    DocumentPage,
    GridLine,
    TableGrid,
    TableGridColumn,
)
from audit_core.extractor.headers import _assign_periods
from audit_core.extractor.facts import _adjust_cash_balance_period
from audit_core.extractor.structure_tree import build_document_structure
from audit_core.extractor.notes import (
    _main_fallback,
    _fallback_period,
    discover_note_heads,
    extract_note_facts,
    extract_note_tables,
)
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.notes import evaluate_notes
from audit_core.facts import AmountFact, FactCollection, Period

ROOT = Path(__file__).resolve().parents[1]


def _word(text, x0, y0, width=90, height=14, confidence=0.94):
    return {"text": text, "bbox": [x0, y0, x0 + width, y0 + height], "confidence": confidence}


class StubTerminology:
    def match(self, label, statement=None, industry=None):
        if label == "货币资金":
            return [{"id": "bs-cash", "standard_name": "货币资金", "match_basis": "exact"}]
        return []


def _note_page(page_number=10):
    words = [
        _word("2024年度财务报表附注（续）", 230, 20, 320, 20),
        _word("（除特别注明外，金额单位为人民币百万元）", 250, 45, 390, 14),
        _word("十一、合并财务报表项目附注", 250, 70, 300, 16),
        _word("1.货币资金", 70, 100, 150, 16),
        _word("2024年12月31日", 480, 130, 120, 14),
        _word("2023年12月31日", 630, 130, 120, 14),
        _word("合并", 480, 155, 60, 14),
        _word("存款", 70, 190, 80, 14), _word("81,600", 480, 190, 70, 14),
        _word("103,718", 630, 190, 70, 14),
        _word("结算备付金", 70, 225, 120, 14), _word("4,919", 480, 225, 70, 14),
        _word("46,802", 630, 225, 70, 14),
        _word("合计", 70, 260, 60, 14), _word("86,519", 480, 260, 70, 14),
        _word("150,520", 630, 260, 70, 14),
    ]
    return DocumentPage(page_number=page_number, width=1000, height=400, method="pdf-text",
                        confidence=0.94, raw="2024年度财务报表附注（续）",
                        visual_table_evidence=[{"horizontal": 4, "vertical": 3}], words=words)


def _main_fact():
    return AmountFact(
        id="main-cash-2024", document_sha256="hash", raw_amount="86,519", value=Decimal("86519"),
        page=96, location="main", entity="test", scope="合并", concept_id="bs-cash",
        period=Period("as_of", as_of="2024-12-31"), measure_role="reported_amount",
        currency="人民币", unit="百万元", source_type="GENERIC_TABLE",
        source_path=("MAIN",), method="pdf-text", confidence=0.95,
        evidence={
            "statement_type": "资产负债表",
            "note_reference": "11(1)",
            "note_child_reference": "1",
            "raw_label": "货币资金",
        },
    )


class Phase3NoteExtractionTests(unittest.TestCase):
    def test_cash_flow_beginning_and_ending_balance_rows_use_balance_sheet_dates(self):
        self.assertEqual(
            {"year": "2025", "kind": "as_of", "restatement": "unknown"},
            _adjust_cash_balance_period(
                {"year": "2025", "kind": "flow", "restatement": "unknown"},
                "期末现金及现金等价物余额",
            ),
        )
        self.assertEqual(
            {"year": "2024", "kind": "as_of", "restatement": "unknown"},
            _adjust_cash_balance_period(
                {"year": "2025", "kind": "flow", "restatement": "unknown"},
                "加：期初现金及现金等价物余额",
            ),
        )

    def test_rollforward_date_rows_keep_row_periods_and_movement_year(self):
        words = [
            _word("十、合并财务报表项目附注", 70, 40, 300, 16),
            _word("11.投资性房地产", 70, 70, 180, 16),
            _word("原价", 70, 100, 60, 14),
            _word("2024年12月31日", 350, 130, 120, 14),
            _word("100", 500, 130, 60, 14),
            _word("本年增加", 70, 160, 80, 14),
            _word("10", 500, 160, 60, 14),
            _word("2025年12月31日", 350, 190, 120, 14),
            _word("110", 500, 190, 60, 14),
            _word("净额", 70, 220, 60, 14),
            _word("2025年12月31日", 350, 250, 120, 14),
            _word("80", 500, 250, 60, 14),
            _word("2024年12月31日", 350, 275, 120, 14),
            _word("70", 500, 275, 60, 14),
        ]
        page = DocumentPage(
            page_number=174,
            width=1000,
            height=400,
            method="pdf-text",
            confidence=0.94,
            raw="2025年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 2}],
            words=words,
        )

        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[174],
            main_facts=[],
            meta={
                "company": "test",
                "year": "2025",
                "profile_currency": "人民币",
                "profile_unit": "百万元",
            },
            source={"sha256": "hash"},
            terminology=None,
        )

        self.assertEqual(1, diagnostics["note_table_count"])
        by_label = {}
        for fact in facts:
            by_label.setdefault(fact.evidence["raw_label"], []).append(fact)
        self.assertEqual(
            "2024-12-31",
            next(f.period.as_of for f in by_label["原价"]),
        )
        self.assertEqual("flow", by_label["本年增加"][0].period.kind)
        self.assertEqual("2025", by_label["本年增加"][0].period.end_date[:4])
        self.assertEqual(
            {("80", "2025-12-31"), ("70", "2024-12-31")},
            {
                (f.raw_amount, f.period.as_of)
                for f in by_label["净额"]
            },
        )

    def test_header_assignment_does_not_shift_years_for_extra_dash_column(self):
        table = TableGrid(
            id="NOTE",
            page=1,
            columns=[
                TableGridColumn(index=0, x_center=431.1),
                TableGridColumn(index=1, x_center=518.1),
                TableGridColumn(index=2, x_center=530.7),
            ],
        )
        line = GridLine(
            index=0,
            text="2024年12月31日2023年12月31日",
            tokens=[
                {
                    "text": "2024年12月31日",
                    "bbox": [376.5, 314.3, 445.0, 340.0],
                },
                {
                    "text": "2023年12月31日",
                    "bbox": [464.4, 314.3, 532.9, 340.0],
                },
            ],
        )

        periods = _assign_periods(table, [line], "附注", 18.0)

        self.assertEqual(
            [
                (0, "2024", "2024年12月31日"),
                (1, "2023", "2023年12月31日"),
            ],
            periods,
        )

    def test_maturity_date_does_not_override_bound_column_period(self):
        table = TableGrid(
            id="NOTE",
            page=1,
            columns=[
                TableGridColumn(index=0, header_texts=["2025年12月31日"]),
                TableGridColumn(index=1, header_texts=["2024年12月31日"]),
            ],
        )
        cell = SimpleNamespace(
            column=0,
            label="信用借款2027年12月21日",
            period={},
        )

        period, basis = _fallback_period(
            table,
            cell,
            default_year="2025",
            period_kind="as_of",
        )

        self.assertEqual(("2025", "as_of", "column_header"), (
            period["year"], period["kind"], basis,
        ))

    def test_numeric_unit_fragment_does_not_reset_note_parent_reference(self):
        page = DocumentPage(
            page_number=166,
            width=1000,
            height=500,
            method="pdf-text",
            confidence=0.94,
            raw=(
                "2025年度财务报表附注（续）\n"
                "十、 合并财务报表项目附注\n"
                "981百万元）。\n"
                "2. 买入返售金融资产\n"
                "合计 100\n"
                "3. 定期存款\n"
                "合计 50"
            ),
        )

        heads = discover_note_heads([page], [166], fallback_scope="合并")
        sequences = [
            str((head.identity.sequence_reference if head.identity else ""))
            for head in heads
        ]

        self.assertEqual(["10(2)", "10(3)"], sequences)
        self.assertFalse(any("981" in value for value in sequences))

    def test_supplied_note_title_prevents_narrative_statement_word_from_truncating_table(self):
        words = [
            _word("2025年度财务报表附注（续）", 230, 20, 320, 20),
            _word("（除特别注明外，金额单位为人民币百万元）", 250, 45, 390, 14),
            _word("十、合并财务报表项目附注", 250, 70, 300, 16),
            _word("19.应付职工薪酬", 70, 100, 180, 16),
            _word("2024年12月31日", 240, 130, 120, 14),
            _word("本年增加", 350, 130, 80, 14),
            _word("本年减少", 440, 130, 80, 14),
            _word("2025年12月31日", 540, 130, 120, 14),
            _word("工资、奖金、津贴和补贴", 70, 165, 160, 14),
            _word("10,582", 260, 165, 70, 14),
            _word("28,315", 360, 165, 70, 14),
            _word("(25,254)", 450, 165, 70, 14),
            _word("13,643", 555, 165, 70, 14),
            _word("合计", 70, 195, 60, 14),
            _word("10,582", 260, 195, 70, 14),
            _word("28,315", 360, 195, 70, 14),
            _word("(25,254)", 450, 195, 70, 14),
            _word("13,643", 555, 195, 70, 14),
            _word(
                "本公司使用链梯法模型评估股票增值权在资产负债表日的公允价值。",
                70,
                235,
                480,
                14,
            ),
        ]
        page = DocumentPage(
            page_number=181,
            width=1000,
            height=360,
            method="pdf-text",
            confidence=0.94,
            raw="2025年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=words,
        )
        main = replace(
            _main_fact(),
            id="main-payroll-2025",
            concept_id="bs-payroll-payable",
            raw_amount="13,643",
            value=Decimal("13643"),
            period=Period("as_of", as_of="2025-12-31"),
            evidence={
                **_main_fact().evidence,
                "note_reference": "10(19)",
                "note_child_reference": "19",
                "raw_label": "应付职工薪酬",
                "standard_label": "应付职工薪酬",
            },
        )

        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[181],
            main_facts=[main],
            meta={
                "company": "test",
                "year": "2025",
                "profile_currency": "人民币",
                "profile_unit": "百万元",
            },
            source={"sha256": "hash"},
            terminology=None,
        )

        self.assertEqual(1, diagnostics["note_table_count"])
        self.assertTrue(any(fact.value == Decimal("10582") for fact in facts))
        self.assertTrue(any(fact.value == Decimal("13643") for fact in facts))
        self.assertTrue(all(fact.page == 181 for fact in facts))

    def test_note_period_fallback_uses_label_header_and_report_year(self):
        table = TableGrid(
            id="NOTE",
            page=1,
            columns=[
                TableGridColumn(index=0, header_texts=["2024年12月31日"]),
                TableGridColumn(index=1, header_texts=["2025年12月31日"]),
            ],
        )
        label_cell = SimpleNamespace(column=0, label="2025年12月31日", period={})
        header_cell = SimpleNamespace(column=0, label="账面价值", period={})
        report_cell = SimpleNamespace(column=1, label="净利润", period={})
        terminal_cell = SimpleNamespace(column=0, label="净额", period={})
        report_table = TableGrid(
            id="NOTE-FLOW",
            page=1,
            columns=[TableGridColumn(index=0), TableGridColumn(index=1)],
        )

        label_period, label_basis = _fallback_period(
            table, label_cell, default_year="2025", period_kind="as_of",
        )
        header_period, header_basis = _fallback_period(
            table, header_cell, default_year="2025", period_kind="as_of",
        )
        report_period, report_basis = _fallback_period(
            report_table, report_cell, default_year="2025", period_kind="flow",
        )
        terminal_period, terminal_basis = _fallback_period(
            report_table, terminal_cell, default_year="2025", period_kind="as_of",
        )

        self.assertEqual(("2025", "as_of"), (
            label_period["year"], label_period["kind"],
        ))
        self.assertEqual("row_label", label_basis)
        self.assertEqual(("2024", "as_of"), (
            header_period["year"], header_period["kind"],
        ))
        self.assertEqual("column_header", header_basis)
        self.assertEqual(("2024", "flow"), (
            report_period["year"], report_period["kind"],
        ))
        self.assertEqual("report_year_two_column", report_basis)
        self.assertEqual(("2025", "as_of"), (
            terminal_period["year"], terminal_period["kind"],
        ))
        self.assertEqual("report_year_terminal_label", terminal_basis)

    def test_note_tables_are_discovered_with_scope_note_number_and_total_roles(self):
        page = _note_page()
        tables, heads, diagnostics = extract_note_tables(
            [page], [10], fallback_scope="unknown", default_currency="人民币", default_unit="百万元"
        )
        self.assertEqual(1, len(heads))
        self.assertEqual("11", heads[0].reference)
        self.assertEqual("1", heads[0].child_reference)
        self.assertEqual("货币资金", heads[0].title)
        self.assertEqual("合并", heads[0].scope)
        self.assertEqual(1, len(tables))
        self.assertEqual(2, len(tables[0].columns))
        self.assertEqual([2024, 2023], [int(item.period["year"]) for item in tables[0].columns])
        self.assertEqual("generic_note_extractor", diagnostics["producer"])

    def test_single_row_note_table_with_numeric_term_label_is_recovered(self):
        page = DocumentPage(
            page_number=166,
            width=1000,
            height=400,
            method="pdf-text",
            confidence=0.94,
            raw="2025年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=[
                _word("十、合并财务报表项目附注", 250, 60, 300, 16),
                _word("2.买入返售金融资产", 70, 90, 220, 16),
                _word("到期期限", 70, 120, 100, 14),
                _word("2025年12月31日", 470, 120, 120, 14),
                _word("2024年12月31日", 620, 120, 120, 14),
                _word("30天以内（含30天）", 70, 155, 180, 14),
                _word("50,879", 480, 155, 70, 14),
                _word("30,560", 630, 155, 70, 14),
            ],
        )

        tables, heads, diagnostics = extract_note_tables(
            [page], [166], fallback_scope="合并",
            default_currency="人民币", default_unit="百万元",
        )

        self.assertEqual(1, len(heads))
        self.assertEqual("2", heads[0].child_reference)
        self.assertEqual(1, len(tables))
        self.assertEqual(["30天以内（含30天）"], [row.label for row in tables[0].rows])
        self.assertEqual(["50,879", "30,560"], [
            cell.raw_text for cell in tables[0].rows[0].cells
        ])
        self.assertEqual([], diagnostics["rejected_heads"])

    def test_label_before_date_amount_row_is_preserved(self):
        page = DocumentPage(
            page_number=174,
            width=1000,
            height=400,
            method="pdf-text",
            confidence=0.94,
            raw="2025年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=[
                _word("十、合并财务报表项目附注", 250, 60, 300, 16),
                _word("11.投资性房地产", 70, 90, 220, 16),
                _word("净额", 70, 125, 60, 14),
                _word("2025年12月31日", 470, 155, 120, 14),
                _word("11,702", 500, 155, 70, 14),
                _word("2024年12月31日", 620, 155, 120, 14),
                _word("12,319", 650, 155, 70, 14),
            ],
        )

        tables, _, diagnostics = extract_note_tables(
            [page], [174], fallback_scope="合并",
        )

        self.assertEqual(1, len(tables))
        self.assertEqual(["净额"], [row.label for row in tables[0].rows])
        self.assertEqual(
            ["11,702", "12,319"],
            [cell.raw_text for cell in tables[0].rows[0].cells],
        )
        self.assertEqual([], diagnostics["rejected_heads"])

    def test_same_page_sibling_note_tables_are_separate(self):
        page = DocumentPage(
            page_number=174,
            width=1000,
            height=500,
            method="pdf-text",
            confidence=0.94,
            raw="2025年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=[
                _word("十、合并财务报表项目附注", 250, 50, 300, 16),
                _word("10.存出资本保证金", 70, 80, 220, 16),
                _word("项目", 70, 110, 60, 14),
                _word("2025年12月31日", 470, 110, 120, 14),
                _word("2024年12月31日", 620, 110, 120, 14),
                _word("合计", 70, 145, 60, 14),
                _word("6,620", 480, 145, 70, 14),
                _word("6,591", 630, 145, 70, 14),
                _word("11.投资性房地产", 70, 210, 220, 16),
                _word("项目", 70, 240, 60, 14),
                _word("2025年12月31日", 470, 240, 120, 14),
                _word("2024年12月31日", 620, 240, 120, 14),
                _word("净额", 70, 275, 60, 14),
                _word("11,702", 480, 275, 70, 14),
                _word("12,319", 630, 275, 70, 14),
            ],
        )
        structure = build_document_structure(
            [page],
            navigation={"targets": [{"name": "附注", "pages": [174]}]},
            document_sha256="hash",
        )

        tables, heads, diagnostics = extract_note_tables(
            [page], [174], fallback_scope="合并", document_structure=structure,
        )

        self.assertEqual(["10", "11"], [head.child_reference for head in heads])
        self.assertEqual(["10", "11"], [
            table.evidence[0]["note_child_reference"] for table in tables
        ])
        self.assertTrue(all(table.parent_node_id for table in tables))
        self.assertEqual([], diagnostics["rejected_heads"])

    def test_single_row_note_table_is_promoted_to_total_and_links(self):
        page = DocumentPage(
            page_number=166,
            width=1000,
            height=400,
            method="pdf-text",
            confidence=0.94,
            raw="2025年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=[
                _word("十、合并财务报表项目附注", 250, 60, 300, 16),
                _word("2.买入返售金融资产", 70, 90, 220, 16),
                _word("到期期限", 70, 120, 100, 14),
                _word("2025年12月31日", 470, 120, 120, 14),
                _word("2024年12月31日", 620, 120, 120, 14),
                _word("30天以内（含30天）", 70, 155, 180, 14),
                _word("50,879", 480, 155, 70, 14),
                _word("30,560", 630, 155, 70, 14),
            ],
        )
        original = _main_fact()
        main = replace(
            original,
            concept_id="bs-reverse-repo-assets",
            raw_amount="50,879",
            value=Decimal("50879"),
            period=Period("as_of", as_of="2025-12-31"),
            evidence={
                **original.evidence,
                "note_reference": "10(2)",
                "note_child_reference": "2",
                "raw_label": "买入返售金融资产",
                "standard_label": "买入返售金融资产",
            },
        )

        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[166],
            main_facts=[main],
            meta={"company": "test", "profile_currency": "人民币", "profile_unit": "百万元"},
            source={"sha256": "hash"},
            terminology=None,
        )

        target = next(
            fact for fact in facts
            if fact.page == 166 and fact.period.as_of == "2025-12-31"
        )
        self.assertEqual("note_total", target.measure_role)
        self.assertEqual("single_row_note_table", target.evidence["role_basis"])
        self.assertEqual(1, diagnostics["linked_main_fact_count"])
        self.assertTrue(target.evidence["note_links"])

        checks, _, gaps = evaluate_notes(
            FactBook(FactCollection([main, *facts])),
            source_id="src",
            source_name="sample.pdf",
        )
        self.assertEqual([], gaps)
        self.assertEqual(1, len(checks))
        self.assertEqual("一致", checks[0].conclusion)

    def test_multi_row_note_uses_ending_balance_label_not_amount_proximity(self):
        page = DocumentPage(
            page_number=183,
            width=1000,
            height=450,
            method="pdf-text",
            confidence=0.94,
            raw="2025年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=[
                _word("十、合并财务报表项目附注", 250, 60, 300, 16),
                _word("23.保险合同", 70, 90, 180, 16),
                _word("项目", 70, 120, 60, 14),
                _word("2025年12月31日", 470, 120, 120, 14),
                _word("2024年12月31日", 620, 120, 120, 14),
                _word("2025年1月1日的保险合同负债", 70, 155, 240, 14),
                _word("100", 480, 155, 70, 14),
                _word("90", 630, 155, 70, 14),
                _word("2025年12月31日的保险合同负债", 70, 190, 250, 14),
                _word("200", 480, 190, 70, 14),
                _word("180", 630, 190, 70, 14),
            ],
        )
        original = _main_fact()
        main = replace(
            original,
            concept_id="bs-insurance-contract-liabilities",
            raw_amount="200",
            value=Decimal("200"),
            period=Period("as_of", as_of="2025-12-31"),
            evidence={
                **original.evidence,
                "note_reference": "10(23)",
                "note_child_reference": "23",
                "raw_label": "保险合同负债",
                "standard_label": "保险合同负债",
            },
        )

        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[183],
            main_facts=[main],
            meta={"company": "test", "profile_currency": "人民币", "profile_unit": "百万元"},
            source={"sha256": "hash"},
            terminology=None,
        )

        linked = [
            fact for fact in facts
            if any(
                link.get("main_fact_id") == main.id
                for link in fact.evidence.get("note_links") or []
            )
        ]
        self.assertEqual(1, diagnostics["linked_main_fact_count"])
        self.assertEqual(1, len(linked))
        self.assertIn("2025年12月31日", linked[0].evidence["raw_label"])
        self.assertEqual(Decimal("200"), linked[0].value)

    def test_note_target_prefers_net_amount_over_fair_value(self):
        page = DocumentPage(
            page_number=174,
            width=1000,
            height=400,
            method="pdf-text",
            confidence=0.94,
            raw="2025年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=[
                _word("十、合并财务报表项目附注", 250, 60, 300, 16),
                _word("11.投资性房地产", 70, 90, 220, 16),
                _word("净额", 70, 125, 60, 14),
                _word("2025年12月31日", 470, 155, 120, 14),
                _word("11,702", 500, 155, 70, 14),
                _word("公允价值", 70, 190, 80, 14),
                _word("2025年12月31日", 470, 220, 120, 14),
                _word("14,345", 500, 220, 70, 14),
            ],
        )
        original = _main_fact()
        main = replace(
            original,
            concept_id="bs-investment-property",
            raw_amount="11,702",
            value=Decimal("11702"),
            period=Period("as_of", as_of="2025-12-31"),
            evidence={
                **original.evidence,
                "note_reference": "10(11)",
                "note_child_reference": "11",
                "raw_label": "投资性房地产",
                "standard_label": "投资性房地产",
            },
        )
        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[174],
            main_facts=[main],
            meta={"company": "test", "year": "2025",
                  "profile_currency": "人民币", "profile_unit": "百万元"},
            source={"sha256": "hash"},
            terminology=None,
        )
        linked = [
            fact for fact in facts
            if any(
                link.get("main_fact_id") == main.id
                for link in fact.evidence.get("note_links") or []
            )
        ]
        self.assertEqual(1, diagnostics["linked_main_fact_count"])
        self.assertEqual("净额", linked[0].evidence["raw_label"])
        self.assertEqual(Decimal("11702"), linked[0].value)

    def test_note_total_links_to_main_fact_by_metadata(self):
        page = _note_page()
        facts, diagnostics = extract_note_facts(
            pages=[page], note_page_numbers=[10], main_facts=[_main_fact()],
            meta={"company": "test", "profile_currency": "人民币", "profile_unit": "百万元"},
            source={"sha256": "hash"}, terminology=StubTerminology(),
        )
        self.assertEqual(6, len(facts))
        totals = [item for item in facts if item.measure_role == "note_total"]
        self.assertEqual(2, len(totals))
        self.assertTrue(all(item.concept_id == "bs-cash" for item in totals))
        self.assertTrue(all(item.evidence["note_reference"] == "11" for item in totals))
        self.assertTrue(all(item.evidence["note_child_reference"] == "1" for item in totals))
        linked = [item for item in totals if item.evidence.get("note_links")]
        self.assertEqual(1, len(linked))
        self.assertEqual("main-cash-2024", linked[0].evidence["note_links"][0]["main_fact_id"])
        self.assertEqual(1, diagnostics["linked_main_fact_count"])
        self.assertEqual(2, diagnostics["internal_component_group_count"])
        self.assertTrue(diagnostics["amount_projection_alignment"]["consistent"])
        self.assertEqual(
            1.0,
            diagnostics["evidence_summary"]["source_completion"]["label_source"]["rate"],
        )
        self.assertEqual(
            1.0,
            diagnostics["evidence_summary"]["source_completion"]["region_id"]["rate"],
        )
        self.assertTrue(all(fact.evidence["page_method"] for fact in facts))
        self.assertTrue(all(fact.evidence["region_id"] for fact in facts))

    def test_note_title_fallback_uses_full_parent_child_reference(self):
        page = DocumentPage(
            page_number=10,
            width=1000,
            height=400,
            method="pdf-text",
            confidence=0.94,
            raw="2024年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=[
                _word("十一、合并财务报表项目附注", 250, 70, 300, 16),
                _word("1.待摊费用", 70, 100, 150, 16),
                _word("2024年12月31日", 480, 130, 120, 14),
                _word("2023年12月31日", 630, 130, 120, 14),
                _word("合并", 480, 155, 60, 14),
                _word("其他", 70, 190, 80, 14),
                _word("81,600", 480, 190, 70, 14),
                _word("103,718", 630, 190, 70, 14),
                _word("合计", 70, 225, 60, 14),
                _word("86,519", 480, 225, 70, 14),
                _word("150,520", 630, 225, 70, 14),
            ],
        )
        original = _main_fact()
        main = replace(
            original,
            concept_id="bs-other-assets",
            evidence={
                **original.evidence,
                "raw_label": "待摊费用",
                "standard_label": "待摊费用",
            },
        )

        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[10],
            main_facts=[main],
            meta={"company": "test", "profile_currency": "人民币", "profile_unit": "百万元"},
            source={"sha256": "hash"},
            terminology=None,
        )

        totals = [item for item in facts if item.measure_role == "note_total"]
        self.assertEqual(2, len(totals))
        self.assertTrue(all(item.concept_id == "bs-other-assets" for item in totals))
        self.assertEqual(1, diagnostics["linked_main_fact_count"])

    def test_parent_only_main_fact_does_not_bind_child_note_by_parent_concept(self):
        page = DocumentPage(
            page_number=10,
            width=1000,
            height=400,
            method="pdf-text",
            confidence=0.94,
            raw="2024年度财务报表附注（续）",
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=[
                _word("十一、合并财务报表项目附注", 250, 70, 300, 16),
                _word("4.未确认递延所得税资产的可抵扣亏损分析", 70, 100, 360, 16),
                _word("2024年12月31日", 480, 130, 120, 14),
                _word("2023年12月31日", 630, 130, 120, 14),
                _word("合并", 480, 155, 60, 14),
                _word("可抵扣亏损", 70, 190, 120, 14),
                _word("989", 480, 190, 70, 14),
                _word("839", 630, 190, 70, 14),
                _word("合计", 70, 225, 60, 14),
                _word("989", 480, 225, 70, 14),
                _word("839", 630, 225, 70, 14),
            ],
        )
        original = _main_fact()
        main = replace(
            original,
            concept_id="bs-deferred-tax-assets",
            evidence={
                **original.evidence,
                "note_reference": "11",
                "note_child_reference": "",
                "raw_label": "递延所得税资产",
                "standard_label": "递延所得税资产",
            },
        )

        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[10],
            main_facts=[main],
            meta={"company": "test", "profile_currency": "人民币", "profile_unit": "百万元"},
            source={"sha256": "hash"},
            terminology=None,
        )

        totals = [item for item in facts if item.measure_role == "note_total"]
        self.assertEqual(2, len(totals))
        self.assertFalse(any(item.concept_id == "bs-deferred-tax-assets" for item in totals))
        self.assertFalse(any(item.evidence.get("note_links") for item in totals))
        self.assertEqual(0, diagnostics["linked_main_fact_count"])

    def test_parent_fallback_does_not_use_main_fact_with_child_reference(self):
        original = _main_fact()
        main = replace(
            original,
            evidence={
                **original.evidence,
                "note_reference": "11",
                "note_child_reference": "1",
            },
        )

        self.assertEqual(
            ("", ""),
            _main_fallback([main], "11", "合并", ""),
        )

    def test_parent_fallback_uses_unique_parent_only_main_concept(self):
        original = _main_fact()
        main = replace(
            original,
            concept_id="bs-deferred-tax-assets",
            evidence={
                **original.evidence,
                "note_reference": "11",
                "note_child_reference": "",
                "raw_label": "递延所得税资产",
                "standard_label": "递延所得税资产",
            },
        )

        self.assertEqual(
            ("bs-deferred-tax-assets", "递延所得税资产"),
            _main_fallback([main], "11", "合并", ""),
        )

    def test_parent_fallback_rejects_multiple_parent_only_concepts(self):
        original = _main_fact()
        first = replace(
            original,
            concept_id="bs-cash",
            evidence={
                **original.evidence,
                "note_reference": "11",
                "note_child_reference": "",
                "raw_label": "货币资金",
                "standard_label": "货币资金",
            },
        )
        second = replace(
            original,
            id="main-other",
            concept_id="bs-other-assets",
            evidence={
                **original.evidence,
                "note_reference": "11",
                "note_child_reference": "",
                "raw_label": "其他资产",
                "standard_label": "其他资产",
            },
        )

        self.assertEqual(
            ("", ""),
            _main_fallback([first, second], "11", "合并", ""),
        )

    def test_child_heading_and_next_page_continuation_are_explicit(self):
        first = _note_page(10)
        child_page = DocumentPage(
            page_number=11, width=1000, height=300, method="pdf-text", confidence=0.9,
            raw="2024年度财务报表附注（续）",
            words=[
                _word("十二、公司财务报表主要项目注释（续）", 230, 20, 380, 18),
                _word("1.长期股权投资", 70, 55, 170, 16),
                _word("(1)子公司", 90, 85, 130, 15),
            ],
        )
        heads = discover_note_heads([first, child_page], [10, 11])
        self.assertTrue(any(head.reference == "12" and head.child_reference == "1"
                            and head.title == "子公司"
                            and head.parent_title == "长期股权投资" for head in heads))
        self.assertTrue(any(head.reference == "12" and head.child_reference == "1"
                            and head.scope == "母公司"
                            for head in heads if head.page == 11 and head.title == "长期股权投资"))



if __name__ == "__main__":
    unittest.main()
