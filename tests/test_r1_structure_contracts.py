import ast
import unittest
from decimal import Decimal
from pathlib import Path

from audit_core.contracts import (
    DocumentPage,
    DocumentStructure,
    ScanRun,
    StructureNode,
    TableContext,
    TableGrid,
)
from audit_core.facts import AmountFact, Period


ROOT = Path(__file__).resolve().parents[1]


def structure():
    return DocumentStructure(
        document_id="DOC-1",
        document_sha256="sha",
        nodes=[
            StructureNode(
                node_id="NODE-SECTION",
                kind="report_section",
                title="财务报表附注",
                page=240,
                span=[240, 253],
                children=["NODE-NOTE"],
            ),
            StructureNode(
                node_id="NODE-NOTE",
                kind="note_heading",
                title="保险合同负债",
                page=246,
                parent_id="NODE-SECTION",
                span=[246, 251],
                context={"note_reference": "34", "scope": "合并"},
                children=["NODE-CONT"],
            ),
            StructureNode(
                node_id="NODE-CONT",
                kind="note_continuation",
                title="保险合同负债（续）",
                page=252,
                parent_id="NODE-NOTE",
                span=[252, 253],
                context={"note_reference": "34", "scope": "合并"},
            ),
        ],
        root_node_ids=["NODE-SECTION"],
        scan_runs=[
            ScanRun(
                run_id="SCAN-1",
                start_page=252,
                end_page=253,
                section="附注",
                status="confirmed",
                probe_pages=[253, 252],
                native_boundary_before=251,
            )
        ],
    )


class StructureContractTests(unittest.TestCase):
    def test_document_structure_roundtrip_and_promotion(self):
        original = structure().require_valid()
        restored = DocumentStructure.from_dict(original.to_dict())
        self.assertEqual([], restored.validate())
        self.assertEqual("provisional", restored.status)
        self.assertEqual("final", restored.with_status("final").status)
        self.assertEqual(["NODE-NOTE"], restored.node_by_id["NODE-SECTION"].children)
        self.assertEqual(["NODE-CONT"], restored.node_by_id["NODE-NOTE"].children)
        self.assertEqual([252, 253], restored.scan_runs[0].probe_pages)

    def test_validation_reports_duplicate_and_missing_parent(self):
        value = structure()
        value.nodes.append(StructureNode(node_id="NODE-SECTION", kind="document"))
        value.nodes.append(
            StructureNode(
                node_id="NODE-ORPHAN",
                kind="unknown_table",
                parent_id="NODE-MISSING",
            )
        )
        issues = value.validate()
        self.assertIn("duplicate_node_id:NODE-SECTION", issues)
        self.assertIn("missing_parent:NODE-ORPHAN->NODE-MISSING", issues)
        with self.assertRaises(ValueError):
            value.require_valid()

    def test_parent_child_mismatch_is_reported(self):
        value = structure()
        value.nodes[0].children = []
        issues = value.validate()
        self.assertIn("parent_children_mismatch:NODE-SECTION->NODE-NOTE", issues)

    def test_scan_run_range_and_boundaries_are_validated(self):
        with self.assertRaises(ValueError):
            ScanRun(run_id="SCAN-BAD", start_page=9, end_page=8)
        value = structure()
        value.scan_runs[0].native_boundary_before = 252
        self.assertIn("invalid_boundary_before:SCAN-1", value.validate())

    def test_table_context_roundtrip(self):
        context = TableContext(
            context_kind="note_continuation",
            statement_type="附注",
            note_reference="34",
            note_title="保险合同负债",
            parent_table_id="GT-note-34",
            context_path=["财务报表附注", "34.保险合同负债", "续表"],
            scope="合并",
            period="2024",
            currency="人民币",
            unit="百万元",
            inheritance_basis="parent_note_heading",
        )
        self.assertEqual(context, TableContext.from_dict(context.to_dict()))

    def test_old_table_grid_defaults_to_unknown_context(self):
        table = TableGrid.from_dict({"id": "GT-OLD", "page": 10})
        self.assertEqual("unknown", table.context_kind)
        self.assertEqual("", table.node_id)
        self.assertEqual([], table.context_path)
        self.assertEqual("unknown", TableGrid.from_dict(table.to_dict()).context_kind)

    def test_table_grid_context_fields_roundtrip(self):
        table = TableGrid(
            id="GT-1",
            page=252,
            node_id="NODE-CONT",
            parent_node_id="NODE-NOTE",
            context_kind="note_continuation",
            note_reference="34",
            note_title="保险合同负债",
            context_path=["财务报表附注", "34.保险合同负债", "续表"],
            context_confidence=0.93,
            context_candidates=[{"note_reference": "34", "confidence": 0.93}],
        )
        restored = TableGrid.from_dict(table.to_dict())
        self.assertEqual("NODE-CONT", restored.node_id)
        self.assertEqual("NODE-NOTE", restored.parent_node_id)
        self.assertEqual("note_continuation", restored.context_kind)
        self.assertEqual("34", restored.note_reference)
        self.assertEqual(0.93, restored.context_confidence)

    def test_old_page_and_fact_remain_compatible(self):
        page = DocumentPage.from_dict({"page_number": 1, "text": "sample"})
        self.assertEqual("", page.text_source)
        fact = AmountFact(
            id="fact-1",
            document_sha256="sha",
            raw_amount="100",
            value=Decimal(100),
            page=1,
            location="cell:1:1",
            entity="issuer",
            scope="合并",
            concept_id="cash",
            period=Period("as_of", as_of="2024-12-31"),
            measure_role="carrying_amount",
            currency="人民币",
            unit="百万元",
            source_type="MAIN_STATEMENT",
            evidence={"context_path": ["资产负债表"]},
        )
        restored = AmountFact.from_dict(
            {**fact.to_dict(), "evidence": {"context_path": ["资产负债表"]}}
        )
        self.assertEqual(["资产负债表"], restored.evidence["context_path"])

    def test_structure_contract_has_no_application_or_pdf_imports(self):
        path = ROOT / "audit_core" / "contracts" / "structure.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module or "")
        self.assertFalse(any(
            name.startswith(("application", "presentation", "fitz", "pymupdf", "web"))
            for name in imports
        ))


if __name__ == "__main__":
    unittest.main()
