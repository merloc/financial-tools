import unittest

from audit_core.contracts.document import (
    DocumentPage,
    TableGridRow,
)
from audit_core.extractor import GenericExtractionPipeline
from audit_core.extractor.grid import _infer_row_hierarchy, build_table_grids


def _word(text, x0, y0, width=90, height=14, confidence=0.95):
    return {"text": text, "bbox": [x0, y0, x0 + width, y0 + height], "confidence": confidence}


class StubTerminology:
    def match(self, label, statement=None, industry=None):
        names = {
            "货币资金": ("bs-cash", "货币资金"),
            "资产总计": ("bs-assets", "资产总计"),
            "负债合计": ("bs-liabilities", "负债合计"),
            "短期借款": ("bs-short-loan", "短期借款"),
        }
        if label not in names:
            return []
        term_id, name = names[label]
        return [{"id": term_id, "standard_name": name, "match_score": 1.0}]


def _statement_words(title, top, rows, years=("2024年", "2023年"), scope="合并"):
    words = [
        _word(title, 240, top, 260, 22),
        _word("单位：人民币百万元", 380, top + 35, 210, 14),
        _word("项目", 70, top + 80, 60, 14),
        _word(years[0], 480, top + 80, 70, 14),
        _word(years[1], 630, top + 80, 70, 14),
        _word(scope, 480, top + 105, 60, 14),
    ]
    for offset, (label, first, comparative) in enumerate(rows):
        y = top + 140 + offset * 35
        words.extend([
            _word(label, 70, y, 120, 14), _word(first, 480, y, 70, 14),
            _word(comparative, 630, y, 70, 14),
        ])
    return words


