import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from application.processing.note_stage import FactAssemblyStage
from audit_core.contracts.document import DocumentPage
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
            generic=SimpleNamespace(facts=[main], pending_items=[], diagnostics={}),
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
            "explicit_note_chapter",
            source["diagnostics"]["note_page_locator"]["range_source"],
        )


if __name__ == "__main__":
    unittest.main()
