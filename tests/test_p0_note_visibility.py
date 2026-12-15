import unittest
from decimal import Decimal

from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.notes import evaluate_notes
from audit_core.organizer.rules import RuleExecutor
from audit_core.organizer.verification.note_needs import iter_note_needs
from audit_core.organizer.verification.policy import load_verification_policy
from audit_core.note_refs import looks_like_inline_note_text


def fact(
    concept: str,
    value: int,
    *,
    statement: str = "资产负债表",
    scope: str = "合并",
    label: str | None = None,
    note_reference: str = "",
    note_reference_source: str = "row_cell",
    fact_id: str = "",
    table_id: str = "MAIN",
    measure_role: str = "reported_amount",
) -> AmountFact:
    period = Period("as_of", as_of="2025-12-31")
    return AmountFact(
        id=fact_id or f"{concept}-{table_id}",
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=10,
        location=f"table:{table_id}:row:1",
        entity="issuer",
        scope=scope,
        concept_id=concept,
        period=period,
        measure_role=measure_role,
        currency="人民币",
        unit="百万元",
        source_type="CITED_NOTE" if statement == "附注" else "PRIMARY_STATEMENT",
        source_path=(table_id, "row:1"),
        method="pdf-text",
        confidence=0.9,
        evidence={
            "raw_label": label or concept,
            "standard_label": label or concept,
            "statement_type": statement,
            "table_id": table_id,
            "table_title": concept,
            "row_index": 1,
            "column_index": 1,
            "column_headers": ["2025年12月31日"],
            "restatement": "unknown",
            "note_reference": note_reference,
            "note_reference_source": note_reference_source,
            "note_child_reference": "",
            "bbox": [0, 0, 10, 10],
            "source_text": f"{label or concept} {value}",
            "page_method": "pdf-text",
        },
    )


class P0NoteVisibilityTests(unittest.TestCase):
    def test_unresolved_note_check_and_gap_coexist_with_reason_and_candidates(self):
        main = fact(
            "cash", 100, label="货币资金", note_reference="7",
            fact_id="main-cash", table_id="MAIN",
        )
        first_note = fact(
            "cash", 100, statement="附注", label="货币资金", note_reference="7",
            fact_id="note-cash-a", table_id="NOTE-A", measure_role="note_total",
        )
        second_note = fact(
            "cash", 100, statement="附注", label="货币资金", note_reference="7",
            fact_id="note-cash-b", table_id="NOTE-B", measure_role="note_total",
        )

        checks, _, gaps = evaluate_notes(
            FactBook(FactCollection([main, first_note, second_note])),
            source_id="source",
            source_name="sample.pdf",
            include_unresolved=True,
            retain_unresolved_gaps=True,
        )

        self.assertEqual(1, len(checks))
        self.assertEqual(1, len(gaps))
        self.assertEqual("无法核对", checks[0].conclusion)
        self.assertEqual("MULTIPLE_AMOUNT_CANDIDATES", checks[0].resolution_status)
        self.assertEqual("MULTIPLE_AMOUNT_CANDIDATES", checks[0].metadata["reason_code"])
        self.assertEqual(
            {"note-cash-a", "note-cash-b"},
            set(checks[0].metadata["candidate_fact_ids"]),
        )
        self.assertEqual("main-cash", gaps[0]["main_fact_id"])
        self.assertEqual("7", gaps[0]["note_reference"])

    def test_rule_executor_applies_policy_and_keeps_unresolved_candidates_visible(self):
        policy = load_verification_policy()
        self.assertTrue(policy.emit_unresolved_checks)
        self.assertTrue(policy.retain_unresolved_gaps)
        main = fact(
            "cash", 100, label="货币资金", note_reference="7(1)",
            fact_id="main-cash", table_id="MAIN",
        )

        run = RuleExecutor([], verification_policy=policy).execute(
            FactBook(FactCollection([main])),
            source_id="source",
            source_name="sample.pdf",
        )
        note_checks = [check for check in run.checks if check.category == "附注主表核对"]

        self.assertEqual(1, len(note_checks))
        self.assertEqual("无法核对", note_checks[0].conclusion)
        self.assertTrue(note_checks[0].resolution_status)
        self.assertEqual(1, len([gap for gap in run.gaps if gap.get("kind") == "note_link"]))

    def test_inline_note_prose_is_not_a_main_note_candidate(self):
        inline = fact(
            "retained-earnings", 10, statement="股东权益变动表",
            label="注一：2025年度，本公司提取法定盈余公积金人民币",
            note_reference="1", note_reference_source="row_suffix",
            fact_id="inline-note", table_id="EQUITY",
        )
        business = fact(
            "retained-earnings", 10, statement="股东权益变动表",
            label="提取盈余公积（注一）", note_reference="1",
            note_reference_source="row_suffix", fact_id="business-row", table_id="EQUITY",
        )

        self.assertTrue(looks_like_inline_note_text(inline.evidence["raw_label"]))
        self.assertFalse(looks_like_inline_note_text(business.evidence["raw_label"]))
        self.assertEqual(
            ["business-row"],
            [need.main.id for need in iter_note_needs(FactBook(FactCollection([inline, business])))],
        )
        checks, _, gaps = evaluate_notes(
            FactBook(FactCollection([inline, business])),
            source_id="source",
            source_name="sample.pdf",
            include_unresolved=True,
            retain_unresolved_gaps=True,
        )
        self.assertEqual(1, len(checks))
        self.assertEqual(1, len(gaps))
        self.assertEqual("business-row", checks[0].metadata["main_fact_id"])

    def test_structural_adjustment_parenthetical_reference_is_not_auto_note_need(self):
        adjustment = fact(
            "adjustment", 10, statement="利润表",
            label="加：会计政策变更（附注五、1）",
            note_reference="5(1)", note_reference_source="row_suffix",
            fact_id="adjustment", table_id="PL",
        )
        business = fact(
            "business", 10, statement="利润表",
            label="手续费及佣金支出（附注七、8）",
            note_reference="7(8)", note_reference_source="row_suffix",
            fact_id="business", table_id="PL",
        )

        needs = iter_note_needs(
            FactBook(FactCollection([adjustment, business])),
        )

        self.assertEqual(["business"], [need.main.id for need in needs])


if __name__ == "__main__":
    unittest.main()
