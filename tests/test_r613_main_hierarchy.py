import unittest
from decimal import Decimal

from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.table_relations import evaluate_table_relations


def _fact(
    value,
    row,
    *,
    column=1,
    role="item",
    parent_row=None,
    components=(),
    fact_id=None,
):
    return AmountFact(
        id=fact_id or f"fact-{row}-{column}",
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=10,
        location=f"MAIN-BS:{row}:{column}",
        entity="issuer",
        scope="合并",
        concept_id=f"concept-{row}",
        period=Period("as_of", as_of="2025-12-31", restatement="original"),
        measure_role="reported_amount",
        currency="人民币",
        unit="百万元",
        source_type="GENERIC_TABLE",
        source_path=("MAIN-BS",),
        evidence={
            "raw_label": "合计" if role == "total" else f"项目{row}",
            "statement_type": "资产负债表",
            "table_id": "MAIN-BS",
            "table_title": "资产负债表",
            "row_index": row,
            "column_index": column,
            "row_role": role,
            "parent_row": parent_row,
            "component_fact_ids": list(components),
        },
    )


def _evaluate(facts):
    return evaluate_table_relations(
        FactBook(FactCollection(facts)), source_id="src", source_name="sample.pdf",
    )


class R613MainHierarchyTests(unittest.TestCase):
    def test_main_total_infers_same_column_components(self):
        detail_a = _fact(40, 0)
        detail_b = _fact(60, 1)
        total = _fact(100, 2, role="total")
        report = _evaluate([detail_a, detail_b, total])

        row = report.table_total_checks[0]
        self.assertEqual("passed", row["status"])
        self.assertEqual("inferred", row["component_source"])
        self.assertEqual(
            {detail_a.id, detail_b.id}, set(row["component_fact_ids"]),
        )
        self.assertEqual(1, report.summary["table_total_checked_count"])
        self.assertEqual(1, report.summary["table_total_passed_count"])
        self.assertEqual(
            1, report.data_completeness["main_total_executed_count"],
        )

    def test_main_total_does_not_cross_columns(self):
        same_column = _fact(40, 0, column=1)
        other_column = _fact(60, 1, column=2)
        total = _fact(100, 2, column=1, role="total")
        report = _evaluate([same_column, other_column, total])

        row = report.table_total_checks[0]
        self.assertEqual("not_verifiable", row["status"])
        self.assertEqual("none", row["component_source"])
        self.assertEqual("component_missing", row["component_inference_reason"])

    def test_parent_rows_are_reduced_to_children_in_inferred_hierarchy(self):
        parent = _fact(100, 0, role="item", fact_id="parent")
        child_a = _fact(40, 1, parent_row=0, fact_id="child-a")
        child_b = _fact(60, 2, parent_row=0, fact_id="child-b")
        total = _fact(100, 3, role="total")
        report = _evaluate([parent, child_a, child_b, total])

        row = report.table_total_checks[0]
        self.assertEqual("passed", row["status"])
        self.assertEqual("inferred", row["component_source"])
        self.assertEqual({child_a.id, child_b.id}, set(row["component_fact_ids"]))
        self.assertNotIn(parent.id, row["component_fact_ids"])


if __name__ == "__main__":
    unittest.main()
