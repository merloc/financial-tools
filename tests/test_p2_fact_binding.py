import unittest

from audit_core.contracts.document import TableGrid, TableGridCell, TableGridColumn, TableGridRow
from audit_core.extraction.ocr_tasks import PageGeometryBuilder
from audit_core.extraction.preparation import _combined_ocr_plan
from audit_core.extractor.facts import amount_cells_from_table, binding_diagnostics
from audit_core.extractor.notes import facts_from_note_tables


class _Terminology:
    def __init__(self):
        self.rows = {
            "货币资金": ("bs-cash", "货币资金", ["资产负债表"]),
            "定期存款": ("bs-term-deposits", "定期存款", ["资产负债表"]),
            "营业收入": ("pl-revenue", "营业收入", ["利润表", "收入表"]),
        }

    def match(self, label, statement=None, industry=None):
        normalized = str(label or "").strip()
        data = self.rows.get(normalized)
        if data is None:
            data = next((value for name, value in self.rows.items()
                         if normalized.startswith(name)), None)
        if data is None:
            return []
        concept_id, name, statements = data
        if statement and statement not in statements:
            return []
        return [{
            "id": concept_id,
            "standard_name": name,
            "statements": list(statements),
            "match_basis": "exact",
            "match_score": 1.0,
            "requires_review": False,
        }]


class _AmbiguousTotalTerminology(_Terminology):
    def match(self, label, statement=None, industry=None):
        if str(label or "").strip() in {"合计", "股东权益"}:
            return [
                {
                    "id": "bs-assets-total",
                    "standard_name": "资产总计",
                    "statements": ["资产负债表"],
                    "match_basis": "exact",
                    "match_score": 1.0,
                    "requires_review": False,
                },
                {
                    "id": "bs-liabilities-total",
                    "standard_name": "负债合计",
                    "statements": ["资产负债表"],
                    "match_basis": "exact",
                    "match_score": 1.0,
                    "requires_review": False,
                },
            ]
        return super().match(label, statement, industry)


def _table(labels, *, title="", statement="未知表格", currency="", unit=""):
    column = TableGridColumn(
        index=0,
        period={"year": "2025", "kind": "unknown", "restatement": "unknown"},
        scope="合并",
        role="unknown",
        currency=currency,
        unit=unit,
        status="header_bound",
    )
    rows = [
        TableGridRow(
            index=index,
            label=label,
            cells=[TableGridCell(
                row=index,
                column=0,
                raw_text="100",
                normalized_value=100,
                amount_kind="explicit",
                confidence=0.95,
                method="pdf-text",
                label_source="pdf-text",
                amount_source="pdf-text",
            )],
        )
        for index, label in enumerate(labels)
    ]
    return TableGrid(
        id="table-1",
        page=10,
        title=title,
        statement_type=statement,
        columns=[column],
        rows=rows,
        source_method="pdf-text",
        confidence=0.95,
        evidence=[{"page": 10}],
    )


