import ast
import json
import unittest
from pathlib import Path

from audit_core.contracts.document import DocumentPage, GenericExtractionResult
from audit_core.extractor import GenericExtractionPipeline
from audit_core.extractor.headers import classify_statement
from audit_core.extractor.grid import _data_groups, build_table_grids, visual_lines
from audit_core.extractor.facts import row_note_reference

ROOT = Path(__file__).resolve().parents[1]


def _word(text, x0, y0, width=100, height=14, confidence=0.95):
    return {"text": text, "bbox": [x0, y0, x0 + width, y0 + height], "confidence": confidence}


class StubTerminology:
    def match(self, label, statement=None, industry=None):
        names = {"货币资金": ("cash", "货币资金"), "资产总计": ("assets", "资产总计"),
                 "负债合计": ("liabilities", "负债合计"), "营业收入": ("revenue", "营业收入")}
        if label not in names:
            return []
        term_id, name = names[label]
        return [{"id": term_id, "standard_name": name, "match_score": 1.0}]


class GenericExtractionTests(unittest.TestCase):
    def test_report_running_footer_with_page_number_is_metadata_not_data(self):
        words = [
            _word("合并利润表", 250, 30, 240, 20),
            _word("项目", 70, 80, 60, 12),
            _word("2025年度", 480, 80, 70, 12),
            _word("2024年度", 630, 80, 70, 12),
            _word("营业收入", 70, 130, 110, 14),
            _word("1,000", 480, 130, 70, 14),
            _word("900", 630, 130, 70, 14),
            _word("二零二五年年报|财务报告", 400, 760, 180, 14),
            _word("91", 620, 760, 30, 14),
        ]
        page = DocumentPage(
            page_number=93,
            raw="合并利润表",
            width=1000,
            height=800,
            method="pdf-text",
            confidence=0.95,
            words=words,
        )
        grammar = json.loads(
            (ROOT / "config" / "generic_table_grammar.json").read_text(
                encoding="utf-8",
            )
        )

        groups = _data_groups(visual_lines(page, grammar), grammar)

        self.assertEqual(["营业收入"], [label for _line, label in groups])

    def test_date_plus_amount_row_is_not_dropped_as_table_header(self):
        words = [
            _word("合并资产负债表", 250, 30, 240, 20),
            _word("项目", 70, 80, 60, 12),
            _word("2025年12月31日", 430, 80, 120, 12),
            _word("2024年12月31日", 570, 80, 120, 12),
            _word("2024年9月26日", 70, 130, 120, 14),
            _word("2034年9月26日", 200, 130, 120, 14),
            _word("2.15%", 330, 130, 60, 14),
            _word("35,000", 480, 130, 70, 14),
            _word("35,000", 630, 130, 70, 14),
        ]
        page = DocumentPage(
            page_number=1,
            raw="合并资产负债表",
            width=1000,
            height=300,
            method="pdf-text",
            confidence=0.95,
            words=words,
        )
        grammar = json.loads(
            (ROOT / "config" / "generic_table_grammar.json").read_text(
                encoding="utf-8",
            )
        )

        groups = _data_groups(visual_lines(page, grammar), grammar)

        self.assertEqual(1, len(groups))
        group, label = groups[0]
        self.assertIn("2024年9月26日", label)
        self.assertEqual(
            ["2.15", "35,000", "35,000"],
            [token["raw"] for token in group.numeric_tokens],
        )

    def test_statement_classification_is_title_anchored_not_keyword_substring(self):
        cases = {
            "2025年12月31日合并资产负债表（续）": "资产负债表",
            "2025年度公司现金流量表": "现金流量表",
            "2025年度合并股东权益变动表": "股东权益变动表",
            "2025年度财务报表附注（续）": "附注",
            "46. 现金流量表补充资料": "附注",
            "45. 现金流量表项目注释": "附注",
            "利润表项目2025年2024年变动幅度主要变动原因": "未知表格",
            "8.0%，主要是受市场利率变化的影响。现金流量表": "未知表格",
            "十五、资产负债表日后事项": "未知表格",
            "(1) 在本集团利润表中支出的所得税如下：": "未知表格",
            "本公司使用链梯法模型评估股票增值权在资产负债表日的公允价值。": "未知表格",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, classify_statement(text))

    def test_adjacent_9_8pt_amount_rows_and_headers_remain_separate(self):
        words = [
            _word("合并利润表", 250, 30, 240, 20),
            _word("单位：人民币百万元", 380, 60, 220, 12),
            _word("项目", 70, 82, 60, 12),
            _word("2025年12月31日", 430, 82, 120, 12),
            _word("2024年12月31日", 570, 82, 120, 12),
            _word("保险服务收入", 70, 120, 110, 10),
            _word("1,200", 480, 120, 70, 10),
            _word("保险服务费用", 70, 129.8, 110, 10),
            _word("800", 480, 129.8, 70, 10),
            _word("投资回报", 70, 139.6, 80, 10),
            _word("400", 480, 139.6, 70, 10),
        ]
        page = DocumentPage(
            page_number=1, raw="合并利润表", width=1000, height=841.89,
            method="pdf-text", confidence=0.95, words=words,
        )
        grammar = json.loads((ROOT / "config" / "generic_table_grammar.json").read_text(encoding="utf-8"))
        lines = visual_lines(page, grammar)
        groups = _data_groups(lines, grammar)
        self.assertEqual(
            ["保险服务收入", "保险服务费用", "投资回报"],
            [label for _line, label in groups],
        )
        self.assertFalse(any("2025年12月31日" in label for _line, label in groups))
        self.assertFalse(any("单位" in label for _line, label in groups))

    def test_prior_total_label_does_not_replace_a_current_row_label(self):
        words = [
            _word("合并资产负债表", 250, 30, 240, 20),
            _word("项目", 70, 62, 60, 12),
            _word("2025年", 480, 62, 70, 12),
            _word("2024年", 630, 62, 70, 12),
            _word("合计", 70, 94, 60, 12),
            _word("保险服务收入", 70, 118, 110, 12),
            _word("1,200", 480, 118, 70, 12),
            _word("900", 630, 118, 70, 12),
            _word("保险服务费用", 70, 140, 110, 12),
            _word("800", 480, 140, 70, 12),
            _word("600", 630, 140, 70, 12),
            _word("其他资产", 70, 162, 80, 12),
            _word("100", 480, 162, 70, 12),
            _word("90", 630, 162, 70, 12),
        ]
        page = DocumentPage(
            page_number=1, raw="合并资产负债表", width=1000, height=841.89,
            method="pdf-text", confidence=0.95, words=words,
        )
        grammar = json.loads((ROOT / "config" / "generic_table_grammar.json").read_text(encoding="utf-8"))
        groups = _data_groups(visual_lines(page, grammar), grammar)
        labels = [label for _line, label in groups]
        self.assertIn("保险服务收入", labels)
        self.assertIn("保险服务费用", labels)
        self.assertNotIn("合计保险服务收入", labels)

    def test_coordinate_grid_binds_period_scope_unit_and_facts(self):
        words = [
            _word("合并资产负债表", 250, 40, 240, 22),
            _word("单位：人民币百万元", 380, 75, 220, 14),
            _word("项目", 70, 110, 70, 14),
            _word("2024年", 480, 110, 70, 14),
            _word("2023年", 630, 110, 70, 14),
            _word("合并", 200, 140, 70, 14),
            _word("货币资金", 70, 190, 110, 14), _word("1,200", 480, 190, 70, 14), _word("1,100", 630, 190, 70, 14),
            _word("资产总计", 70, 230, 110, 14), _word("2,000", 480, 230, 70, 14), _word("1,900", 630, 230, 70, 14),
            _word("负债合计", 70, 270, 110, 14), _word("1,000", 480, 270, 70, 14), _word("950", 630, 270, 70, 14),
        ]
        page = DocumentPage(page_number=1, raw="合并资产负债表", width=1000, height=700,
                            method="pdf-text", confidence=0.95, words=words,
                            visual_table_evidence=[{"horizontal": 5, "vertical": 3}])
        result = GenericExtractionPipeline(StubTerminology()).run(
            pages=[page], source={"sha256": "source-hash"}, meta={"company": "test-issuer"}
        )
        self.assertEqual(1, len(result.tables))
        table = result.tables[0]
        self.assertEqual("资产负债表", table.statement_type)
        self.assertEqual("人民币", table.currency)
        self.assertEqual("百万元", table.unit)
        self.assertEqual(["2024", "2023"], [column.period.get("year") for column in table.columns])
        self.assertEqual(6, len(result.facts))
        self.assertEqual(6, len(result.amount_cells))
        self.assertEqual([], result.pending_items)
        self.assertIsInstance(result.facts[0].to_dict()["period"], dict)
        self.assertEqual("as_of", result.facts[0].period.kind)
        self.assertEqual("2024-12-31", result.facts[0].period.as_of)
        self.assertEqual("GENERIC_TABLE", result.facts[0].source_type)
        self.assertIn(table.id, result.facts[0].source_path)
        self.assertTrue(result.facts[0].evidence["label_source"])
        self.assertTrue(result.facts[0].evidence["amount_source"])
        self.assertTrue(result.facts[0].evidence["region_id"])

    def test_headerless_amounts_enter_factbook_without_dimensions(self):
        words = [
            _word("项目", 70, 40, 60, 14),
            _word("货币资金", 70, 90, 110, 14), _word("1,200", 480, 90, 70, 14), _word("1,100", 630, 90, 70, 14),
            _word("资产总计", 70, 130, 110, 14), _word("2,000", 480, 130, 70, 14), _word("1,900", 630, 130, 70, 14),
            _word("负债合计", 70, 170, 110, 14), _word("1,000", 480, 170, 70, 14), _word("950", 630, 170, 70, 14),
        ]
        page = DocumentPage(page_number=2, width=1000, height=500, method="pdf-text",
                            confidence=0.95, words=words)
        result = GenericExtractionPipeline(StubTerminology()).run(
            pages=[page], source={"sha256": "source-hash"},
        )
        self.assertEqual(1, len(result.tables))
        self.assertEqual(6, len(result.facts))
        self.assertEqual([], result.pending_items)
        self.assertTrue(all(fact.readiness.structure_ready for fact in result.facts))
        self.assertTrue(all(not fact.readiness.rule_ready for fact in result.facts))
        self.assertTrue(all("period" in fact.readiness.missing_fields for fact in result.facts))
        self.assertTrue(all("unit" in fact.readiness.missing_fields for fact in result.facts))
        self.assertTrue(all(
            "statement_type" in fact.readiness.missing_fields for fact in result.facts
        ))

    def test_docx_table_rows_use_explicit_cells(self):
        pages = [
            DocumentPage(page_number=None, node_type="paragraph", text="合并利润表\n单位：人民币百万元", method="python-docx"),
            DocumentPage(None, node_type="table_row", table_index=0, row_index=0,
                         cells=["项目", "2024年度", "2023年度"], method="python-docx"),
            DocumentPage(None, node_type="table_row", table_index=0, row_index=1,
                         cells=["合并", "合并", ""], method="python-docx"),
            DocumentPage(None, node_type="table_row", table_index=0, row_index=2,
                         cells=["营业收入", "1,000", "900"], method="python-docx"),
            DocumentPage(None, node_type="table_row", table_index=0, row_index=3,
                         cells=["营业收入", "1,000", "900"], method="python-docx"),
            DocumentPage(None, node_type="table_row", table_index=0, row_index=4,
                         cells=["营业收入", "1,000", "900"], method="python-docx"),
        ]
        result = GenericExtractionPipeline(StubTerminology()).run(
            pages=pages, source={"sha256": "source-hash"},
        )
        self.assertEqual(1, len(result.tables))
        table = result.tables[0]
        self.assertEqual("利润表", table.statement_type)
        self.assertEqual(["2024", "2023"], [column.period.get("year") for column in table.columns])
        self.assertEqual(6, len(result.facts))
        self.assertEqual("flow", result.facts[0].period.kind)

    def test_result_contract_serializes_without_losing_structure(self):
        page = DocumentPage(page_number=3, raw="项目 2024年 2023年\n资产总计 100 90", width=600, height=300)
        tables, diagnostics = build_table_grids([page])
        self.assertGreaterEqual(diagnostics["pages_seen"], 1)
        result = GenericExtractionResult(pages=[page], tables=tables, diagnostics=diagnostics)
        serialized = result.to_dict()
        restored = GenericExtractionResult.from_dict(serialized)
        self.assertEqual(3, restored.pages[0].page_number)
        self.assertEqual([table.id for table in result.tables], [table.id for table in restored.tables])

    def test_main_statement_row_note_reference_is_bound_to_fact(self):
        words = [
            _word("合并资产负债表", 250, 40, 240, 22),
            _word("单位：人民币百万元", 380, 75, 220, 14),
            _word("附注", 180, 110, 60, 14),
            _word("项目", 180, 110, 70, 14),
            _word("2024年", 480, 110, 70, 14),
            _word("2023年", 630, 110, 70, 14),
            _word("货币资金", 70, 160, 70, 14), _word("1", 205, 160, 20, 14),
            _word("1,200", 480, 160, 70, 14), _word("1,100", 630, 160, 70, 14),
            _word("资产总计", 70, 200, 90, 14), _word("17", 205, 200, 20, 14),
            _word("2,000", 480, 200, 70, 14), _word("1,900", 630, 200, 70, 14),
            _word("负债合计", 70, 240, 90, 14), _word("24", 205, 240, 20, 14),
            _word("1,000", 480, 240, 70, 14), _word("950", 630, 240, 70, 14),
        ]
        page = DocumentPage(page_number=1, raw="合并资产负债表", width=1000, height=500,
                            method="pdf-text", confidence=0.95, words=words,
                            visual_table_evidence=[{"horizontal": 4, "vertical": 3}])
        result = GenericExtractionPipeline(StubTerminology()).run(pages=[page], source={"sha256": "hash"})
        self.assertTrue(result.facts)
        self.assertEqual("1", result.facts[0].evidence["note_reference"])

    def test_application_persists_generic_output_without_page_text(self):
        from application.processing_service import attach_generic_extraction
        page = DocumentPage(page_number=1, raw="项目 2024年 2023年\n资产总计 100 90", width=600, height=300)
        result = GenericExtractionPipeline(StubTerminology()).run(pages=[page])
        source = {"diagnostics": {}}
        attach_generic_extraction(source, result)
        self.assertNotIn("pages", source["generic_extraction"])
        self.assertIn("generic_tables", source)
        self.assertNotIn("generic_amount_facts", source)
        self.assertNotIn("generic_pending_items", source)
        self.assertEqual(result.diagnostics["pipeline_version"],
                         source["diagnostics"]["generic_extraction"]["pipeline_version"])

    def test_extractor_package_has_no_audit_engine_dependencies(self):
        forbidden = {
            "audit_core.organizer", "application", "presentation",
        }
        imported = set()
        for path in (ROOT / "audit_core" / "extractor").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
        self.assertFalse(forbidden & imported, forbidden & imported)

    def test_grammar_is_issuer_neutral_and_valid(self):
        grammar_path = ROOT / "config" / "generic_table_grammar.json"
        grammar = json.loads(grammar_path.read_text(encoding="utf-8"))
        self.assertEqual(1, grammar["schema_version"])
        self.assertGreaterEqual(grammar["table_signals"]["min_rows"], 3)
        self.assertNotIn("新华", grammar_path.read_text(encoding="utf-8"))
        self.assertNotIn("中国人寿", grammar_path.read_text(encoding="utf-8"))
        self.assertNotIn("友邦", grammar_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
