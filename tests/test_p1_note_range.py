import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from application.processing.note_stage import FactAssemblyStage
from audit_core.contracts.document import DocumentPage
from audit_core.extractor.notes import extract_note_facts
from audit_core.facts import AmountFact, Period


def _page(page_number, text, *, y=40):
    return DocumentPage(
        page_number=page_number,
        width=1000,
        height=400,
        method="pdf-text",
        confidence=0.94,
        raw=text,
        words=[{
            "text": text,
            "bbox": [80, y, 520, y + 18],
            "confidence": 0.94,
        }],
    )


def _main_fact():
    return AmountFact(
        id="main-1",
        document_sha256="hash",
        raw_amount="100",
        value=Decimal("100"),
        page=1,
        location="main:1",
        entity="test",
        scope="合并",
        concept_id="cash",
        period=Period("as_of", as_of="2025-12-31"),
        measure_role="reported_amount",
        currency="人民币",
        unit="百万元",
        source_type="GENERIC_TABLE",
        source_path=("MAIN",),
        method="pdf-text",
        confidence=0.95,
        evidence={
            "statement_type": "资产负债表",
            "raw_label": "货币资金",
            "label_source": "pdf-text",
            "amount_source": "pdf-text",
            "page_method": "pdf-text",
            "table_id": "GT-main",
            "bbox": [0, 0, 10, 10],
            "region_id": "REG-main",
        },
    )


class P1NoteRangeTests(unittest.TestCase):
    def test_fact_assembly_passes_navigation_note_range_explicitly(self):
        producer = Mock(return_value=([], {
            "range": {
                "range_source": "explicit",
                "declared_pages": 3,
                "used_pages": 3,
                "excluded_pages": [],
                "fallback": False,
            },
            "note_pages_considered": 3,
            "pending_items": [],
        }))
        stage = FactAssemblyStage(producer)
        source = {
            "diagnostics": {},
            "navigation": {
                "targets": [{
                    "name": "附注",
                    "pages": [139, 140, 141],
                    "status": "verified",
                    "mapping_method": "near_toc_mapping",
                }],
            },
        }
        extracted = SimpleNamespace(
            pages=[_page(139, "财务报表附注")],
            generic=SimpleNamespace(
                facts=[_main_fact()],
                pending_items=[],
                diagnostics={},
            ),
            meta={"company": "test"},
        )
        collection = stage.run(
            source=source,
            extracted=extracted,
            extraction_mode=False,
            terminology=object(),
            note_rules=object(),
            presentation_rules=object(),
            timings={},
            progress=lambda *args, **kwargs: None,
        )
        self.assertEqual([139, 140, 141], producer.call_args.kwargs["note_page_numbers"])
        note_range = collection.diagnostics["note_fact_producer"]["range"]
        self.assertEqual("navigation", note_range["range_source"])
        self.assertEqual(3, note_range["declared_pages"])
        self.assertFalse(note_range["fallback"])
        evidence = collection.diagnostics["evidence_projection"]
        self.assertEqual(1, evidence["collection"]["fact_count"])
        self.assertEqual(
            1.0,
            evidence["evidence"]["source_completion"]["label_source"]["rate"],
        )

    def test_fact_assembly_marks_navigation_fallback_without_note_target(self):
        producer = Mock(return_value=([], {
            "range": {
                "range_source": "text_fallback",
                "declared_pages": 6,
                "used_pages": 6,
                "excluded_pages": [],
                "fallback": True,
                "fallback_reason": "explicit_note_range_not_supplied",
            },
            "note_pages_considered": 6,
            "pending_items": [],
        }))
        stage = FactAssemblyStage(producer)
        source = {"diagnostics": {}, "navigation": {"targets": []}}
        extracted = SimpleNamespace(
            pages=[],
            generic=SimpleNamespace(facts=[], pending_items=[], diagnostics={}),
            meta={},
        )
        collection = stage.run(
            source=source,
            extracted=extracted,
            extraction_mode=False,
            terminology=object(),
            note_rules=object(),
            presentation_rules=object(),
            timings={},
            progress=lambda *args, **kwargs: None,
        )
        self.assertIsNone(producer.call_args.kwargs["note_page_numbers"])
        note_range = collection.diagnostics["note_fact_producer"]["range"]
        self.assertTrue(note_range["fallback"])
        self.assertEqual(
            "navigation_note_range_unavailable",
            note_range["fallback_reason"],
        )

    def test_note_ranges_are_aggregated_and_generic_sections_are_not_trusted(self):
        producer = Mock(return_value=([], {
            "range": {"range_source": "explicit", "fallback": False},
            "pending_items": [],
        }))
        stage = FactAssemblyStage(producer)
        extracted = SimpleNamespace(
            pages=[],
            generic=SimpleNamespace(facts=[], pending_items=[], diagnostics={}),
            meta={},
        )
        source = {
            "diagnostics": {},
            "navigation": {"targets": [
                {
                    "name": "附注",
                    "pages": [139, 140],
                    "status": "verified",
                    "mapping_method": "near_toc_mapping",
                },
                {
                    "name": "附注",
                    "pages": [141],
                    "status": "fallback",
                    "mapping_method": "global_fallback",
                },
                {
                    "name": "附注",
                    "pages": [99],
                    "status": "field_pending",
                    "mapping_method": "generic_table_section",
                },
            ]},
        }
        stage.run(
            source=source,
            extracted=extracted,
            extraction_mode=False,
            terminology=object(),
            note_rules=object(),
            presentation_rules=object(),
            timings={},
            progress=lambda *args, **kwargs: None,
        )
        self.assertEqual([139, 140, 141], producer.call_args.kwargs["note_page_numbers"])

        producer.reset_mock()
        source["navigation"]["targets"] = [{
            "name": "附注",
            "pages": [112],
            "status": "field_pending",
            "mapping_method": "generic_table_section",
        }]
        collection = stage.run(
            source=source,
            extracted=extracted,
            extraction_mode=False,
            terminology=object(),
            note_rules=object(),
            presentation_rules=object(),
            timings={},
            progress=lambda *args, **kwargs: None,
        )
        self.assertIsNone(producer.call_args.kwargs["note_page_numbers"])
        self.assertEqual(
            "navigation_note_range_unverified",
            collection.diagnostics["note_fact_producer"]["range"]["fallback_reason"],
        )

    def test_scope_heading_no_longer_truncates_explicit_note_range(self):
        note_page = _page(10, "1.货币资金")
        later_scope_page = _page(20, "十一、合并财务报表项目附注", y=70)
        with patch(
            "audit_core.extractor.notes.extract_note_tables",
            return_value=([], [], {
                "note_head_count": 0,
                "note_table_count": 0,
                "rejected_heads": [],
            }),
        ) as extract_tables:
            _, diagnostics = extract_note_facts(
                pages=[note_page, later_scope_page],
                note_page_numbers=[10],
                source={"sha256": "hash"},
            )
        self.assertEqual([10], extract_tables.call_args.args[1])
        self.assertEqual(20, diagnostics["first_scope_page"])
        self.assertEqual(1, diagnostics["note_pages_considered"])
        self.assertEqual([10], diagnostics["range"]["used_page_numbers"])
        self.assertFalse(diagnostics["range"]["fallback"])


if __name__ == "__main__":
    unittest.main()
