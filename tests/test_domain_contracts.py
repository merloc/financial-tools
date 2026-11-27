import unittest
from decimal import Decimal

from audit_core.facts import AmountFact, CandidateDecision, Period, ReferenceTarget, facts_from_records
from audit_core.extraction.models import Table, TableCell, TableColumn
from audit_core.extraction.note_tree import NoteNode, build_note_tree
from audit_core.extraction.tables import table_from_rows
from audit_core.reconciliation import ReconciliationResult, build_acquisition_result, build_reconciliation_result


class DomainContractTests(unittest.TestCase):
    def test_explicit_fact_target_and_decision_contracts(self):
        period = Period("as_of", as_of="2024-12-31", restatement="original")
        target = ReferenceTarget("hash", "insurer", "合并", "资产负债表", "cash", period,
                                 ("54", "1"), "carrying_amount", "人民币", "百万元")
        fact = AmountFact("fact-1", "hash", "1,000", Decimal(1000), 253, "cell:1:2", "insurer",
                          "合并", "cash", period, "carrying_amount", "人民币", "百万元",
                          "CITED_NOTE", ("54", "1"))
        decision = CandidateDecision(fact.id, {"scope": "MATCH"}, (), True)
        self.assertEqual("1000", fact.to_dict()["value"])
        self.assertIsInstance(AmountFact.from_dict(fact.to_dict()), AmountFact)
        self.assertIsInstance(CandidateDecision.from_dict(decision.to_dict()), CandidateDecision)
        self.assertEqual(target.reference_path, ("54", "1"))

    def test_note_tree_returns_explicit_nodes(self):
        node = build_note_tree([{"ref": (54, 1), "scope": "公司", "title": "货币资金",
                                 "page_number": 10, "start": 3, "end": 9}])[0]
        self.assertIsInstance(node, NoteNode)
        self.assertEqual(["54", "1"], node["path"])
        self.assertEqual(["54"], node.parent_path)
        self.assertIsInstance(NoteNode.from_dict(node.to_dict()), NoteNode)

    def test_table_contracts_are_stable_and_serializable(self):
        head = {"ref": (8, None), "scope": "合并", "title": "货币资金", "page_number": 20,
                "start": 1, "end": 8, "page": {"method": "pdf-text", "confidence": 0.9}}
        rows = [{"years": ["2024", "2023"], "values": [Decimal(10), Decimal(9)],
                 "tokens": ["10", "9"], "columns": [0, 1], "period_types": ["balance", "balance"],
                 "header": ["2024年", "2023年"], "role": "carrying_amount", "label": "现金",
                 "page": 20, "method": "pdf-text", "confidence": 0.9, "bboxes": [None, None]}]
        table = table_from_rows(head, rows)
        self.assertIsInstance(table, Table)
        self.assertIsInstance(table.columns[0], TableColumn)
        self.assertIsInstance(table.cells[0], TableCell)
        self.assertIsInstance(Table.from_dict(table.to_dict()), Table)

    def test_reconciliation_result_consumes_domain_inputs(self):
        fact = facts_from_records([{"id": "r1", "normalized_value": "10", "raw_amount": "10",
                                   "statement": "资产负债表", "period": "2024", "scope": "合并",
                                   "standard_concept": "cash", "currency": "人民币", "unit": "百万元"}],
                                  {"id": "s", "name": "s.pdf", "company": "insurer",
                                   "diagnostics": {"input": {"sha256": "hash"}}})[0]
        check = {"id": "check-1", "status": "一致", "engine": "自动筛查"}
        result = build_reconciliation_result(
            {"id": "s", "name": "s.pdf", "status": "done", "company": "insurer",
             "diagnostics": {"input": {"sha256": "hash"}}},
            [check], facts=[fact], generated_version="1.0.18")
        self.assertIsInstance(result, ReconciliationResult)
        self.assertEqual("COMPLETED", result.status)
        self.assertEqual("10", result.to_dict()["facts"][0]["value"])
        acquisition = build_acquisition_result({"id": "s", "name": "s.pdf", "status": "done"}, facts=[fact])
        self.assertEqual("ACQUISITION_ONLY", acquisition.status)
        self.assertEqual([], acquisition.checks)


if __name__ == "__main__":
    unittest.main()
