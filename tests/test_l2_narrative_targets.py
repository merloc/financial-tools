import unittest
from decimal import Decimal
from types import SimpleNamespace

from audit_core.contracts.document import DocumentPage, GridLine
from audit_core.extraction.amounts import narrative_amounts
from audit_core.extractor.notes import extract_note_facts
from audit_core.extractor.narratives import extract_narrative_note_facts
from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.table_relations import evaluate_table_relations


def _main_fact():
    return AmountFact(
        id="main-bonds",
        document_sha256="hash",
        raw_amount="35,194",
        value=Decimal("35194"),
        page=2,
        location="main",
        entity="issuer",
        scope="合并",
        concept_id="bs-bonds-payable",
        period=Period("as_of", as_of="2025-12-31"),
        measure_role="reported_amount",
        currency="人民币",
        unit="百万元",
        source_type="GENERIC_TABLE",
        confidence=0.95,
        evidence={
            "statement_type": "资产负债表",
            "table_id": "MAIN",
            "row_index": 0,
            "note_reference": "27",
            "raw_label": "应付债券",
        },
    )


def _head(*sentences, title="应付债券", reference="27"):
    lines = [
        GridLine(index=0, text=f"{reference}. {title}"),
    ]
    lines.extend(
        GridLine(index=index + 1, text=sentence)
        for index, sentence in enumerate(sentences)
    )
    return SimpleNamespace(
        reference=reference,
        child_reference="",
        identity=None,
        page=10,
        start=0,
        scope="合并",
        title=title,
        parent_title="",
        continuation=False,
        physical_reference="AUTO-TEST",
        source_method="pdf-text",
        source_confidence=0.94,
        lines=lines,
    )


def _extract(sentences, main_facts=None):
    return extract_narrative_note_facts(
        [_head(*sentences)],
        {10: SimpleNamespace(page_number=10)},
        list(main_facts or [_main_fact()]),
        terminology=None,
        entity="issuer",
        document_sha256="hash",
    )


class L2NarrativeTargetTests(unittest.TestCase):
    def test_parser_requires_explicit_currency_number_and_unit(self):
        amounts = narrative_amounts(
            "应付债券账面价值为人民币35,194百万元。"
        )
        self.assertEqual(1, len(amounts))
        self.assertEqual(Decimal("35194"), amounts[0]["value"])
        self.assertEqual("人民币", amounts[0]["currency"])
        self.assertEqual("百万元", amounts[0]["unit"])
        self.assertEqual([], narrative_amounts("应付债券35,194"))

    def test_unit_only_narrative_amount_uses_document_currency(self):
        facts, diagnostics = _extract(
            ["于2025年12月31日，本集团应付债券的账面价值为35,194百万元。"],
        )
        self.assertEqual(1, len(facts))
        self.assertEqual(1, diagnostics["narrative_fact_count"])
        self.assertEqual("人民币", facts[0].currency)
        self.assertEqual("百万元", facts[0].unit)

    def test_unique_explicit_narrative_amount_becomes_l2_target(self):
        facts, diagnostics = _extract([
            "于2025年12月31日，本集团应付债券的账面价值为"
            "人民币35,194百万元。",
        ])

        self.assertEqual(1, diagnostics["narrative_fact_count"])
        self.assertEqual(1, len(facts))
        fact = facts[0]
        self.assertEqual("narrative", fact.evidence["fact_channel"])
        self.assertEqual("note_total", fact.measure_role)
        self.assertEqual(Decimal("35194"), fact.value)
        self.assertEqual("2025-12-31", fact.period.as_of)
        self.assertEqual("合并", fact.scope)

        report = evaluate_table_relations(
            FactBook(FactCollection([_main_fact(), fact])),
            source_id="src",
            source_name="sample.pdf",
        )
        self.assertEqual(1, len(report.main_note_checks))
        self.assertEqual("passed", report.main_note_checks[0]["status"])
        self.assertEqual(fact.id, report.main_note_checks[0]["note_fact_id"])

    def test_english_narrative_uses_explicit_date_and_unit(self):
        main = _main_fact()
        main = AmountFact(
            **{
                **main.__dict__,
                "concept_id": "bs-bonds",
                "evidence": {
                    **main.evidence,
                    "raw_label": "Bonds",
                },
            },
        )
        facts, _ = extract_narrative_note_facts(
            [_head(
                "As at 31 December 2025, the carrying amount of the bonds "
                "was RMB 35,194 million.",
                title="Bonds",
            )],
            {10: SimpleNamespace(page_number=10)},
            [main],
            terminology=None,
            entity="issuer",
            document_sha256="hash",
        )

        self.assertEqual(1, len(facts))
        self.assertEqual("2025-12-31", facts[0].period.as_of)
        self.assertEqual("百万元", facts[0].unit)
        self.assertEqual("note_total", facts[0].measure_role)

    def test_multiple_amounts_or_periods_do_not_create_a_fact(self):
        cases = (
            (
                "于2025年12月31日，应付债券账面价值为人民币35,194百万元，"
                "面值为人民币35,000百万元。",
                "multiple_amounts",
            ),
            (
                "于2025年12月31日及2024年12月31日，应付债券账面价值为"
                "人民币35,194百万元。",
                "multiple_periods",
            ),
            (
                "应付债券账面价值为人民币35,194百万元。",
                "period_missing_or_ambiguous",
            ),
        )
        for sentence, reason in cases:
            with self.subTest(reason=reason):
                facts, diagnostics = _extract([sentence])
                self.assertEqual([], facts)
                self.assertEqual(
                    1,
                    diagnostics["narrative_skipped_reason_counts"].get(reason, 0),
                )

    def test_narrative_subject_must_match_main_row_for_same_note_path(self):
        facts, _ = _extract([
            "于2025年12月31日，本集团货币资金的账面价值为"
            "人民币35,194百万元。",
        ])
        self.assertEqual([], facts)

    def test_page_note_extraction_appends_narrative_channel(self):
        def word(text, x, y, width):
            return {
                "text": text,
                "bbox": [x, y, x + width, y + 16],
                "confidence": 0.92,
            }

        page = DocumentPage(
            page_number=10,
            width=1000,
            height=500,
            method="pdf-text",
            confidence=0.94,
            raw=(
                "2025年度财务报表附注\n"
                "27. 应付债券\n"
                "于2025年12月31日，本集团应付债券的账面价值为"
                "人民币35,194百万元。"
            ),
            words=[
                word("2025年度财务报表附注", 200, 20, 300),
                word("27. 应付债券", 60, 60, 150),
                word(
                    "于2025年12月31日，本集团应付债券的账面价值为"
                    "人民币35,194百万元。",
                    60,
                    100,
                    700,
                ),
            ],
        )

        facts, diagnostics = extract_note_facts(
            pages=[page],
            note_page_numbers=[10],
            main_facts=[_main_fact()],
            meta={"company": "issuer", "year": "2025"},
            source={"sha256": "hash"},
            terminology=None,
        )

        narrative = [
            fact for fact in facts
            if fact.evidence.get("fact_channel") == "narrative"
        ]
        self.assertEqual(1, len(narrative))
        self.assertEqual(1, diagnostics["narrative_fact_count"])
        self.assertTrue(diagnostics["amount_projection_alignment"]["consistent"])


if __name__ == "__main__":
    unittest.main()
