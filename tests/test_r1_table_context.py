import unittest

from audit_core.contracts.document import DocumentPage
from audit_core.extractor import GenericExtractionPipeline
from audit_core.extractor.grid import build_table_grids
from audit_core.extractor.structure_tree import build_document_structure


def _word(text, x0, y0, width=100, height=14, confidence=0.95):
    return {"text": text, "bbox": [x0, y0, x0 + width, y0 + height], "confidence": confidence}


class NoteTerminology:
    def match(self, label, statement=None, industry=None):
        names = {
            "营业收入": ("pl-revenue", "营业收入"),
            "营业支出": ("pl-operating-expenses", "营业支出"),
            "营业利润": ("pl-operating-profit", "营业利润"),
            "资产总计": ("assets", "资产总计"),
        }
        if label not in names:
            return []
        term_id, name = names[label]
        return [{
            "id": term_id,
            "standard_name": name,
            "match_score": 1.0,
            "statements": ["利润表"],
        }]


class R1TableContextTests(unittest.TestCase):
    def test_note_continuation_is_bound_before_fact_projection(self):
        heading = DocumentPage(
            page_number=252,
            raw="合并财务报表附注\n34.保险合同负债\n单位：人民币百万元",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("合并财务报表附注", 230, 15, 250, 18),
                _word("34.保险合同负债", 60, 40, 220, 22),
                _word("单位：人民币百万元", 380, 75, 220, 14),
            ],
        )
        continuation = DocumentPage(
            page_number=253,
            raw="2024年度 2023年度\n营业收入 100 90\n营业支出 60 50\n营业利润 40 40",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("2024年度", 480, 50, 80),
                _word("2023年度", 630, 50, 80),
                _word("营业收入", 70, 90), _word("100", 480, 90, 70), _word("90", 630, 90, 70),
                _word("营业支出", 70, 130), _word("60", 480, 130, 70), _word("50", 630, 130, 70),
                _word("营业利润", 70, 170), _word("40", 480, 170, 70), _word("40", 630, 170, 70),
            ],
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
        )
        navigation = {"targets": [{"name": "附注", "pages": [252, 253]}]}
        structure = build_document_structure(
            [heading, continuation],
            navigation=navigation,
            document_sha256="sha",
        )
        result = GenericExtractionPipeline(NoteTerminology()).run(
            pages=[heading, continuation],
            source={"sha256": "sha"},
            meta={"navigation": navigation},
        )

        note_table = next(table for table in result.tables if table.page == 253)
        self.assertEqual("附注", note_table.statement_type)
        self.assertEqual("note_continuation", note_table.context_kind)
        self.assertEqual("34", note_table.note_reference)
        self.assertEqual("保险合同负债", note_table.note_title)
        self.assertIn("34.保险合同负债", "".join(note_table.context_path))
        self.assertTrue(note_table.node_id)
        self.assertIn("note_continuation", {
            node["kind"] for node in result.document_structure["nodes"]
        })
        self.assertTrue(result.facts)
        self.assertTrue(all(
            fact.evidence["statement_type"] == "附注"
            for fact in result.facts
        ))
        self.assertTrue(all(
            fact.evidence["context_path"]
            and fact.evidence["note_reference"] == "34"
            for fact in result.facts
        ))
        self.assertNotIn("statement_inference", note_table.evidence[0])

    def test_main_statement_context_comes_from_explicit_title(self):
        words = [
            _word("合并利润表", 250, 40, 240, 22),
            _word("单位：人民币百万元", 380, 75, 220, 14),
            _word("项目", 70, 110, 70, 14),
            _word("2024年度", 480, 110, 80, 14),
            _word("2023年度", 630, 110, 80, 14),
            _word("营业收入", 70, 160), _word("100", 480, 160, 70), _word("90", 630, 160, 70),
            _word("营业支出", 70, 200), _word("60", 480, 200, 70), _word("50", 630, 200, 70),
            _word("资产总计", 70, 240), _word("40", 480, 240, 70), _word("40", 630, 240, 70),
        ]
        page = DocumentPage(
            page_number=119,
            raw="合并利润表\n单位：人民币百万元\n营业收入 100 90",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=words,
            visual_table_evidence=[{"horizontal": 5, "vertical": 3}],
        )
        structure = build_document_structure([page], document_sha256="sha")
        tables, _ = build_table_grids([page], structure=structure)

        self.assertEqual(1, len(tables))
        self.assertEqual("main_statement", tables[0].context_kind)
        self.assertEqual("利润表", tables[0].statement_type)
        self.assertEqual(["年度报告", "财务报告", "合并利润表"], tables[0].context_path)

    def test_untrusted_generic_note_target_does_not_capture_main_statement(self):
        words = [
            _word("合并利润表", 250, 40, 240, 22),
            _word("单位：人民币百万元", 380, 75, 220, 14),
            _word("2024年度", 480, 110, 80, 14),
            _word("2023年度", 630, 110, 80, 14),
            _word("营业收入", 70, 160), _word("100", 480, 160, 70), _word("90", 630, 160, 70),
            _word("营业支出", 70, 200), _word("60", 480, 200, 70), _word("50", 630, 200, 70),
            _word("资产总计", 70, 240), _word("40", 480, 240, 70), _word("40", 630, 240, 70),
        ]
        main = DocumentPage(
            page_number=119,
            raw="合并利润表\n单位：人民币百万元\n后附财务报表附注为本财务报表的组成部分",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=words,
            visual_table_evidence=[{"horizontal": 5, "vertical": 3}],
        )
        notes = DocumentPage(
            page_number=127,
            raw="财务报表附注\n1.公司基本情况",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("财务报表附注", 230, 20, 180, 18),
                _word("1.公司基本情况", 60, 60, 180, 18),
            ],
        )
        navigation = {
            "targets": [{
                "name": "附注",
                "pages": [119, 127],
                "status": "field_pending",
                "mapping_method": "generic_table_section",
            }],
        }
        structure = build_document_structure(
            [main, notes],
            navigation=navigation,
            document_sha256="sha",
        )
        tables, _ = build_table_grids([main, notes], structure=structure)

        self.assertEqual("main_statement", tables[0].context_kind)
        self.assertEqual("利润表", tables[0].statement_type)
        note_section = next(node for node in structure.nodes if node.kind == "note_section")
        self.assertEqual(127, note_section.page)

    def test_spaced_note_parent_and_child_override_chapter_running_header(self):
        first = DocumentPage(
            page_number=251,
            raw="54 公司财务报表项目附注\n(1) 货币资金\n2024年 2023年\n货币资金 100 90\n其他 20 10\n合计 120 100",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("54", 60, 20, 20, 18),
                _word("公司财务报表项目附注", 85, 20, 235, 18),
                _word("(1) 货币资金", 90, 55, 160, 18),
                _word("2024年", 480, 85, 70), _word("2023年", 630, 85, 70),
                _word("货币资金", 90, 120), _word("100", 480, 120, 70), _word("90", 630, 120, 70),
                _word("其他", 90, 150), _word("20", 480, 150, 70), _word("10", 630, 150, 70),
                _word("合计", 90, 180), _word("120", 480, 180, 70), _word("100", 630, 180, 70),
            ],
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
        )
        continuation = DocumentPage(
            page_number=252,
            raw="第十二节\n54 公司财务报表项目附注（续）\n(2) 其他应收款\n2024年 2023年\n应收租金 167 143\n押金 58 67\n其他 248 212",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("第十二节", 220, 10, 100, 16),
                _word("54", 60, 35, 20, 18),
                _word("公司财务报表项目附注（续）", 85, 35, 275, 18),
                _word("(2) 其他应收款", 90, 70, 180, 18),
                _word("2024年", 480, 100, 70), _word("2023年", 630, 100, 70),
                _word("应收租金", 90, 135), _word("167", 480, 135, 70), _word("143", 630, 135, 70),
                _word("押金", 90, 165), _word("58", 480, 165, 70), _word("67", 630, 165, 70),
                _word("其他", 90, 195), _word("248", 480, 195, 70), _word("212", 630, 195, 70),
            ],
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
        )
        navigation = {"targets": [{"name": "附注", "pages": [251, 252]}]}
        structure = build_document_structure(
            [first, continuation],
            navigation=navigation,
            document_sha256="sha",
        )
        tables, _ = build_table_grids([first, continuation], structure=structure)
        table = next(item for item in tables if item.page == 252)

        self.assertEqual("note_continuation", table.context_kind)
        self.assertEqual("54", table.note_reference)
        self.assertEqual("其他应收款", table.note_title)
        path = "".join(table.context_path)
        self.assertIn("54.公司财务报表项目附注", path)
        self.assertIn("其他应收款", path)
        self.assertNotIn("第十二节", path)

    def test_repeated_continuation_heading_on_one_page_gets_unique_node_ids(self):
        page = DocumentPage(
            page_number=30,
            raw="54 公司财务报表项目附注（续）\n(1) 项目一\n54 公司财务报表项目附注（续）\n(2) 项目二",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("54", 60, 35, 20, 18),
                _word("公司财务报表项目附注（续）", 85, 35, 275, 18),
                _word("(1) 项目一", 90, 70, 140, 18),
                _word("54", 60, 150, 20, 18),
                _word("公司财务报表项目附注（续）", 85, 150, 275, 18),
                _word("(2) 项目二", 90, 185, 140, 18),
            ],
        )
        navigation = {"targets": [{"name": "附注", "pages": [30]}]}

        structure = build_document_structure(
            [page],
            navigation=navigation,
            document_sha256="sha",
        )

        node_ids = [node.node_id for node in structure.nodes]
        self.assertEqual(len(node_ids), len(set(node_ids)))
        self.assertEqual(
            1,
            sum(node.kind == "note_continuation" for node in structure.nodes),
        )

    def test_note_chapter_index_page_does_not_start_note_section(self):
        main = DocumentPage(
            page_number=10,
            raw="合并利润表\n2025年度 2024年度\n营业收入 100 90\n营业支出 60 50\n营业利润 40 40",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("合并利润表", 250, 40, 240, 22),
                _word("2025年度", 480, 90, 80), _word("2024年度", 630, 90, 80),
                _word("营业收入", 70, 130), _word("100", 480, 130, 70), _word("90", 630, 130, 70),
                _word("营业支出", 70, 170), _word("60", 480, 170, 70), _word("50", 630, 170, 70),
                _word("营业利润", 70, 210), _word("40", 480, 210, 70), _word("40", 630, 210, 70),
            ],
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
        )
        index = DocumentPage(
            page_number=4,
            raw=(
                "目录\n审计报告 P1\n财务报表\n"
                "合并资产负债表 P5\n合并利润表 P7\n财务报表附注 P15"
            ),
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("目录", 50, 30, 50, 16),
                _word("审计报告", 60, 70, 100), _word("P1", 800, 70, 40),
                _word("合并资产负债表", 60, 110, 200), _word("P5", 800, 110, 40),
                _word("合并利润表", 60, 150, 150), _word("P7", 800, 150, 40),
                _word("财务报表附注", 60, 190, 180), _word("P15", 800, 190, 40),
            ],
        )
        notes = DocumentPage(
            page_number=20,
            raw="财务报表附注\n一、公司基本情况\n1.货币资金\n2025年 2024年\n货币资金 100 90\n其他 20 10\n合计 120 100",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=[
                _word("财务报表附注", 230, 20, 180, 18),
                _word("一、公司基本情况", 60, 55, 180, 18),
                _word("1.货币资金", 70, 90, 120, 18),
                _word("2025年", 480, 120, 70), _word("2024年", 630, 120, 70),
                _word("货币资金", 90, 155), _word("100", 480, 155, 70), _word("90", 630, 155, 70),
                _word("其他", 90, 185), _word("20", 480, 185, 70), _word("10", 630, 185, 70),
                _word("合计", 90, 215), _word("120", 480, 215, 70), _word("100", 630, 215, 70),
            ],
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
        )

        structure = build_document_structure(
            [index, main, notes],
            document_sha256="sha",
        )
        tables, _ = build_table_grids([index, main, notes], structure=structure)
        main_table = next(table for table in tables if table.page == 10)
        note_section = next(node for node in structure.nodes if node.kind == "note_section")

        self.assertEqual(20, note_section.page)
        self.assertEqual("main_statement", main_table.context_kind)

    def test_combined_and_company_columns_split_into_scope_blocks(self):
        words = [
            _word("合并及公司资产负债表", 220, 35, 300, 22),
            _word("单位：人民币百万元", 380, 70, 220, 14),
            _word("附注", 150, 100, 50, 14),
            _word("2025年", 420, 100, 70), _word("2024年", 520, 100, 70),
            _word("2025年", 650, 100, 70), _word("2024年", 750, 100, 70),
            _word("合并", 430, 130, 70), _word("公司", 660, 130, 70),
            _word("货币资金", 70, 170), _word("1", 160, 170, 20),
            _word("100", 420, 170, 70), _word("90", 520, 170, 70),
            _word("80", 650, 170, 70), _word("70", 750, 170, 70),
            _word("资产总计", 70, 210), _word("17", 160, 210, 20),
            _word("300", 420, 210, 70), _word("280", 520, 210, 70),
            _word("260", 650, 210, 70), _word("240", 750, 210, 70),
            _word("负债合计", 70, 250), _word("24", 160, 250, 20),
            _word("200", 420, 250, 70), _word("180", 520, 250, 70),
            _word("160", 650, 250, 70), _word("140", 750, 250, 70),
        ]
        page = DocumentPage(
            page_number=10,
            raw="合并及公司资产负债表",
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=words,
            visual_table_evidence=[{"horizontal": 5, "vertical": 5}],
        )
        structure = build_document_structure([page], document_sha256="sha")
        tables, _ = build_table_grids([page], structure=structure)

        self.assertEqual(1, len(tables))
        scopes = [
            column.scope for column in tables[0].columns
            if column.period.get("year")
        ]
        self.assertEqual(["合并", "合并", "母公司", "母公司"], scopes)

    def test_main_statement_tree_rejects_sentence_mentions(self):
        words = [
            _word("资产负债表日后事项", 180, 40, 260, 20),
            _word("本集团于资产负债表日按主要货币列示如下", 80, 80, 420, 16),
            _word("合并资产负债表", 220, 140, 260, 20),
            _word("2025年", 480, 180, 70), _word("2024年", 630, 180, 70),
            _word("货币资金", 70, 210), _word("100", 480, 210, 70), _word("90", 630, 210, 70),
            _word("资产总计", 70, 250), _word("300", 480, 250, 70), _word("280", 630, 250, 70),
            _word("负债合计", 70, 290), _word("200", 480, 290, 70), _word("180", 630, 290, 70),
        ]
        page = DocumentPage(
            page_number=30,
            raw=(
                "资产负债表日后事项\n"
                "本集团于资产负债表日按主要货币列示如下\n"
                "合并资产负债表"
            ),
            width=1000,
            height=700,
            method="pdf-text",
            confidence=0.95,
            words=words,
            visual_table_evidence=[{"horizontal": 4, "vertical": 3}],
        )

        structure = build_document_structure([page], document_sha256="sha")

        titles = [node.title for node in structure.of_kind("main_statement")]
        self.assertEqual(["合并资产负债表"], titles)


if __name__ == "__main__":
    unittest.main()
