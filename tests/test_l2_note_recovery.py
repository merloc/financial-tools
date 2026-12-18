import unittest
from decimal import Decimal

from audit_core.contracts.document import (
    DocumentPage,
    TableGrid,
    TableGridCell,
    TableGridColumn,
    TableGridRow,
)
from audit_core.extraction.amounts import detect_currency_unit
from audit_core.extractor.facts import row_note_reference
from audit_core.extractor.grid import build_table_grids
from audit_core.extractor.headers import bind_header
from audit_core.extractor.grammar import load_grammar
from audit_core.extractor.note_locator import resolve_note_pages
from audit_core.extractor.notes import (
    _dominant_unit_or_currency,
    _main_scopes,
    extract_note_facts,
    extract_note_tables,
    facts_from_note_tables,
)
from audit_core.extractor.pipeline import GenericExtractionPipeline
from audit_core.extractor.grid import _inherit_continuation_headers
from audit_core.extractor.structure_tree import build_document_structure
from audit_core.facts import (
    AmountFact,
    Period,
    SHARED_SCOPE,
    SINGLE_ENTITY_SCOPE,
)


def _word(text, x0, y0, width=100, height=14):
    return {
        "text": text,
        "bbox": [x0, y0, x0 + width, y0 + height],
        "confidence": 0.94,
    }


def _page(number, text, words=None):
    return DocumentPage(
        page_number=number,
        raw=text,
        text=text,
        width=1000,
        height=700,
        method="pdf-text",
        confidence=0.95,
        words=list(words or []),
    )


def _main_fact(*, scope="合并", currency="人民币", unit="百万元"):
    return AmountFact(
        id="main-cash",
        document_sha256="hash",
        raw_amount="100",
        value=Decimal("100"),
        page=2,
        location="main",
        entity="issuer",
        scope=scope,
        concept_id="bs-cash",
        period=Period("as_of", as_of="2025-12-31"),
        measure_role="reported_amount",
        currency=currency,
        unit=unit,
        source_type="GENERIC_TABLE",
        confidence=0.95,
        evidence={
            "statement_type": "资产负债表",
            "table_id": "MAIN",
            "row_index": 0,
            "note_reference": "1",
            "raw_label": "货币资金",
        },
    )


