import unittest
from decimal import Decimal

from audit_core.contracts.document import (
    DocumentPage,
    TableGrid,
    TableGridCell,
    TableGridColumn,
    TableGridRow,
)
from audit_core.extractor.facts import extract_table_facts
from audit_core.note_refs import (
    combine_reference,
    format_reference_path,
    parse_reference,
    parse_reference_path,
)
from audit_core.extractor.notes import discover_note_heads
from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.table_relations import evaluate_table_relations


class _Terminology:
    def match(self, label, statement=None, industry=None):
        if label == "货币资金":
            return [{
                "id": "bs-cash",
                "standard_name": "货币资金",
                "match_score": 1.0,
            }]
        return []


def _fact(*, fact_id, concept, table_id, note_reference, note_child="",
          source_type="GENERIC_TABLE", measure_role="reported_amount"):
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount="143319",
        value=Decimal("143319"),
        page=89,
        location=table_id,
        entity="issuer",
        scope="合并",
        concept_id=concept,
        period=Period("as_of", as_of="2025-12-31"),
        measure_role=measure_role,
        currency="人民币",
        unit="百万元",
        source_type=source_type,
        source_path=(table_id, "row:0", "column:1"),
        method="pdf-text",
        confidence=0.9,
        evidence={
            "raw_label": "货币资金",
            "standard_label": "货币资金",
            "statement_type": "附注" if source_type == "CITED_NOTE" else "资产负债表",
            "table_id": table_id,
            "table_title": "货币资金" if source_type == "CITED_NOTE" else "资产负债表",
            "row_index": 0,
            "column_index": 1,
            "note_reference": note_reference,
            "note_child_reference": note_child,
        },
    )


class NoteReferenceResolutionTests(unittest.TestCase):
    def test_nested_reference_paths_keep_all_child_segments(self):
        self.assertEqual(("10", ("17", "1")), parse_reference_path("10(17)(1)"))
        self.assertEqual(("10", "17(1)"), parse_reference("10(17)(1)"))
        self.assertEqual("10(17)(1)", format_reference_path("10", ("17", "1")))
        self.assertEqual("10(17)(1)", combine_reference("10", "17(1)"))
        self.assertEqual("10(17)(1)", combine_reference("10(17)(1)", ""))

    def test_parent_and_child_reference_are_combined(self):
        self.assertEqual(("10", ""), parse_reference("附注十"))
        self.assertEqual("10(1)", combine_reference("10", "1"))
        self.assertEqual(("10", "1"), parse_reference("10(1)"))

    def test_main_table_header_and_row_form_child_reference(self):
        table = TableGrid(
            id="MAIN-BS",
            page=89,
            title="2025年12月31日合并资产负债表",
            statement_type="资产负债表",
            scope="合并",
            currency="人民币",
            unit="百万元",
            note_reference="10",
            columns=[
                TableGridColumn(index=0, role="note_reference"),
                TableGridColumn(
                    index=1,
                    role="as_of",
                    period={"year": "2025", "kind": "as_of"},
                    scope="合并",
                    currency="人民币",
                    unit="百万元",
                    status="header_bound",
                ),
            ],
            rows=[TableGridRow(
                index=0,
                label="货币资金",
                cells=[
                    TableGridCell(row=0, column=0, raw_text="1"),
                    TableGridCell(
                        row=0,
                        column=1,
                        raw_text="143,319",
                        normalized_value=Decimal("143319"),
                        amount_kind="explicit",
                    ),
                ],
            )],
        )

        _, facts, _, _ = extract_table_facts(
            [table], _Terminology(), "hash", entity="issuer",
        )

        self.assertEqual(1, len(facts))
        self.assertEqual("10(1)", facts[0].evidence["note_reference"])
        self.assertEqual("10", facts[0].evidence["note_reference_parent"])
        self.assertEqual("1", facts[0].evidence["note_reference_child"])

    def test_major_section_and_child_heading_produce_note_10_1(self):
        page = DocumentPage(
            page_number=166,
            raw=(
                "2025年度财务报表附注（续）\n"
                "十、 合并财务报表项目附注\n"
                "1. 货币资金\n"
                "库存现金 10\n"
                "合计 10"
            ),
            text="",
            method="pdf-text",
            confidence=0.95,
            width=600,
            height=800,
        )

        heads = discover_note_heads([page], [166], fallback_scope="合并")

        self.assertEqual(1, len(heads))
        self.assertEqual("10", heads[0].reference)
        self.assertEqual("1", heads[0].child_reference)
        self.assertEqual("10(1)", heads[0].identity.sequence_reference)

    def test_organizer_counts_reference_found_as_linked_table(self):
        main = _fact(
            fact_id="main", concept="bs-cash", table_id="MAIN",
            note_reference="10(1)", note_child="1",
        )
        note = _fact(
            fact_id="note", concept="bs-cash", table_id="NOTE-10-1",
            note_reference="10", note_child="1",
            source_type="CITED_NOTE", measure_role="note_total",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, note])),
            source_id="src", source_name="sample.pdf",
        )

        self.assertEqual(1, report.summary["main_note_reference_count"])
        self.assertEqual(1, report.summary["main_note_resolved_count"])
        self.assertEqual(1, report.summary["linked_note_table_count"])


if __name__ == "__main__":
    unittest.main()
