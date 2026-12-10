import unittest
from decimal import Decimal

from audit_core.contracts.document import PendingAmount
from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.table_relations import evaluate_table_relations


def _fact(
    fact_id,
    table_id,
    *,
    concept="bs-cash",
    statement="资产负债表",
    source_type="GENERIC_TABLE",
    note_reference="9",
):
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount="100",
        value=Decimal("100"),
        page=10 if table_id.startswith("MAIN") else 20,
        location=f"{table_id}:0:1",
        entity="issuer",
        scope="合并",
        concept_id=concept,
        period=Period("as_of", as_of="2025-12-31", restatement="original"),
        measure_role="note_total" if statement == "附注" else "reported_amount",
        currency="人民币",
        unit="百万元",
        source_type=source_type,
        source_path=(table_id,),
        evidence={
            "raw_label": "合计" if statement == "附注" else "货币资金",
            "statement_type": statement,
            "table_id": table_id,
            "table_title": "货币资金",
            "row_index": 0,
            "column_index": 1,
            "row_role": "total" if statement == "附注" else "item",
            "note_reference": note_reference,
        },
    )


def _pending(table_id, reasons, statement):
    return PendingAmount(
        table_id=table_id,
        page=30,
        row=1,
        column=1,
        label="未绑定金额",
        raw_amount="12",
        reasons=list(reasons),
        evidence={"statement_type": statement},
    )


class R613DataQualityTests(unittest.TestCase):
    def test_binding_gaps_are_counted_independently_of_note_relations(self):
        main = _fact("main", "MAIN-BS")
        note = _fact("note", "NOTE-9", statement="附注", source_type="CITED_NOTE")
        pending = [
            _pending("MAIN-BS", ["period_unbound", "unit_unbound"], "资产负债表"),
            _pending("NOTE-9", ["concept_unknown"], "附注"),
            _pending("OTHER-1", ["invalid_amount"], "未知表格"),
        ]
        report = evaluate_table_relations(
            FactBook(FactCollection(
                [main, note],
                pending=pending,
                diagnostics={
                    "evidence_projection": {
                        "generic": {"amount_cell_count": 4},
                        "note": {"amount_cell_count": 2},
                    },
                },
            )),
            source_id="src",
            source_name="sample.pdf",
        )

        summary = report.amount_binding_gap_summary
        self.assertEqual(5, summary["binding_worklist_count"])
        self.assertEqual(2, summary["binding_worklist_bound_count"])
        self.assertEqual(3, summary["binding_worklist_gap_count"])
        self.assertEqual(0.6, summary["binding_worklist_gap_rate"])
        self.assertEqual("facts_plus_pending", summary["binding_worklist_denominator"])
        self.assertEqual(5, summary["amount_cell_count"])
        self.assertEqual(
            "binding_worklist_legacy_alias", summary["amount_cell_count_scope"],
        )
        self.assertEqual(2, summary["bound_amount_cell_count"])
        self.assertEqual(3, summary["binding_gap_count"])
        self.assertEqual(0.6, summary["binding_gap_rate"])
        self.assertEqual(6, summary["unique_amount_cell_count"])
        self.assertEqual(
            "diagnostics.evidence_projection",
            summary["unique_amount_cell_count_source"],
        )
        self.assertEqual("ok", summary["unique_amount_cell_count_status"])
        self.assertEqual(1, summary["main_binding_gap_count"])
        self.assertEqual(1, summary["note_binding_gap_count"])
        self.assertEqual(1, summary["unknown_binding_gap_count"])
        self.assertEqual({
            "period_unbound": 1,
            "unit_unbound": 1,
            "concept_unknown": 1,
            "invalid_amount": 1,
        }, summary["reason_counts"])
        self.assertNotIn(
            "amount_binding",
            {row["kind"] for row in report.relation_gap_ledger},
        )
        self.assertEqual("incomplete", summary["status"])
        rows = report.amount_binding_gaps
        self.assertEqual(["main", "note", "unknown"], [row["domain"] for row in rows])
        self.assertEqual(["period_unbound", "unit_unbound"], rows[0]["reasons"])

    def test_data_completeness_exposes_zero_values_as_invalid(self):
        empty = evaluate_table_relations(
            FactBook(FactCollection([])), source_id="src", source_name="empty.pdf",
        )
        completeness = empty.data_completeness
        self.assertEqual(0, completeness["total_fact_count"])
        self.assertEqual("invalid", completeness["fact_status"])
        self.assertEqual("not_applicable", completeness["main_hierarchy_status"])
        self.assertEqual("not_applicable", completeness["note_hierarchy_status"])
        self.assertEqual("not_applicable", completeness["main_note_status"])
        self.assertEqual("invalid", completeness["overall_status"])
        self.assertEqual("invalid", empty.amount_binding_gap_summary["status"])
        self.assertIsNone(
            empty.amount_binding_gap_summary["unique_amount_cell_count"],
        )
        self.assertEqual(
            "not_recorded",
            empty.amount_binding_gap_summary["unique_amount_cell_count_status"],
        )

    def test_data_completeness_reports_main_note_and_pending_domains(self):
        main = _fact("main", "MAIN-BS")
        note = _fact("note", "NOTE-9", statement="附注", source_type="CITED_NOTE")
        report = evaluate_table_relations(
            FactBook(FactCollection(
                [main, note],
                pending=[_pending("NOTE-9", ["concept_unknown"], "附注")],
            )),
            source_id="src",
            source_name="sample.pdf",
        )

        completeness = report.data_completeness
        self.assertEqual(2, completeness["total_fact_count"])
        self.assertEqual(1, completeness["main_fact_count"])
        self.assertEqual(1, completeness["note_fact_count"])
        self.assertEqual(1, completeness["note_pending_count"])
        self.assertEqual(1, completeness["note_table_count"])
        self.assertEqual("incomplete", completeness["fact_status"])
        self.assertEqual("incomplete", completeness["overall_status"])
        self.assertIn(
            "data_completeness", report.summary,
        )
        self.assertEqual(2, report.summary["total_fact_count"])

    def test_data_completeness_marks_missing_main_note_demand_not_applicable(self):
        main = _fact("main", "MAIN-BS", note_reference="")
        report = evaluate_table_relations(
            FactBook(FactCollection([main])),
            source_id="src",
            source_name="sample.pdf",
        )

        completeness = report.data_completeness
        self.assertNotEqual("invalid", completeness["main_note_status"])
        self.assertEqual("not_applicable", completeness["main_note_status"])


if __name__ == "__main__":
    unittest.main()
