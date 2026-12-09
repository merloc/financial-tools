import unittest
from decimal import Decimal

from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.table_relations import evaluate_table_relations


def _fact(
    fact_id,
    value,
    *,
    table_id,
    statement="资产负债表",
    source_type="GENERIC_TABLE",
    role="reported_amount",
    row=0,
    label="货币资金",
    note_reference="9",
    table_title="货币资金",
):
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=10 if statement != "附注" else 20,
        location=f"{table_id}:{row}:1",
        entity="issuer",
        scope="合并",
        concept_id="bs-cash",
        period=Period("as_of", as_of="2025-12-31", restatement="original"),
        measure_role=role,
        currency="人民币",
        unit="百万元",
        source_type=source_type,
        source_path=(table_id,),
        evidence={
            "raw_label": label,
            "statement_type": statement,
            "table_id": table_id,
            "table_title": table_title,
            "row_index": row,
            "column_index": 1,
            "row_role": "total" if role == "note_total" else "item",
            "note_reference": note_reference,
        },
    )


def _report(facts):
    return evaluate_table_relations(
        FactBook(FactCollection(facts)), source_id="src", source_name="sample.pdf",
    )


class R613NoteTargetTests(unittest.TestCase):
    def test_main_row_can_match_note_detail_when_no_total_exists(self):
        main = _fact("main", 100, table_id="MAIN-BS")
        detail = _fact(
            "detail", 100, table_id="NOTE-9", statement="附注",
            source_type="CITED_NOTE", role="note_detail", label="库存现金",
        )
        report = _report([main, detail])

        usage = report.main_note_usage_ledger[0]
        self.assertEqual("resolved", usage["resolution_status"])
        self.assertEqual("note_detail", usage["note_measure_role"])
        self.assertEqual("passed", usage["comparison_status"])
        self.assertEqual("note_detail", report.main_note_checks[0]["note_measure_role"])

    def test_note_total_is_preferred_over_detail_for_same_concept(self):
        main = _fact("main", 100, table_id="MAIN-BS")
        detail = _fact(
            "detail", 100, table_id="NOTE-9", statement="附注",
            source_type="CITED_NOTE", role="note_detail", label="库存现金",
        )
        total = _fact(
            "total", 100, table_id="NOTE-9", statement="附注",
            source_type="CITED_NOTE", role="note_total", row=2, label="合计",
        )
        report = _report([main, detail, total])

        usage = report.main_note_usage_ledger[0]
        self.assertEqual("note_total", usage["note_measure_role"])
        self.assertEqual(["total"], usage["candidate_fact_ids"])

    def test_note_internal_total_infers_components_from_same_column(self):
        detail_a = _fact(
            "detail-a", 40, table_id="NOTE-9", statement="附注",
            source_type="CITED_NOTE", role="note_detail", row=0, label="库存现金",
        )
        detail_b = _fact(
            "detail-b", 60, table_id="NOTE-9", statement="附注",
            source_type="CITED_NOTE", role="note_detail", row=1, label="银行存款",
        )
        total = _fact(
            "total", 100, table_id="NOTE-9", statement="附注",
            source_type="CITED_NOTE", role="note_total", row=2, label="合计",
        )
        report = _report([detail_a, detail_b, total])

        row = report.note_internal_sum_checks[0]
        self.assertEqual("passed", row["status"])
        self.assertEqual("inferred", row["component_source"])
        self.assertEqual(
            {detail_a.id, detail_b.id}, set(row["component_fact_ids"]),
        )
        self.assertEqual(1, report.summary["note_sum_checked_count"])
        self.assertEqual(1, report.summary["note_sum_passed_count"])

    def test_note_subtotal_is_preferred_when_total_is_absent(self):
        main = _fact("main", 100, table_id="MAIN-BS")
        detail = _fact(
            "detail", 100, table_id="NOTE-9", statement="附注",
            source_type="CITED_NOTE", role="note_detail", label="库存现金",
        )
        subtotal = _fact(
            "subtotal", 100, table_id="NOTE-9", statement="附注",
            source_type="CITED_NOTE", role="note_subtotal", row=1, label="小计",
        )
        report = _report([main, detail, subtotal])

        usage = report.main_note_usage_ledger[0]
        self.assertEqual("note_subtotal", usage["note_measure_role"])
        self.assertEqual(["subtotal"], usage["candidate_fact_ids"])


if __name__ == "__main__":
    unittest.main()
