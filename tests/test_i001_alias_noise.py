import unittest
from pathlib import Path

from audit_core.contracts.document import TableGrid, TableGridRow
from audit_core.extractor.context_rules import ContextRuleEngine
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


if __name__ == "__main__":
    unittest.main()