class L2NoteRecoveryTests(unittest.TestCase):
    def test_explicit_unit_declarations_are_canonicalized(self):
        cases = {
            "（除另有列明外，金額均以人民幣千元列示）": ("人民币", "千元"),
            "(金额单位：人民币千元)": ("人民币", "千元"),
            "本财务报表均以人民币百万元为单位表示": ("人民币", "百万元"),
            "Amounts are presented in RMB thousands": ("人民币", "千元"),
            "RMB'000": ("人民币", "千元"),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, detect_currency_unit(text))

    def test_prose_fragment_is_not_misread_as_a_unit(self):
        self.assertEqual(("", ""), detect_currency_unit("中可分割的部分"))

    def test_traditional_contents_page_is_not_note_chapter_start(self):
        pages = [
            _page(1, "目錄\n合併財務報表附註 103"),
            _page(2, "合併財務狀況表\n於2025年12月31日"),
            _page(
                3,
                "財務報表及附註\n"
                "合併財務資料附註\n"
                "截至2025年12月31日止年度",
            ),
            _page(
                4,
                "合併財務資料附註（續）\n"
                "1 企業資料",
            ),
        ]

        discovery = resolve_note_pages(
            pages=pages,
            main_facts=[],
            navigation={"targets": []},
        )

        self.assertEqual([3, 4], discovery.pages)
        self.assertEqual("explicit_note_chapter", discovery.range_source)

    def test_traditional_contents_page_does_not_hide_main_statements(self):
        pages = [
            _page(1, "目錄\n合併財務報表附註 103"),
            _page(2, "合併財務狀況表\n於2025年12月31日"),
            _page(3, "合併財務資料附註\n1 企業資料"),
        ]

        structure = build_document_structure(pages, document_sha256="hash")
        mains = [
            node for node in structure.nodes
            if node.kind == "main_statement"
        ]
        note_sections = [
            node for node in structure.nodes
            if node.kind == "note_section"
        ]

        self.assertEqual([2], [node.page for node in mains])
        self.assertEqual(1, len(note_sections))
        self.assertEqual(3, note_sections[0].page)

    def test_note_facts_inherit_unique_main_currency_and_unit(self):
        words = [
            _word("2025年度财务报表附注", 230, 20, 260, 18),
            _word("1.货币资金", 70, 55, 150, 16),
            _word("2025年12月31日", 470, 90, 120, 14),
            _word("2024年12月31日", 630, 90, 120, 14),
            _word("合计", 70, 130, 60, 14),
            _word("100", 470, 130, 60, 14),
            _word("90", 630, 130, 60, 14),
        ]
        page = _page(
            10,
            "2025年度财务报表附注\n1.货币资金\n合计 100 90",
            words=words,
        )
        page.visual_table_evidence = [{"horizontal": 4, "vertical": 3}]
        main = _main_fact(scope="合并", currency="人民币", unit="百万元")

        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[10],
            main_facts=[main],
            meta={"company": "issuer", "year": "2025"},
            source={"sha256": "hash"},
            terminology=None,
        )

        self.assertEqual(1, diagnostics["note_table_count"])
        self.assertTrue(facts)
        self.assertEqual({"人民币"}, {fact.currency for fact in facts})
        self.assertEqual({"百万元"}, {fact.unit for fact in facts})
        self.assertEqual({"合并"}, {fact.scope for fact in facts})

    def test_reference_scope_is_not_used_as_statement_scope(self):
        main = _main_fact(scope="reference")
        self.assertEqual(set(), _main_scopes([main]))

        table = TableGrid(
            id="NOTE",
            page=1,
            statement_type="附注",
            evidence=[{}],
            columns=[
                TableGridColumn(index=0),
                TableGridColumn(index=1),
            ],
        )
        bind_header(
            table,
            [],
            load_grammar()[0],
            title="财务报表附注",
        )
        self.assertNotEqual("reference", table.scope)

    def test_only_a_clear_dominant_unit_is_inherited(self):
        self.assertEqual(
            "千元",
            _dominant_unit_or_currency(
                ["千元", "千元", "千元", "千元", "万元"]
            ),
        )
        self.assertEqual(
            "",
            _dominant_unit_or_currency(["千元", "万元"]),
        )

    def test_continuation_page_inherits_parent_column_headers_and_periods(self):
        first = _page(
            1,
            "2025年度财务报表附注\n1.应付债券",
            words=[
                _word("2025年度财务报表附注", 230, 20, 280),
                _word("1.应付债券", 70, 50, 150),
                _word("2025年12月31日", 470, 85, 120),
                _word("2024年12月31日", 630, 85, 120),
                _word("合计", 70, 120, 60),
                _word("100", 470, 120, 60),
                _word("90", 630, 120, 60),
                _word("其他", 70, 150, 60),
                _word("20", 470, 150, 60),
                _word("10", 630, 150, 60),
            ],
        )
        first.visual_table_evidence = [{"horizontal": 4, "vertical": 3}]
        second = _page(
            2,
            "2025年度财务报表附注（续）",
            words=[
                _word("2025年度财务报表附注（续）", 230, 20, 300),
                _word("明细", 70, 85, 100),
                _word("30", 470, 85, 60),
                _word("15", 630, 85, 60),
                _word("其他", 70, 120, 60),
                _word("5", 470, 120, 60),
                _word("4", 630, 120, 60),
            ],
        )
        second.visual_table_evidence = [{"horizontal": 3, "vertical": 2}]

        tables, _, _ = extract_note_tables(
            [first, second],
            [1, 2],
            fallback_scope="合并",
            default_currency="人民币",
            default_unit="百万元",
        )

        self.assertEqual(2, len(tables))
        self.assertEqual(tables[0].id, tables[1].continuation_of)
        self.assertEqual(
            ["2025", "2024"],
            [column.period.get("year") for column in tables[1].columns],
        )
        self.assertTrue(all(
            column.header_texts
            for column in tables[1].columns
        ))

    def test_continuation_header_inherits_when_note_column_is_omitted(self):
        parent = TableGrid(
            id="PARENT",
            page=1,
            evidence=[{}],
            columns=[
                TableGridColumn(index=0, role="note_reference", scope="reference"),
                TableGridColumn(
                    index=1,
                    period={"year": "2025", "kind": "as_of"},
                    scope="合并",
                    currency="人民币",
                    unit="百万元",
                    role="as_of",
                ),
            ],
        )
        child = TableGrid(
            id="CHILD",
            page=2,
            evidence=[{}],
            columns=[TableGridColumn(index=0)],
        )

        _inherit_continuation_headers(child, parent)

        self.assertEqual("2025", child.columns[0].period["year"])
        self.assertEqual("合并", child.columns[0].scope)
        self.assertEqual("人民币", child.columns[0].currency)
        self.assertEqual("百万元", child.columns[0].unit)

    def test_pdf_note_column_and_merged_scope_header_bind_by_column_group(self):
        def word(text, x, y, width=80):
            return {
                "text": text,
                "bbox": [x, y, x + width, y + 14],
                "confidence": 0.94,
            }

        words = [
            word("合并及公司资产负债表", 280, 30, 240),
            word("2025年12月31日", 290, 60, 120),
            word("（除特别注明外，金额单位为人民币百万元）", 200, 75, 400),
            word("合并", 300, 95, 50),
            word("公司", 500, 95, 50),
            word("2025年", 290, 115, 70),
            word("2024年", 390, 115, 70),
            word("2025年", 490, 115, 70),
            word("2024年", 590, 115, 70),
            word("附注", 195, 135, 50),
            word("12月31日", 290, 135, 80),
            word("12月31日", 390, 135, 80),
            word("12月31日", 490, 135, 80),
            word("12月31日", 590, 135, 80),
            word("货币资金", 60, 170, 90),
            word("8/56(1)", 195, 170, 50),
            word("42,923", 290, 170, 70),
            word("38,461", 390, 170, 70),
            word("39,397", 490, 170, 70),
            word("34,378", 590, 170, 70),
            word("定期存款", 60, 200, 80),
            word("10", 205, 200, 30),
            word("293,964", 290, 200, 70),
            word("282,458", 390, 200, 70),
            word("284,999", 490, 200, 70),
            word("273,457", 590, 200, 70),
            word("债权投资", 60, 230, 80),
            word("12", 205, 230, 30),
            word("256,913", 290, 230, 70),
            word("274,891", 390, 230, 70),
            word("252,346", 490, 230, 70),
            word("267,531", 590, 230, 70),
        ]
        page = _page(
            120,
            "合并及公司资产负债表",
            words=words,
        )
        page.visual_table_evidence = [{"horizontal": 5, "vertical": 4}]

        tables, _ = build_table_grids([page])

        self.assertEqual(1, len(tables))
        table = tables[0]
        self.assertEqual("note_reference", table.columns[0].role)
        self.assertEqual(
            ["合并", "合并", "母公司", "母公司"],
            [column.scope for column in table.columns[1:]],
        )
        composite = [
            cell for cell in table.rows[0].cells
            if cell.column == 0
        ]
        self.assertEqual(["8/56(1)"], [cell.raw_text for cell in composite])
        self.assertEqual(
            ["8", "56(1)"],
            list(row_note_reference(table, 0).references),
        )

    def test_shared_scope_is_projected_to_note_fact_evidence(self):
        table = TableGrid(
            id="GNOTE-SHARED",
            page=10,
            title="保险服务收入",
            statement_type="附注",
            scope=SHARED_SCOPE,
            currency="人民币",
            unit="元",
            note_reference="36",
            evidence=[{
                "note_reference": "36",
                "applicable_scopes": ["合并", "母公司"],
            }],
            columns=[TableGridColumn(
                index=0,
                header_texts=["2025年度"],
                period={"year": "2025", "kind": "flow"},
                scope=SHARED_SCOPE,
                role="flow",
                currency="人民币",
                unit="元",
                status="header_bound",
            )],
            rows=[TableGridRow(
                index=0,
                label="合计",
                cells=[TableGridCell(
                    row=0,
                    column=0,
                    raw_text="100",
                    normalized_value=Decimal("100"),
                    amount_kind="explicit",
                    method="pdf-text",
                    confidence=0.94,
                )],
            )],
        )

        facts, _, _ = facts_from_note_tables(
            [table],
            [],
            terminology=None,
            entity="issuer",
            document_sha256="hash",
            default_year="2025",
        )

        self.assertEqual(1, len(facts))
        self.assertEqual(SHARED_SCOPE, facts[0].scope)
        self.assertEqual(
            ["合并", "母公司"],
            facts[0].evidence["applicable_scopes"],
        )

    def test_single_entity_document_infers_one_explicit_scope_for_notes(self):
        words = [
            _word("农银人寿资产负债表", 280, 30, 220),
            _word("2025年12月31日", 300, 70, 120),
            _word("2024年12月31日", 450, 70, 120),
            _word("货币资金", 60, 110, 90),
            _word("100", 300, 110, 60),
            _word("90", 450, 110, 60),
            _word("债权投资", 60, 140, 90),
            _word("200", 300, 140, 60),
            _word("180", 450, 140, 60),
            _word("资产总计", 60, 170, 90),
            _word("300", 300, 170, 60),
            _word("270", 450, 170, 60),
        ]
        page = _page(1, "农银人寿资产负债表", words=words)
        page.visual_table_evidence = [{"horizontal": 4, "vertical": 3}]

        result = GenericExtractionPipeline(terminology=None).run(
            pages=[page],
            source={"sha256": "hash"},
            meta={
                "company": "农银人寿",
                "profile_currency": "人民币",
                "profile_unit": "千元",
            },
        )

        self.assertTrue(result.diagnostics["grid"]["single_entity_scope_inferred"])
        self.assertEqual(SINGLE_ENTITY_SCOPE, result.tables[0].scope)
        self.assertTrue(result.facts)
        self.assertEqual(
            {SINGLE_ENTITY_SCOPE},
            {fact.scope for fact in result.facts},
        )
        self.assertEqual({SINGLE_ENTITY_SCOPE}, _main_scopes(result.facts))

        note_page = _page(
            2,
            "财务报表附注\n1.货币资金\n合计 100 90",
            words=[
                _word("财务报表附注", 230, 20, 220),
                _word("1.货币资金", 60, 55, 150),
                _word("2025年12月31日", 300, 90, 120),
                _word("2024年12月31日", 450, 90, 120),
                _word("合计", 60, 130, 60),
                _word("100", 300, 130, 60),
                _word("90", 450, 130, 60),
            ],
        )
        note_page.visual_table_evidence = [{"horizontal": 4, "vertical": 3}]
        note_facts, _ = extract_note_facts(
            pages=[note_page],
            note_page_numbers=[2],
            main_facts=result.facts,
            meta={
                "company": "农银人寿",
                "year": "2025",
                "profile_currency": "人民币",
                "profile_unit": "千元",
            },
            source={"sha256": "hash"},
            terminology=None,
        )
        self.assertTrue(note_facts)
        self.assertEqual(
            {SINGLE_ENTITY_SCOPE},
            {fact.scope for fact in note_facts},
        )


if __name__ == "__main__":
    unittest.main()
