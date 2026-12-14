import unittest
from decimal import Decimal

from audit_core.contracts.document import TableGrid, TableGridCell, TableGridColumn, TableGridRow
from audit_core.extractor.facts import amount_cells_from_table, facts_from_cells
from audit_core.facts import (
    AmountFact,
    FactCollection,
    FactReadiness,
    Period,
    READINESS_STRUCTURE,
    fact_is_rule_ready,
)
from audit_core.organizer.fact_book import FactBook


def _table(labels, *, columns=None):
    return TableGrid(
        id="T1",
        page=10,
        title="未识别表格",
        statement_type="未知表格",
        columns=columns or [TableGridColumn(index=0)],
        rows=[
            TableGridRow(
                index=index,
                label=label,
                cells=[TableGridCell(
                    row=index,
                    column=0,
                    raw_text="100",
                    normalized_value=100,
                    amount_kind="explicit",
                    confidence=0.9,
                    method="pdf-text",
                    label_source="pdf-text",
                    amount_source="pdf-text",
                )],
            )
            for index, label in enumerate(labels)
        ],
        source_method="pdf-text",
        confidence=0.9,
    )


class FactReadinessTests(unittest.TestCase):
    def test_review_amount_without_semantics_becomes_structure_ready_fact(self):
        table = _table(["未知项目"])
        cells, pending = amount_cells_from_table(table)
        facts = facts_from_cells(cells, "hash", tables=[table])

        self.assertEqual(1, len(facts))
        self.assertEqual([], pending)
        self.assertEqual("", facts[0].concept_id)
        self.assertEqual(READINESS_STRUCTURE, facts[0].readiness.level)
        self.assertTrue(facts[0].readiness.structure_ready)
        self.assertFalse(facts[0].readiness.rule_ready)
        self.assertIn("period", facts[0].readiness.missing_fields)
        self.assertIn("concept_id", facts[0].readiness.missing_fields)

    def test_unparseable_amount_stays_pending(self):
        table = _table(["未知项目"])
        table.rows[0].cells[0].normalized_value = None
        table.rows[0].cells[0].amount_kind = "missing"
        cells, pending = amount_cells_from_table(table)
        facts = facts_from_cells(cells, "hash", tables=[table])

        self.assertEqual([], facts)
        self.assertEqual(1, len(pending))
        self.assertIn("invalid_amount", pending[0].reasons)

    def test_legacy_fact_without_readiness_remains_readable(self):
        fact = AmountFact(
            id="f", document_sha256="hash", raw_amount="100", value=Decimal("100"),
            page=1, location="table:T:row:1:column:1", entity="issuer",
            scope="合并", concept_id="cash",
            period=Period("as_of", as_of="2025-12-31"),
            measure_role="reported_amount", currency="人民币", unit="百万元",
            source_type="GENERIC_TABLE", source_path=("T", "row:1", "column:1"),
            evidence={
                "statement_type": "资产负债表",
                "table_id": "T",
                "row_index": 1,
                "column_index": 1,
            },
        )
        restored = AmountFact.from_dict(fact.to_dict())
        self.assertIsNone(restored.readiness)
        self.assertTrue(fact_is_rule_ready(restored))

    def test_explicit_readiness_roundtrips_and_factbook_keeps_all_rows(self):
        readiness = FactReadiness(
            level=READINESS_STRUCTURE,
            field_status={"value": "bound"},
            missing_fields=("concept_id",),
            structure_ready=True,
            semantic_ready=False,
            rule_ready=False,
        )
        fact = AmountFact(
            id="f", document_sha256="hash", raw_amount="100", value=Decimal("100"),
            page=1, location="table:T:row:1:column:1", entity="issuer",
            scope="unknown", concept_id="", period=Period("unknown"),
            measure_role="reported_amount", currency="", unit="",
            source_type="GENERIC_TABLE", evidence={"table_id": "T"},
            readiness=readiness,
        )
        restored = AmountFact.from_dict(fact.to_dict())
        self.assertEqual(readiness, restored.readiness)
        book = FactBook(FactCollection([restored]))
        self.assertEqual((restored,), book.facts)


if __name__ == "__main__":
    unittest.main()
