import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from application.processing.note_stage import FactAssemblyStage
from audit_core.contracts.document import DocumentPage
from audit_core.contracts.structure import DocumentStructure, StructureNode
from audit_core.extractor.note_locator import resolve_note_pages
from audit_core.facts import AmountFact, Period


def _page(number, text):
    return DocumentPage(
        page_number=number,
        raw=text,
        text=text,
        width=1000,
        height=700,
        method="pdf-text",
        confidence=0.95,
    )


def _main(note_reference):
    return AmountFact(
        id=f"main-{note_reference}",
        document_sha256="hash",
        raw_amount="100",
        value=Decimal("100"),
        page=10,
        location="main",
        entity="issuer",
        scope="合并",
        concept_id=f"concept-{note_reference}",
        period=Period("as_of", as_of="2025-12-31"),
        measure_role="reported_amount",
        currency="人民币",
        unit="百万元",
        source_type="GENERIC_TABLE",
        confidence=0.95,
        evidence={
            "statement_type": "资产负债表",
            "table_id": "MAIN",
            "row_index": int(note_reference),
            "note_reference": str(note_reference),
        },
    )


class R2NoteLocatorTests(unittest.TestCase):
    def test_note_heading_cash_flow_supplement_does_not_end_note_chapter(self):
        pages = [
            _page(
                100,
                "2024年度财务报表附注\n"
                "十一、 合并财务报表项目附注\n"
                "1. 货币资金",
            ),
            _page(
                101,
                "2024年度财务报表附注（续）\n"
                "52. 现金流量表补充资料\n"
                "将净利润调节为经营活动现金流量",
            ),
            _page(
                102,
                "2024年度财务报表附注（续）\n"
                "十七、 主要外币货币性项目",
            ),
            _page(103, "2024年度补充资料\n一、 扣除非经常性损益后的净利润"),
        ]

        discovery = resolve_note_pages(
            pages=pages,
            main_facts=[],
            navigation={"targets": []},
        )

        self.assertEqual([100, 101, 102], discovery.pages)
        self.assertEqual("explicit_note_chapter", discovery.range_source)

    def test_numbered_note_chapter_excludes_preceding_main_statement_pages(self):
        pages = [
            _page(
                10,
                "2025年12月31日合并资产负债表\n"
                "资产\n附注十\n"
                "本财务报表附注中的金额单位均为人民币百万元。\n"
                "货币资金 100",
            ),
            _page(
                11,
                "2025年度财务报表附注\n"
                "十、 合并财务报表项目附注\n"
                "1. 货币资金\n"
                "合计 100",
            ),
            _page(
                12,
                "2025年度财务报表附注（续）\n"
                "2. 定期存款\n"
                "合计 50",
            ),
            _page(13, "财务报表补充资料\n1. 其他资料"),
        ]

        first = _main(1)
        first.evidence["note_reference"] = "10(1)"
        first.evidence["note_child_reference"] = "1"
        second = _main(2)
        second.evidence["note_reference"] = "10(2)"
        second.evidence["note_child_reference"] = "2"
        discovery = resolve_note_pages(
            pages=pages,
            main_facts=[first, second],
            navigation={"targets": []},
        )

        self.assertEqual([11, 12], discovery.pages)
        self.assertEqual("explicit_note_chapter", discovery.range_source)
        self.assertEqual("resolved", discovery.status)

    def test_explicit_chapter_expands_continuous_note_pages_and_resolves_refs(self):
        pages = [
            _page(1, "目录"),
            _page(2, "合并财务报表附注"),
            _page(3, "1.货币资金\n银行存款 100\n合计 100"),
            _page(4, "2025年度财务报表附注（续）\n库存现金 10"),
            _page(5, "2.应收账款\n应收账款 80\n合计 80"),
            _page(6, "财务报表补充资料"),
        ]

        discovery = resolve_note_pages(
            pages=pages,
            main_facts=[_main(1), _main(2)],
            navigation={"targets": []},
        )

        self.assertEqual([2, 3, 4, 5], discovery.pages)
        self.assertEqual("explicit_note_chapter", discovery.range_source)
        self.assertEqual(["1", "2"], discovery.resolved_references)
        self.assertEqual([], discovery.missing_references)
        self.assertEqual([3, 4], discovery.heading_pages["1"])
        self.assertEqual([5], discovery.heading_pages["2"])
        self.assertEqual([[3, 4]], discovery.reference_page_ranges["1"])
        self.assertEqual("resolved", discovery.status)

    def test_trusted_navigation_pages_take_priority_and_keep_declared_pages(self):
        discovery = resolve_note_pages(
            pages=[_page(139, "财务报表附注")],
            main_facts=[_main(1)],
            navigation={"targets": [{
                "name": "附注",
                "pages": [139, 140, 141],
                "status": "verified",
                "mapping_method": "near_toc_mapping",
            }]},
        )

        self.assertEqual([139, 140, 141], discovery.pages)
        self.assertEqual("navigation", discovery.range_source)
        self.assertFalse(discovery.fallback)
        self.assertEqual(["1"], discovery.missing_references)

    def test_fallback_heading_identity_resolves_explicit_child_reference(self):
        pages = [
            _page(
                166,
                "2025年度财务报表附注（续）\n"
                "十、 合并财务报表项目附注\n"
                "1. 货币资金\n"
                "合计 100",
            ),
        ]
        main = _main("1")
        main.evidence["note_reference"] = "10(1)"
        main.evidence["note_child_reference"] = "1"

        discovery = resolve_note_pages(
            pages=pages,
            main_facts=[main],
            navigation={"targets": [{"name": "附注", "pages": [166]}]},
        )

        self.assertEqual(["10(1)"], discovery.resolved_references)
        self.assertEqual([], discovery.missing_references)
        self.assertEqual([166], discovery.heading_pages["10(1)"])

    def test_structure_note_nodes_drive_child_reference_resolution(self):
        pages = [_page(166, "2025年度财务报表附注\n十、合并财务报表项目附注\n1.货币资金")]
        structure = DocumentStructure(document_sha256="hash")
        section = structure.add_node(StructureNode(
            node_id="NOTE-SECTION", kind="note_section", title="财务报表附注",
        ))
        structure.add_node(StructureNode(
            node_id="NOTE-10-1",
            kind="note_heading",
            title="10.1 货币资金",
            page=166,
            parent_id=section.node_id,
            context={
                "note_reference": "10",
                "sequence_reference": "10(1)",
                "normalized_reference": "10(1)",
                "child_reference": "1",
            },
            evidence=[{"identity": {
                "explicit_reference": "10",
                "sequence_reference": "10(1)",
                "child_reference": "1",
            }}],
        ))
        main = _main("1")
        main.evidence["note_reference"] = "10(1)"
        main.evidence["note_child_reference"] = "1"

        discovery = resolve_note_pages(
            pages=pages,
            main_facts=[main],
            navigation={"targets": [{"name": "附注", "pages": [166]}]},
            structure=structure,
        )

        self.assertEqual(["10(1)"], discovery.resolved_references)
        self.assertEqual([], discovery.missing_references)

    def test_fact_assembly_runs_bounded_note_ocr_before_note_extraction(self):
        main = _main(1)
        pages = [
            {
                "page": 2,
                "raw": "合并财务报表附注",
                "text": "合并财务报表附注",
                "coverage": {"page": 2, "status": "native_sufficient"},
            },
            {
                "page": 3,
                "raw": "1.货币资金\n银行存款",
                "text": "1.货币资金\n银行存款",
                "coverage": {"page": 3, "status": "labels_without_amounts"},
            },
        ]
        refiner = Mock(return_value={
            "status": "executed",
            "selected_pages": [3],
            "target_count": 1,
            "executed_count": 1,
            "failed_count": 0,
        })
        producer = Mock(return_value=([], {
            "range": {"range_source": "explicit", "fallback": False},
            "pending_items": [],
        }))
        stage = FactAssemblyStage(producer, note_ocr_refiner=refiner)
        source = {"diagnostics": {}, "navigation": {"targets": []}}
        extracted = SimpleNamespace(
            pages=pages,
            generic=SimpleNamespace(
                facts=[main],
                pending_items=[],
                diagnostics={},
                document_structure=DocumentStructure(
                    document_sha256="hash",
                    root_node_ids=["NOTE-1"],
                    nodes=[StructureNode(
                        node_id="NOTE-1",
                        kind="note_heading",
                        title="1.货币资金",
                        page=3,
                        context={
                            "note_reference": "1",
                            "sequence_reference": "1",
                            "normalized_reference": "1",
                        },
                    )],
                ).to_dict(),
            ),
            meta={},
        )
        timings = {}

        collection = stage.run(
            source=source,
            extracted=extracted,
            extraction_mode=False,
            terminology=object(),
            note_rules=object(),
            presentation_rules=object(),
            timings=timings,
            progress=lambda *args, **kwargs: None,
            document_path=Path("/tmp/sample.pdf"),
        )

        refiner.assert_called_once()
        self.assertEqual([3], source["diagnostics"]["note_ocr_refinement"]["selected_pages"])
        self.assertIn("note_ocr_refinement_seconds", timings)
        self.assertEqual([2, 3], producer.call_args.kwargs["note_page_numbers"])
        self.assertIn("note_page_locator", source["diagnostics"])
        self.assertEqual(
            "NOTE-1",
            producer.call_args.kwargs["document_structure"].nodes[0].node_id,
        )
        self.assertEqual(
            "explicit_note_chapter",
            source["diagnostics"]["note_page_locator"]["range_source"],
        )


if __name__ == "__main__":
    unittest.main()
