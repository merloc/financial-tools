import unittest
from decimal import Decimal

from audit_core.contracts.document import DocumentPage, TableRegion
from audit_core.facts import AmountFact, Period
from audit_core.extraction.regions import DeterministicRegionProvider, region_for_bbox, regions_for_page
from audit_core.extractor.grid import grid_from_region, load_grammar
from audit_core.extractor.notes import discover_note_heads, extract_note_facts, extract_note_tables


def _word(text, x0, y0, width=90, height=14, confidence=0.94):
    return {"text": text, "bbox": [x0, y0, x0 + width, y0 + height], "confidence": confidence}


def _table_band(title, y, rows, x=70, number_x=480):
    words = [
        _word(title, x, y, 220, 18),
        _word("项目", x, y + 30, 60),
        _word("2025年", number_x, y + 30, 70),
        _word("2024年", number_x + 150, y + 30, 70),
    ]
    for index, (label, current, prior) in enumerate(rows):
        row_y = y + 60 + index * 28
        words.extend([
            _word(label, x, row_y, 120),
            _word(current, number_x, row_y, 70),
            _word(prior, number_x + 150, row_y, 70),
        ])
    return words


class DeterministicRegionTests(unittest.TestCase):
    def test_same_page_two_table_bands_are_distinct_regions(self):
        words = [
            *_table_band("资产负债表", 20, [("货币资金", "1,200", "1,100"), ("资产总计", "2,000", "1,900")]),
            *_table_band("利润表", 300, [("营业收入", "800", "700"), ("净利润", "120", "100")]),
        ]
        page = DocumentPage(
            page_number=1, width=1000, height=620, method="pdf-text", confidence=0.95,
            raw="资产负债表 利润表", visual_table_evidence=[{"horizontal": 6, "vertical": 4}],
            words=words,
        )
        regions = DeterministicRegionProvider().detect(page)
        self.assertEqual(2, len(regions))
        self.assertLess(regions[0].bbox[3], regions[1].bbox[1])
        grammar = load_grammar()[0]
        first, reason = grid_from_region(page, regions[0], grammar)
        self.assertEqual("", reason)
        self.assertIsNotNone(first)
        self.assertEqual(regions[0].id, first.evidence[0]["region_id"])
        self.assertEqual(regions[0].id, first.rows[0].cells[0].region_id)

    def test_region_selection_and_roundtrip(self):
        region = TableRegion("REG-1", 1, [0, 0, 100, 100], "table_region", 0.8,
                             "deterministic", {"numeric_rows": 3})
        self.assertEqual(region.to_dict(), TableRegion.from_dict(region.to_dict()).to_dict())
        selected = region_for_bbox([region], [10, 20, 80, 90])
        self.assertEqual("REG-1", selected.id)
        page = DocumentPage(page_number=1, geometry={"table_regions": [region.to_dict()]})
        self.assertEqual(["REG-1"], [item.id for item in regions_for_page(page)])


class UnnumberedNoteTests(unittest.TestCase):
    def _page(self):
        words = [
            _word("财务报表附注", 220, 20, 180, 20),
            _word("货币资金", 70, 70, 120, 18),
            _word("2025年12月31日", 450, 100, 120),
            _word("2024年12月31日", 620, 100, 120),
            _word("项目", 70, 130, 60),
            _word("期末余额", 450, 130, 90),
            _word("期初余额", 620, 130, 90),
            _word("银行存款", 70, 165, 100), _word("1,000", 450, 165, 70),
            _word("900", 620, 165, 70),
            _word("现金", 70, 195, 80), _word("20", 450, 195, 70),
            _word("10", 620, 195, 70),
            _word("合计", 70, 225, 60), _word("1,020", 450, 225, 70),
            _word("910", 620, 225, 70),
        ]
        return DocumentPage(
            page_number=10, width=1000, height=360, method="pdf-text", confidence=0.94,
            raw="财务报表附注 货币资金", visual_table_evidence=[{"horizontal": 4, "vertical": 2}],
            words=words,
        )

    def test_unnumbered_heading_becomes_note_head_and_table(self):
        page = self._page()
        heads = discover_note_heads([page], [10], fallback_scope="合并")
        self.assertEqual(1, len(heads))
        self.assertEqual("", heads[0].reference)
        self.assertEqual("candidate", heads[0].identity.status)
        self.assertTrue(heads[0].physical_reference.startswith("AUTO-"))
        self.assertEqual("货币资金", heads[0].title)
        self.assertEqual("unnumbered_title", heads[0].scope_basis)
        tables, _, diagnostics = extract_note_tables(
            [page], [10], fallback_scope="合并",
            default_currency="人民币", default_unit="百万元",
        )
        self.assertEqual(1, diagnostics["note_table_count"])
        self.assertEqual(1, len(tables))
        main_fact = AmountFact(
            id="main-cash", document_sha256="hash", raw_amount="1,020", value=Decimal("1020"),
            page=1, location="main", entity="test", scope="合并", concept_id="bs-cash",
            period=Period("as_of", as_of="2025-12-31"), measure_role="reported_amount",
            currency="人民币", unit="百万元", source_type="GENERIC_TABLE",
            source_path=("MAIN",), method="pdf-text", confidence=0.95,
            evidence={"statement_type": "资产负债表", "raw_label": "货币资金"},
        )
        facts, _ = extract_note_facts(
            pages=[page], note_page_numbers=[10], main_facts=[main_fact],
            meta={"company": "test", "profile_currency": "人民币", "profile_unit": "百万元"},
            source={"sha256": "hash"},
        )
        self.assertGreaterEqual(len(facts), 3)


if __name__ == "__main__":
    unittest.main()
