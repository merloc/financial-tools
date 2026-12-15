import unittest
from pathlib import Path

from audit_core.contracts.document import TableGrid, TableGridRow
from audit_core.contracts.document import TableGridCell, TableGridColumn
from audit_core.extractor.context_rules import ContextRuleEngine
from audit_core.extractor.facts import amount_cells_from_table
from audit_core.extractor.facts import facts_from_cells
from audit_core.semantics.terminology import TerminologyStore


ROOT = Path(__file__).resolve().parents[1]


class I001AliasNoiseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.terminology = TerminologyStore.load(
            ROOT / "config" / "terminology.default.json",
            ROOT / "config" / "terminology.overrides.json",
        )
        cls.context = ContextRuleEngine.load()

    def test_safe_aliases_resolve_without_review(self):
        expected = {
            "投资活动使用的现金流量净额": "cf-investing-net-cash",
            "营业收入合计": "pl-revenue",
            "保险服务收入合计": "pl-insurance-revenue",
            "保险服务费用小计": "pl-insurance-service-expense",
            "摊回保险服务费用小计": "pl-reinsurance-service-expense-recovery",
            "营业总支出": "pl-operating-expenses",
            "现金及现金等价物的年末余额": "cf-ending-cash",
            "现金及现金等价物的年初余额": "cf-beginning-cash",
            "权益法下不可转损益的其他综合收益":
                "pl-oci-equity-method-nonreclassifiable",
            "承保财务损失": "pl-insurance-finance-result",
            "在损益中确认的保险合同金融变动额":
                "pl-insurance-finance-result",
            "现金及现金等价物期末余额": "cf-ending-cash",
            "减：现金及现金等价物期初余额": "cf-beginning-cash",
        }
        for label, concept_id in expected.items():
            matches = self.terminology.match(label, None, "保险")
            self.assertEqual([concept_id], [item["id"] for item in matches], label)
            self.assertFalse(matches[0]["requires_review"], label)

    def test_noise_labels_are_non_concepts(self):
        table = TableGrid(id="t", page=1, title="", statement_type="附注", rows=[])
        labels = (
            "2025年12月31日",
            "单位：人民币百万元",
            "(除另有列明外，金額均以人民幣千元列示)",
            "At",
            "(以港元列示)(Expressed in Hong Kong dollars)",
            "美元",
            "$’000千元",
            "2025年度财务报表附注（续）",
        )
        for label in labels:
            self.assertIsNone(
                self.context.binding(
                    table, TableGridRow(index=0, label=label), set()
                ),
                label,
            )

    def test_noise_rows_never_become_amount_cells(self):
        table = TableGrid(
            id="noise",
            page=1,
            title="",
            statement_type="附注",
            columns=[TableGridColumn(
                index=0,
                period={"year": "2025", "kind": "as_of", "restatement": "unknown"},
                scope="合并",
                role="as_of",
                currency="人民币",
                unit="元",
                status="header_bound",
            )],
            rows=[
                TableGridRow(index=0, label="2025年12月31日", cells=[TableGridCell(
                    row=0, column=0, raw_text="20251231", normalized_value=20251231,
                    amount_kind="explicit", method="pdf-text", confidence=0.95,
                )]),
                TableGridRow(index=1, label="营业收入合计", cells=[TableGridCell(
                    row=1, column=0, raw_text="100", normalized_value=100,
                    amount_kind="explicit", method="pdf-text", confidence=0.95,
                )]),
            ],
        )
        cells, _ = amount_cells_from_table(table, self.terminology, industry="保险")
        self.assertEqual(["营业收入合计"], [cell.label for cell in cells])
        self.assertEqual("pl-revenue", cells[0].concept_id)

    def test_overlapping_tables_do_not_duplicate_identical_evidence(self):
        def table(table_id, *, page=1, title="利润表"):
            return TableGrid(
                id=table_id, page=page, title=title, statement_type="利润表",
                columns=[TableGridColumn(
                    index=0,
                    period={"year": "2025", "kind": "flow", "restatement": "unknown"},
                    scope="合并", role="flow", currency="人民币", unit="元",
                    status="header_bound",
                )],
                rows=[TableGridRow(index=0, label="营业收入合计", cells=[TableGridCell(
                    row=0, column=0, raw_text="100", normalized_value=100,
                    amount_kind="explicit", method="pdf-text", confidence=0.95,
                    label_source="pdf-text", amount_source="pdf-text",
                )])],
            )
        tables = [table("a"), table("b")]
        cells = []
        for item in tables:
            item_cells, _ = amount_cells_from_table(item, self.terminology, industry="保险")
            cells.extend(item_cells)
        facts = facts_from_cells(cells, "hash", "test", tables)
        self.assertEqual(1, len(facts))
        self.assertEqual("pl-revenue", facts[0].concept_id)

    def test_cross_page_duplicate_prefers_titled_statement_evidence(self):
        def table(table_id, *, page, title):
            return TableGrid(
                id=table_id, page=page, title=title, statement_type="利润表",
                columns=[TableGridColumn(
                    index=0,
                    period={"year": "2025", "kind": "flow", "restatement": "unknown"},
                    scope="合并", role="flow", currency="人民币", unit="元",
                    status="header_bound",
                )],
                rows=[TableGridRow(index=0, label="营业收入合计", cells=[TableGridCell(
                    row=0, column=0, raw_text="100", normalized_value=100,
                    amount_kind="explicit", method="pdf-text", confidence=0.95,
                    label_source="pdf-text", amount_source="pdf-text",
                )])],
            )
        tables = [
            table("untitled", page=252, title=""),
            table("titled", page=119, title="合并利润表"),
        ]
        cells = []
        for item in tables:
            item_cells, _ = amount_cells_from_table(item, self.terminology, industry="保险")
            cells.extend(item_cells)
        facts = facts_from_cells(cells, "hash", "test", tables)
        self.assertEqual(1, len(facts))
        self.assertEqual("titled", facts[0].evidence["table_id"])


if __name__ == "__main__":
    unittest.main()
