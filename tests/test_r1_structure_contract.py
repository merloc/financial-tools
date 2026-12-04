import unittest

from audit_core.contracts.document import GenericExtractionResult, TableGrid
from audit_core.contracts.structure import (
    DocumentStructure,
    STRUCTURE_SCHEMA_VERSION,
    StructureNode,
)


class R1StructureContractTests(unittest.TestCase):
    def test_structure_roundtrip_preserves_context_path(self):
        structure = DocumentStructure(document_sha256="sha")
        structure.add_node(StructureNode("doc", "document", title="2024 年年度报告"))
        structure.add_node(StructureNode("notes", "note_section", title="财务报表附注", parent_id="doc"))
        structure.add_node(StructureNode(
            "note-34", "note_heading", title="34.保险合同负债",
            parent_id="notes", context={"note_reference": "34", "scope": "合并"},
        ))
        structure.add_node(StructureNode(
            "note-34-cont", "note_continuation", title="续表",
            parent_id="note-34", context={"note_reference": "34", "scope": "合并"},
        ))

        restored = DocumentStructure.from_dict(structure.to_dict())

        self.assertEqual(STRUCTURE_SCHEMA_VERSION, restored.schema_version)
        self.assertEqual(
            ["2024 年年度报告", "财务报表附注", "34.保险合同负债", "续表"],
            restored.context_path("note-34-cont"),
        )
        self.assertEqual(["note-34-cont"], restored.get("note-34").children)

    def test_structure_rejects_duplicate_unknown_and_missing_parent(self):
        structure = DocumentStructure()
        structure.add_node(StructureNode("root", "document"))
        with self.assertRaisesRegex(ValueError, "node_id 重复"):
            structure.add_node(StructureNode("root", "document"))
        with self.assertRaisesRegex(ValueError, "kind"):
            structure.add_node(StructureNode("bad", "paragraph"))
        with self.assertRaisesRegex(ValueError, "parent"):
            structure.add_node(StructureNode("orphan", "table", parent_id="missing"))
        self.assertEqual(["root"], structure.root_node_ids)
        self.assertEqual(1, len(structure.nodes))

    def test_old_table_grid_reads_with_unknown_context(self):
        table = TableGrid.from_dict({
            "id": "legacy",
            "page": 1,
            "title": "合并利润表",
            "statement_type": "利润表",
        })
        self.assertEqual("unknown", table.context_kind)
        self.assertEqual([], table.context_path)

    def test_generic_result_roundtrip_keeps_document_structure(self):
        structure = DocumentStructure(document_sha256="sha")
        structure.add_node(StructureNode("doc", "document", title="报告"))
        result = GenericExtractionResult(document_structure=structure.to_dict())

        restored = GenericExtractionResult.from_dict(result.to_dict())

        self.assertEqual("doc", restored.document_structure["root_node_ids"][0])
        self.assertEqual("document", restored.document_structure["nodes"][0]["kind"])


if __name__ == "__main__":
    unittest.main()