class Phase3TableRecoveryTests(unittest.TestCase):
    def test_row_hierarchy_preserves_explicit_child_group_without_guessing_wrapped_rows(self):
        rows = [
            TableGridRow(index=0, label="职工薪酬", label_x=62.0),
            TableGridRow(index=1, label="其中：工资及奖金", label_x=71.7),
            TableGridRow(index=2, label="社保及其他福利", label_x=99.2),
            TableGridRow(index=3, label="物业及设备支出", label_x=62.0),
            TableGridRow(index=4, label="的金融资产", label_x=90.0),
        ]

        _infer_row_hierarchy(rows)

        self.assertIsNone(rows[0].parent_row)
        self.assertEqual(0, rows[1].parent_row)
        self.assertEqual(0, rows[2].parent_row)
        self.assertIsNone(rows[3].parent_row)
        self.assertIsNone(rows[4].parent_row)

    def test_single_page_recovers_two_distinct_statement_tables(self):
        first = _statement_words(
            "合并资产负债表", 30,
            [("货币资金", "1,200", "1,100"), ("资产总计", "2,000", "1,900"),
             ("负债合计", "1,000", "950")],
        )
        second = _statement_words(
            "合并利润表", 350,
            [("短期借款", "300", "280"), ("资产总计", "2,000", "1,900"),
             ("负债合计", "1,000", "950")],
        )
        page = DocumentPage(page_number=1, width=1000, height=760, method="pdf-text",
                            confidence=0.95, raw="合并资产负债表 合并利润表",
                            visual_table_evidence=[{"horizontal": 5, "vertical": 4}],
                            words=[*first, *second])
        tables, diagnostics = build_table_grids([page])
        self.assertEqual(2, len(tables), diagnostics)
        self.assertEqual(sorted(["资产负债表", "利润表"]),
                         sorted(table.statement_type for table in tables))
        self.assertEqual([1], diagnostics["multi_table_pages"])

    def test_continuation_inherits_header_scope_unit_and_period(self):
        page_one = DocumentPage(
            page_number=1, width=1000, height=500, method="pdf-text", confidence=0.95,
            raw="合并资产负债表", visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
            words=_statement_words(
                "合并资产负债表", 30,
                [("货币资金", "1,200", "1,100"), ("资产总计", "2,000", "1,900"),
                 ("负债合计", "1,000", "950")],
            ),
        )
        page_two_words = [
            _word("合并资产负债表（续）", 240, 20, 320, 22),
            _word("短期借款", 70, 90, 100, 14), _word("300", 480, 90, 70, 14),
            _word("300", 630, 90, 70, 14),
            _word("资产总计", 70, 125, 100, 14), _word("2,000", 480, 125, 70, 14),
            _word("2,000", 630, 125, 70, 14),
            _word("负债合计", 70, 160, 100, 14), _word("1,000", 480, 160, 70, 14),
            _word("1,000", 630, 160, 70, 14),
        ]
        page_two = DocumentPage(page_number=2, width=1000, height=400, method="pdf-text",
                                confidence=0.95, raw="合并资产负债表（续）",
                                visual_table_evidence=[{"horizontal": 3, "vertical": 2}],
                                words=page_two_words)
        result = GenericExtractionPipeline(StubTerminology()).run(
            pages=[page_one, page_two], source={"sha256": "hash"}
        )
        self.assertEqual(2, len(result.tables))
        child = next(table for table in result.tables if table.page == 2)
        self.assertIsNotNone(child.continuation_of)
        self.assertEqual(["2024", "2023"],
                         [column.period.get("year") for column in child.columns])
        self.assertEqual("合并", child.scope)
        self.assertEqual("人民币", child.currency)
        self.assertEqual("百万元", child.unit)
        self.assertEqual("structure_recovered", child.status)
        child_facts = [fact for fact in result.facts if fact.evidence.get("table_id") == child.id]
        self.assertEqual(6, len(child_facts))
        self.assertEqual({"2024-12-31", "2023-12-31"},
                         {fact.period.as_of for fact in child_facts})

    def test_restatement_is_bound_per_column_not_globally(self):
        words = [
            _word("合并资产负债表", 240, 20, 260, 22),
            _word("单位：人民币百万元", 380, 55, 210, 14),
            _word("项目", 70, 90, 60, 14),
            _word("2024年", 480, 90, 70, 14),
            _word("2023年", 630, 90, 70, 14),
            _word("合并", 480, 115, 60, 14),
            _word("重述", 620, 115, 50, 14),
            _word("货币资金", 70, 145, 100, 14), _word("1,200", 480, 145, 70, 14),
            _word("1,100", 630, 145, 70, 14),
            _word("资产总计", 70, 180, 100, 14), _word("2,000", 480, 180, 70, 14),
            _word("1,900", 630, 180, 70, 14),
            _word("负债合计", 70, 215, 100, 14), _word("1,000", 480, 215, 70, 14),
            _word("950", 630, 215, 70, 14),
        ]
        page = DocumentPage(page_number=1, width=1000, height=350, method="pdf-text",
                            confidence=0.95, raw="合并资产负债表",
                            visual_table_evidence=[{"horizontal": 4, "vertical": 3}], words=words)
        result = GenericExtractionPipeline(StubTerminology()).run(pages=[page], source={"sha256": "hash"})
        table = result.tables[0]
        self.assertEqual("unknown", table.columns[0].period.get("restatement"))
        self.assertEqual("restated", table.columns[1].period.get("restatement"))
        restated_facts = [
            fact for fact in result.facts if fact.evidence.get("column_index") == 1
        ]
        self.assertEqual(3, len(restated_facts))
        self.assertTrue(all(fact.evidence["restatement"] == "restated" for fact in restated_facts))

    def test_note_column_is_citation_metadata_and_row_hierarchy_is_explicit(self):
        words = [
            _word("合并资产负债表", 240, 20, 260, 22),
            _word("单位：人民币百万元", 380, 55, 210, 14),
            _word("附注", 180, 90, 50, 14), _word("项目", 250, 90, 60, 14),
            _word("2024年", 480, 90, 70, 14), _word("2023年", 630, 90, 70, 14),
            _word("合并", 480, 115, 60, 14),
            _word("货币资金", 70, 145, 100, 14), _word("1", 195, 145, 20, 14),
            _word("1,200", 480, 145, 70, 14), _word("1,100", 630, 145, 70, 14),
            _word("其中：受限资金", 100, 180, 120, 14), _word("2", 195, 180, 20, 14),
            _word("200", 480, 180, 70, 14), _word("180", 630, 180, 70, 14),
            _word("资产总计", 70, 215, 100, 14), _word("3", 195, 215, 20, 14),
            _word("2,000", 480, 215, 70, 14), _word("1,900", 630, 215, 70, 14),
        ]
        page = DocumentPage(page_number=1, width=1000, height=350, method="pdf-text",
                            confidence=0.95, raw="合并资产负债表",
                            visual_table_evidence=[{"horizontal": 4, "vertical": 4}], words=words)
        result = GenericExtractionPipeline(StubTerminology()).run(pages=[page], source={"sha256": "hash"})
        table = result.tables[0]
        self.assertEqual("note_reference", table.columns[0].role)
        self.assertEqual(6, len(result.amount_cells))
        self.assertEqual(6, len(result.facts))
        self.assertEqual([], result.pending_items)
        self.assertEqual(
            4, sum(fact.readiness.semantic_ready for fact in result.facts)
        )
        self.assertEqual(
            2, sum(not fact.concept_id for fact in result.facts)
        )
        self.assertEqual("1", result.facts[0].evidence["note_reference"])
        restricted = next(row for row in table.rows if row.label == "其中：受限资金")
        self.assertEqual(1, restricted.level)
        self.assertEqual(0, restricted.parent_row)

    def test_explicit_profile_hint_only_fills_unambiguous_missing_term(self):
        class HintTerminology:
            def match(self, label, statement=None, industry=None):
                return []

        words = _statement_words(
            "合并资产负债表", 20,
            [("专项储备", "100", "90"), ("资产总计", "2,000", "1,900"),
             ("负债合计", "1,000", "950")],
        )
        page = DocumentPage(page_number=1, width=1000, height=420, method="pdf-text",
                            confidence=0.95, raw="合并资产负债表",
                            visual_table_evidence=[{"horizontal": 4, "vertical": 3}], words=words)
        hints = {"资产负债表": {"专项储备": {"id": "bs-special-reserve",
                                               "standard_name": "专项储备"}}}
        result = GenericExtractionPipeline(HintTerminology(), profile_hints=hints).run(
            pages=[page], source={"sha256": "hash"}
        )
        fact = next(item for item in result.facts if item.evidence["raw_label"] == "专项储备")
        self.assertEqual("bs-special-reserve", fact.concept_id)
        self.assertEqual("profile_hint", fact.evidence["concept_match_basis"])

        class AmbiguousTerminology:
            def match(self, label, statement=None, industry=None):
                if label == "专项储备":
                    return [{"id": "a", "standard_name": "专项储备A", "match_basis": "alias"},
                            {"id": "b", "standard_name": "专项储备B", "match_basis": "alias"}]
                return StubTerminology().match(label, statement, industry)

        ambiguous = GenericExtractionPipeline(AmbiguousTerminology(), profile_hints=hints).run(
            pages=[page], source={"sha256": "hash"}
        )
        fact = next(item for item in ambiguous.facts if item.evidence["raw_label"] == "专项储备")
        self.assertEqual("", fact.concept_id)
        self.assertIn("concept_ambiguous", fact.evidence["binding_reasons"])
        self.assertFalse(fact.readiness.semantic_ready)

    def test_fact_metadata_includes_hierarchy_and_source_geometry(self):
        words = _statement_words(
            "合并资产负债表", 20,
            [("货币资金", "1,200", "1,100"), ("资产总计", "2,000", "1,900"),
             ("负债合计", "1,000", "950")],
        )
        page = DocumentPage(page_number=1, width=1000, height=420, method="pdf-text",
                            confidence=0.95, raw="合并资产负债表",
                            visual_table_evidence=[{"horizontal": 4, "vertical": 3}], words=words)
        result = GenericExtractionPipeline(StubTerminology()).run(
            pages=[page], source={"sha256": "hash"}
        )
        fact = result.facts[0]
        for key in (
            "raw_label", "statement_type", "table_id", "table_title", "row_index",
            "column_index", "column_headers", "restatement", "note_reference", "bbox",
            "source_text", "page_method", "period", "concept_name", "concept_match_basis",
            "row_level", "parent_row", "parent_label",
        ):
            self.assertIn(key, fact.evidence)
        self.assertEqual("人民币", fact.currency)
        self.assertEqual("百万元", fact.unit)
        self.assertEqual("合并", fact.scope)
        self.assertIsNotNone(fact.page)
        self.assertIsNotNone(fact.evidence["bbox"])

    def test_low_density_prose_is_rejected_as_table(self):
        words = [_word("合并资产负债表", 240, 20, 260, 22)]
        for index in range(20):
            words.append(_word(f"说明文字第{index}行", 70, 60 + index * 20, 180, 14))
        for index, y in enumerate((470, 500, 530)):
            words.append(_word(f"项目{index}", 70, y, 100, 14))
            words.append(_word(str(100 + index), 480, y, 70, 14))
            words.append(_word(str(90 + index), 630, y, 70, 14))
        page = DocumentPage(page_number=1, width=1000, height=600, method="pdf-text",
                            confidence=0.95, raw="合并资产负债表", words=words)
        tables, diagnostics = build_table_grids([page])
        self.assertEqual([], tables)
        self.assertIn(diagnostics["rejected_pages"][0]["reason"],
                      {"low_numeric_ratio", "too_few_numeric_rows",
                       "too_few_data_columns", "no_aligned_columns"})


if __name__ == "__main__":
    unittest.main()
