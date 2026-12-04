import unittest
from decimal import Decimal

from audit_core.contracts.document import AmountCell, TableGrid, TableGridColumn
from audit_core.contracts.structure import DocumentStructure, StructureNode
from audit_core.extractor.facts import facts_from_cells
from audit_core.extractor.table_context import apply_table_contexts
from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.note_links import build_note_link_ledger


def base_structure():
    root = StructureNode(node_id="NODE-DOC", kind="document", title="DOC")
    return DocumentStructure(
        document_id="DOC", nodes=[root], root_node_ids=[root.node_id],
    ).to_dict()


def column(year=2024, scope="合并", currency="人民币", unit="百万元"):
    return TableGridColumn(
        index=0,
        period={"year": year},
        scope=scope,
        currency=currency,
        unit=unit,
        role="reported_amount",
        status="header_bound",
    )


def main_table():
    return TableGrid(
        id="GT-MAIN", page=127, title="合并资产负债表",
        statement_type="资产负债表", scope="合并", currency="人民币",
        unit="百万元", columns=[column()],
    )


def note_table(identifier="GT-NOTE", page=246, continuation_of=None):
    table = TableGrid(
        id=identifier, page=page, title="保险合同负债",
        statement_type="附注", scope="合并", currency="人民币",
        unit="百万元", columns=[column()], continuation_of=continuation_of,
    )
    table.evidence.append({
        "note_reference": "34",
        "note_title": "保险合同负债",
        "continuation": continuation_of is not None,
    })
    return table


def fact(identifier, *, note_reference="34", measure_role="reported_amount",
         concept="insurance-contract-liability", statement="资产负债表",
         context_kind=None):
    evidence = {"statement_type": statement, "note_reference": note_reference}
    if context_kind is not None:
        evidence.update({
            "context_kind": context_kind,
            "context_path": ["测试路径"],
            "document_node_id": "NODE-TABLE",
        })
    return AmountFact(
        id=identifier, document_sha256="sha", raw_amount="100",
        value=Decimal("100"), page=1, location="test", entity="issuer",
        scope="合并", concept_id=concept, period=Period("as_of", as_of="2024-12-31"),
        measure_role=measure_role, currency="人民币", unit="百万元",
        source_type="TEST", evidence=evidence,
    )


class TableContextTests(unittest.TestCase):
    def test_main_table_gets_final_structure_node(self):
        table = main_table()
        structure = apply_table_contexts([table], base_structure())
        self.assertEqual("final", structure["status"])
        self.assertEqual("main_statement", table.context_kind)
        self.assertEqual(["合并资产负债表"], table.context_path)
        self.assertTrue(table.node_id.startswith("NODE-"))
        node = next(item for item in structure["nodes"] if item["node_id"] == table.node_id)
        self.assertEqual("table", node["kind"])
        self.assertEqual(table.parent_node_id, node["parent_id"])
        self.assertEqual("2024", node["context"]["period"])

    def test_note_continuation_inherits_parent_context(self):
        parent = note_table()
        continuation = note_table("GT-NOTE-CONT", page=252, continuation_of=parent.id)
        parent.unit = ""
        continuation.unit = ""
        structure = apply_table_contexts([parent, continuation], base_structure())
        self.assertEqual("note_table", parent.context_kind)
        self.assertEqual("note_continuation", continuation.context_kind)
        self.assertEqual("百万元", continuation.unit)
        self.assertEqual("parent_table", continuation.evidence[0]["context_basis"])
        self.assertEqual("续表", continuation.context_path[-1])
        node = next(item for item in structure["nodes"] if item["node_id"] == continuation.node_id)
        self.assertEqual("continuation_table", node["kind"])

    def test_unknown_table_stays_unknown(self):
        table = TableGrid(id="GT-UNKNOWN", page=10, statement_type="未知表格")
        structure = apply_table_contexts([table], base_structure())
        self.assertEqual("unknown", table.context_kind)
        node = next(item for item in structure["nodes"] if item["node_id"] == table.node_id)
        self.assertEqual("unknown_table", node["kind"])

    def test_fact_evidence_copies_table_context(self):
        table = main_table()
        apply_table_contexts([table], base_structure())
        cell = AmountCell(
            table_id=table.id, row=1, column=0, label="货币资金",
            raw_amount="100", value=Decimal("100"), page=127,
            period={"year": 2024}, scope="合并", currency="人民币",
            unit="百万元", concept_id="cash", concept_name="货币资金",
            concept_kind="canonical", binding_kind="complete", status="bound",
        )
        facts = facts_from_cells([cell], "sha", tables=[table])
        self.assertEqual(1, len(facts))
        self.assertEqual("main_statement", facts[0].evidence["context_kind"])
        self.assertEqual(table.node_id, facts[0].evidence["document_node_id"])
        self.assertEqual(["合并资产负债表"], facts[0].evidence["context_path"])


class FactContextGateTests(unittest.TestCase):
    def test_legacy_fact_without_r1_fields_remains_eligible(self):
        book = FactBook(FactCollection(facts=[fact("legacy")]))
        self.assertEqual(1, len(book.facts))
        self.assertEqual((), book.blocked_facts)

    def test_unknown_context_fact_is_blocked(self):
        book = FactBook(FactCollection(facts=[fact("unknown", context_kind="unknown")]))
        self.assertEqual(0, len(book.facts))
        self.assertEqual("context_kind_unknown", book.blocked_facts[0][1])

    def test_complete_context_fact_is_eligible(self):
        book = FactBook(FactCollection(facts=[fact("complete", context_kind="main_statement")]))
        self.assertEqual(1, len(book.facts))
        self.assertEqual((), book.blocked_facts)


class NoteLinkTests(unittest.TestCase):
    def test_unique_note_total_links_without_using_amount(self):
        main = fact("main")
        note = fact(
            "note", statement="附注", measure_role="note_total",
            context_kind="note_table",
        )
        ledger, linked = build_note_link_ledger([main], [note])
        self.assertEqual(1, linked)
        self.assertEqual("linked", ledger[0]["status"])
        self.assertEqual("main", note.evidence["note_links"][0]["main_fact_id"])

    def test_missing_and_conflicting_note_totals_are_explicit(self):
        main = fact("main")
        _, missing = build_note_link_ledger([main], [])
        self.assertEqual(0, missing)
        notes = [
            fact("note-1", statement="附注", measure_role="note_total"),
            fact("note-2", statement="附注", measure_role="note_total"),
        ]
        ledger, linked = build_note_link_ledger([main], notes)
        self.assertEqual(0, linked)
        self.assertEqual("conflict", ledger[0]["status"])


if __name__ == "__main__":
    unittest.main()
