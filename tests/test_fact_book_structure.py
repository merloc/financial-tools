import unittest
from decimal import Decimal

from audit_core.facts import (
    AmountFact,
    FactCollection,
    FactReadiness,
    Period,
    READINESS_OBSERVED,
    READINESS_STRUCTURE,
)
from audit_core.organizer.fact_book import FactBook, normalize_raw_label


def _fact(
    fact_id,
    value,
    *,
    row,
    column=1,
    label="明细",
    readiness=None,
):
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=10,
        location=f"T1:{row}:{column}",
        entity="issuer",
        scope="合并",
        concept_id="",
        period=Period("unknown"),
        measure_role="reported_amount",
        currency="",
        unit="",
        source_type="GENERIC_TABLE",
        source_path=("T1",),
        evidence={
            "raw_label": label,
            "statement_type": "未知表格",
            "table_id": "T1",
            "row_index": row,
            "column_index": column,
        },
        readiness=readiness,
    )


class FactBookStructureTests(unittest.TestCase):
    def test_structure_table_and_raw_label_indexes_are_stable(self):
        first = _fact("f1", 100, row=1, label=" 合计 ")
        second = _fact("f2", 40, row=2)
        book = FactBook(FactCollection([second, first]))

        self.assertEqual(("f1", "f2"), tuple(
            fact.id for fact in book.facts_in_column("T1", 1)
        ))
        self.assertEqual(("f2",), tuple(
            fact.id for fact in book.facts_in_row("T1", 2)
        ))
        self.assertEqual(("f1",), tuple(
            fact.id for fact in book.facts_at_structure("T1", 1, 1)
        ))
        self.assertEqual(("f2", "f1"), tuple(
            fact.id for fact in book.facts_in_table("T1")
        ))
        self.assertIn(normalize_raw_label("合计"), book.by_raw_label)
        self.assertEqual(("f1",), tuple(
            fact.id for fact in book.by_raw_label["合计"]
        ))

    def test_readiness_views_only_return_facts_with_required_capabilities(self):
        structure = FactReadiness(
            level=READINESS_STRUCTURE,
            field_status={"value": "bound"},
            missing_fields=("concept_id",),
            structure_ready=True,
            semantic_ready=False,
            rule_ready=False,
        )
        observed = FactReadiness(
            level=READINESS_OBSERVED,
            field_status={"value": "bound"},
            missing_fields=("table_id",),
            structure_ready=False,
            semantic_ready=False,
            rule_ready=False,
        )
        structure_fact = _fact("structure", 1, row=1, readiness=structure)
        observed_fact = _fact("observed", 2, row=2, readiness=observed)
        complete_fact = _fact("complete", 3, row=3)
        complete_fact = AmountFact.from_dict({
            **complete_fact.to_dict(),
            "concept_id": "cash",
            "scope": "合并",
            "currency": "人民币",
            "unit": "百万元",
            "period": {
                "kind": "as_of",
                "as_of": "2025-12-31",
                "start_date": "",
                "end_date": "",
                "restatement": "unknown",
            },
            "evidence": {
                **complete_fact.evidence,
                "statement_type": "资产负债表",
            },
        })
        book = FactBook(FactCollection([
            structure_fact, observed_fact, complete_fact,
        ]))

        self.assertEqual(
            {"structure", "complete"},
            {fact.id for fact in book.structure_ready_facts()},
        )
        self.assertEqual(
            {"complete"},
            {fact.id for fact in book.semantic_ready_facts()},
        )
        self.assertEqual(
            {"complete"},
            {fact.id for fact in book.rule_ready_facts()},
        )


if __name__ == "__main__":
    unittest.main()