class P2FactBindingTests(unittest.TestCase):
    def test_missing_statement_is_inferred_only_from_repeated_exact_rows(self):
        table = _table(
            ["货币资金", "定期存款"],
            title="资产负债表项目",
            currency="人民币",
            unit="百万元",
        )
        cells, pending = amount_cells_from_table(table, _Terminology(), industry="保险")

        self.assertEqual("资产负债表", table.statement_type)
        self.assertEqual("repeated_exact_row_semantics",
                         table.evidence[0]["statement_inference"]["basis"])
        self.assertTrue(all(cell.status == "bound" for cell in cells))
        self.assertEqual([], pending)
        self.assertTrue(all(cell.period["kind"] == "as_of" for cell in cells))

    def test_cleaned_label_can_match_without_overwriting_raw_label(self):
        table = _table(
            ["货币资金（附注七、1）", "定期存款（附注七、2）"],
            statement="资产负债表",
            currency="人民币",
            unit="百万元",
        )
        cells, _ = amount_cells_from_table(table, _Terminology(), industry="保险")

        self.assertEqual(["bs-cash", "bs-term-deposits"], [cell.concept_id for cell in cells])
        self.assertEqual(
            ["货币资金（附注七、1）", "定期存款（附注七、2）"],
            [cell.label for cell in cells],
        )

    def test_profile_currency_and_unit_are_explicit_fallbacks(self):
        table = _table(["货币资金", "定期存款"], title="合并资产负债表",
                       statement="资产负债表")
        cells, _ = amount_cells_from_table(
            table,
            _Terminology(),
            industry="保险",
            default_currency="人民币",
            default_unit="百万元",
        )

        self.assertTrue(all(cell.status == "bound" for cell in cells))
        self.assertEqual({"人民币"}, {cell.currency for cell in cells})
        self.assertEqual({"百万元"}, {cell.unit for cell in cells})
        self.assertEqual("profile_fallback", cells[0].binding["currency"]["source"])

    def test_note_table_uses_general_terminology_without_losing_raw_label(self):
        table = _table(
            ["货币资金", "定期存款"],
            title="1.货币资金",
            statement="附注",
            currency="人民币",
            unit="百万元",
        )
        cells, _ = amount_cells_from_table(table, _Terminology(), industry="保险")

        self.assertEqual(["bs-cash", "bs-term-deposits"], [cell.concept_id for cell in cells])
        self.assertEqual(["货币资金", "定期存款"], [cell.label for cell in cells])
        self.assertNotIn("concept_unknown", cells[0].reasons)

    def test_unique_note_rows_get_stable_contextual_concepts(self):
        table = _table(
            ["种植物保险", "森林保险"],
            title="保险业务收入",
            statement="附注",
            currency="人民币",
            unit="百万元",
        )
        first, _ = amount_cells_from_table(table, _Terminology(), industry="保险")
        second, _ = amount_cells_from_table(table, _Terminology(), industry="保险")

        self.assertEqual(
            [cell.concept_id for cell in first],
            [cell.concept_id for cell in second],
        )
        self.assertTrue(all(cell.concept_id.startswith("note-context-") for cell in first))
        self.assertTrue(all(
            cell.concept_match_basis == "contextual_note_label" for cell in first
        ))
        self.assertTrue(all("concept_unknown" not in cell.reasons for cell in first))

    def test_duplicate_note_row_labels_use_explicit_row_context(self):
        table = _table(
            ["明细A", "明细A"],
            title="其他信息",
            statement="附注",
            currency="人民币",
            unit="百万元",
        )
        cells, _ = amount_cells_from_table(table, _Terminology(), industry="保险")

        self.assertTrue(all(cell.concept_id.startswith("note-context-") for cell in cells))
        self.assertNotEqual(cells[0].concept_id, cells[1].concept_id)
        self.assertTrue(all(
            cell.concept_match_basis == "contextual_row_role" for cell in cells
        ))

    def test_duplicate_role_labels_get_row_context_concepts(self):
        table = _table(
            ["合计", "合计"],
            title="分部信息",
            statement="附注",
            currency="人民币",
            unit="百万元",
        )
        table.rows[0].role = "total"
        table.rows[1].role = "total"
        cells, _ = amount_cells_from_table(table, _Terminology(), industry="保险")

        self.assertTrue(all(cell.concept_id.startswith("note-context-") for cell in cells))
        self.assertNotEqual(cells[0].concept_id, cells[1].concept_id)
        self.assertTrue(all(
            cell.concept_match_basis == "contextual_row_role" for cell in cells
        ))

    def test_unique_note_title_concept_resolves_total_row_ambiguity(self):
        table = _table(
            ["合计"],
            title="货币资金",
            statement="附注",
            currency="人民币",
            unit="百万元",
        )
        table.evidence[0]["note_reference"] = "1"
        facts, pending, _ = facts_from_note_tables(
            [table],
            [],
            _AmbiguousTotalTerminology(),
            entity="test",
            document_sha256="hash",
        )

        self.assertEqual(1, len(facts))
        self.assertEqual("bs-cash", facts[0].concept_id)
        self.assertEqual("note_title", facts[0].evidence["concept_match_basis"])
        self.assertEqual([], pending)

    def test_detail_note_falls_back_to_raw_label_without_becoming_pending(self):
        table = _table(
            ["股东权益"],
            title="会计政策变更",
            statement="附注",
            currency="人民币",
            unit="百万元",
        )
        table.evidence[0]["note_reference"] = "2"
        facts, pending, _ = facts_from_note_tables(
            [table],
            [],
            _AmbiguousTotalTerminology(),
            entity="test",
            document_sha256="hash",
        )

        self.assertEqual(1, len(facts))
        self.assertTrue(facts[0].concept_id.startswith("note_raw:"))
        self.assertEqual("raw_label", facts[0].evidence["concept_match_basis"])
        self.assertEqual([], pending)

    def test_binding_diagnostics_expose_field_and_candidate_reasons(self):
        table = _table(["未知项目", "另一个项目"], title="未知表格")
        cells, pending = amount_cells_from_table(table, _Terminology(), industry="保险")
        diagnostics = binding_diagnostics(cells, pending, [table])

        self.assertEqual(2, diagnostics["candidate_worklist_count"])
        self.assertGreater(diagnostics["reason_counts"]["concept_unknown"], 0)
        self.assertGreater(diagnostics["field_status_counts"]["concept:pending"], 0)
        self.assertTrue(all(item["table_title"] == "未知表格"
                            for item in diagnostics["candidate_worklist"]))

    def test_column_alignment_failure_keeps_pending_without_crashing(self):
        table = _table(["货币资金"])
        table.columns = []
        cells, pending = amount_cells_from_table(table, _Terminology(), industry="保险")

        self.assertEqual(1, len(cells))
        self.assertEqual("review_required", cells[0].status)
        self.assertIn("column_alignment_uncertain", cells[0].reasons)
        self.assertEqual("unbound", cells[0].binding["currency"]["source"])
        self.assertEqual(1, len(pending))

    def test_combined_ocr_plan_reports_required_execution_and_skip_reasons(self):
        graph = {
            "targets": [
                {"target_id": "p0", "page": 1, "required": True,
                 "evidence": {"priority_band": "P0"}},
                {"target_id": "p1", "page": 2, "required": True,
                 "evidence": {"priority_band": "P1"}},
            ],
            "executed": [{"target_id": "p0", "page": 1}],
            "failed": [{"target_id": "p1", "page": 2, "reason": "ocr_empty"}],
            "skipped": [{"page": 3, "reason": "native_sufficient",
                         "skip_reason_code": "native_text_sufficient"}],
            "batches": [],
            "classifications": [],
            "execution": {"process_starts": 1, "duration_seconds": 0.5},
        }
        plan = _combined_ocr_plan(
            [graph],
            PageGeometryBuilder(policy=None),
        )

        self.assertEqual(2, plan["decisions"]["required_target_count"])
        self.assertEqual(1, plan["decisions"]["required_executed_count"])
        self.assertEqual(1, plan["decisions"]["required_failed_count"])
        self.assertEqual(2, plan["decisions"]["required_attempted_count"])
        self.assertEqual(1.0, plan["decisions"]["required_execution_rate"])
        self.assertEqual(0.5, plan["decisions"]["required_acceptance_rate"])
        self.assertEqual(1, plan["decisions"]["required_error_count"])
        self.assertEqual({"P0": 1, "P1": 1}, plan["decisions"]["priority_counts"])
        self.assertEqual(
            1,
            plan["decisions"]["skip_reason_counts"]["native_text_sufficient"],
        )


if __name__ == "__main__":
    unittest.main()
