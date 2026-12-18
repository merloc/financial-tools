import unittest
from decimal import Decimal

from audit_core.contracts.document import (
    DocumentPage,
    TableGrid,
    TableGridColumn,
)
from audit_core.extraction.amounts import detect_currency_unit
from audit_core.extractor.headers import bind_header
from audit_core.extractor.grammar import load_grammar
from audit_core.extractor.note_locator import resolve_note_pages
from audit_core.extractor.notes import (
    _main_scopes,
    extract_note_facts,
)
from audit_core.extractor.structure_tree import build_document_structure
from audit_core.facts import AmountFact, Period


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


if __name__ == "__main__":
    unittest.main()
