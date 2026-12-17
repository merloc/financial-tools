import unittest
from decimal import Decimal

from audit_core.contracts.document import (
    AmountCell,
    TableGrid,
    TableGridCell,
    TableGridColumn,
    TableGridRow,
)
from audit_core.extractor.facts import facts_from_cells, row_note_reference
from audit_core.extractor.table_catalog import build_table_catalog


def _table(*, row_text="", row_label="买入返售金融资产", table_reference="10"):
    cells = [TableGridCell(row=0, column=1, raw_text="50,879", page=89)]
    if row_text:
        cells.insert(0, TableGridCell(row=0, column=0, raw_text=row_text, page=89))
    return TableGrid(
        id="MAIN",
        page=89,
        title="合并资产负债表",
        statement_type="资产负债表",
        scope="合并",
        currency="人民币",
        unit="百万元",
        note_reference=table_reference,
        columns=[
            TableGridColumn(index=0, role="note_reference"),
            TableGridColumn(
                index=1,
                role="as_of",
                period={"year": "2025", "kind": "as_of"},
                scope="合并",
                currency="人民币",
                unit="百万元",
            ),
        ],
        rows=[TableGridRow(index=0, label=row_label, cells=cells)],
        evidence=[{"page": 89}],
    )


def _cell():
    return AmountCell(
        table_id="MAIN",
        row=0,
        column=1,
        label="买入返售金融资产",
        raw_amount="50,879",
        value=Decimal("50879"),
        page=89,
        period={"year": "2025", "kind": "as_of"},
        scope="合并",
        currency="人民币",
        unit="百万元",
        role="reported_amount",
        concept_id="bs-reverse-repo-assets",
        concept_name="买入返售金融资产",
        concept_match_basis="exact",
        concept_kind="canonical",
        binding_kind="complete",
        method="pdf-text",
        confidence=0.9,
        status="bound",
    )


class NoteReferenceProvenanceTests(unittest.TestCase):
    def test_explicit_row_cell_produces_resolved_reference(self):
        table = _table(row_text="2")
        reference = row_note_reference(table, 0)
        self.assertEqual("10", reference.table_reference)
        self.assertEqual("2", reference.row_reference)
        self.assertEqual("10(2)", reference.resolved_reference)
        self.assertEqual("row_cell", reference.source)

        fact = facts_from_cells([_cell()], "hash", tables=[table])[0]
        self.assertEqual("10(2)", fact.evidence["note_reference"])
        self.assertEqual("10", fact.evidence["table_note_reference"])
        self.assertEqual("2", fact.evidence["row_note_reference"])
        self.assertEqual("row_cell", fact.evidence["note_reference_source"])

    def test_table_header_without_row_reference_remains_context_only(self):
        table = _table(row_text="")
        reference = row_note_reference(table, 0)
        self.assertEqual("10", reference.table_reference)
        self.assertEqual("", reference.resolved_reference)
        self.assertEqual("table_header", reference.source)

        fact = facts_from_cells([_cell()], "hash", tables=[table])[0]
        self.assertEqual("", fact.evidence["note_reference"])
        self.assertEqual("10", fact.evidence["table_note_reference"])
        self.assertEqual("table_header", fact.evidence["note_reference_source"])

    def test_row_label_suffix_is_explicit_reference(self):
        table = _table(
            row_label="买入返售金融资产附注十、2",
            table_reference="",
        )
        reference = row_note_reference(table, 0)
        self.assertEqual("10(2)", reference.resolved_reference)
        self.assertEqual("row_suffix", reference.source)

    def test_parenthetical_row_label_reference_is_explicit(self):
        table = _table(
            row_label="联营企业和合营企业其他权益变动(附注六(15))",
            table_reference="",
        )
        reference = row_note_reference(table, 0)
        self.assertEqual("6(15)", reference.resolved_reference)
        self.assertEqual("row_suffix", reference.source)
        self.assertEqual((), reference.rejected_references)

    def test_ordinary_chinese_label_is_not_note_reference(self):
        table = _table(
            row_label="一、营业总收入",
            table_reference="7",
        )
        reference = row_note_reference(table, 0)
        self.assertEqual("", reference.resolved_reference)
        self.assertEqual(("7(1)",), reference.rejected_references)

        fact = facts_from_cells([_cell()], "hash", tables=[table])[0]
        self.assertEqual("", fact.evidence["note_reference"])
        self.assertEqual(
            ["7(1)"],
            fact.evidence["rejected_note_references"],
        )

    def test_general_reserve_label_is_not_note_reference(self):
        table = _table(
            row_label="一般风险准备",
            table_reference="202",
        )
        reference = row_note_reference(table, 0)
        self.assertEqual("", reference.resolved_reference)
        self.assertEqual(("202(1)",), reference.rejected_references)

    def test_english_date_row_is_not_note_reference(self):
        table = _table(
            row_label="31 December 2024",
            table_reference="",
        )
        reference = row_note_reference(table, 0)
        self.assertEqual("", reference.resolved_reference)
        self.assertEqual(("31",), reference.rejected_references)

    def test_amount_like_prose_is_not_parsed_as_note_reference(self):
        table = _table(
            row_label="2025amountedtoHK$132.894",
            table_reference="",
        )
        reference = row_note_reference(table, 0)
        self.assertEqual("", reference.resolved_reference)
        self.assertEqual("absent", reference.source)

    def test_table_catalog_counts_only_explicit_row_references(self):
        explicit = _table(row_text="2")
        context_only = _table(row_text="")
        self.assertEqual(
            1,
            build_table_catalog([explicit])[0]["note_reference_row_count"],
        )
        self.assertEqual(
            0,
            build_table_catalog([context_only])[0]["note_reference_row_count"],
        )

    def test_note_context_can_resolve_table_reference_for_note_facts(self):
        table = _table(row_text="")
        table.statement_type = "附注"
        table.context_kind = "note_continuation"
        reference = row_note_reference(table, 0)
        self.assertEqual("10", reference.resolved_reference)
        self.assertEqual("note_context", reference.source)


if __name__ == "__main__":
    unittest.main()
