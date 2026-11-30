import ast
import unittest
from decimal import Decimal
from pathlib import Path

from audit_core.contracts.document import DocumentPage
from audit_core.extractor.notes import discover_note_heads, extract_note_facts, extract_note_tables
from audit_core.facts import AmountFact, Period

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
        evidence={"statement_type": "资产负债表", "note_reference": "1", "raw_label": "货币资金"},
    )


class Phase3NoteExtractionTests(unittest.TestCase):
    def test_note_tables_are_discovered_with_scope_note_number_and_total_roles(self):
        page = _note_page()
        tables, heads, diagnostics = extract_note_tables(
            [page], [10], fallback_scope="unknown", default_currency="人民币", default_unit="百万元"
        )
        self.assertEqual(1, len(heads))
        self.assertEqual("1", heads[0].reference)
        self.assertEqual("货币资金", heads[0].title)
        self.assertEqual("合并", heads[0].scope)
        self.assertEqual(1, len(tables))
        self.assertEqual(2, len(tables[0].columns))
        self.assertEqual([2024, 2023], [int(item.period["year"]) for item in tables[0].columns])
        self.assertEqual("generic_note_extractor", diagnostics["producer"])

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
        self.assertTrue(all(item.evidence["note_reference"] == "1" for item in totals))
        linked = [item for item in totals if item.evidence.get("note_links")]
        self.assertEqual(1, len(linked))
        self.assertEqual("main-cash-2024", linked[0].evidence["note_links"][0]["main_fact_id"])
        self.assertEqual(1, diagnostics["linked_main_fact_count"])
        self.assertEqual(2, diagnostics["internal_component_group_count"])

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
        self.assertTrue(any(head.reference == "1" and head.title == "子公司"
                            and head.parent_title == "长期股权投资" for head in heads))
        self.assertTrue(any(head.reference == "1" and head.scope == "母公司"
                            for head in heads if head.page == 11 and head.title == "长期股权投资"))

    def test_generic_note_extractor_does_not_import_legacy_analysis_modules(self):
        forbidden = {
            "analysis_engine", "report_adapters", "note_reconciliation",
            "audit_core.note_resolution", "migration.legacy_note_fact_producer",
        }
        imported = set()
        tree = ast.parse((ROOT / "audit_core" / "extractor" / "notes.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        self.assertFalse(forbidden & imported, forbidden & imported)
        production = ast.parse(
            (ROOT / "application" / "processing_service.py").read_text(encoding="utf-8")
        )
        production_imports = set()
        for node in ast.walk(production):
            if isinstance(node, ast.Import):
                production_imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                production_imports.add(node.module)
        forbidden_production = {
            "migration.legacy_note_fact_producer", "note_reconciliation", "analysis_engine",
            "report_adapters",
        }
        self.assertFalse(forbidden_production & production_imports,
                         forbidden_production & production_imports)


if __name__ == "__main__":
    unittest.main()
