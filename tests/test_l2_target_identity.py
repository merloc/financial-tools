import unittest
from dataclasses import replace
from decimal import Decimal

from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.verification.executor import VerificationExecutor
from audit_core.organizer.verification.plan import create_plan
from audit_core.organizer.verification.structure import build_structural_evaluation


def _fact(
    fact_id,
    value,
    *,
    label,
    concept,
    table_id,
    statement="资产负债表",
    note_reference="7",
    note_child="",
    measure_role="reported_amount",
    table_title="测试表",
    extra_evidence=None,
):
    evidence = {
        "raw_label": label,
        "standard_label": label,
        "statement_type": statement,
        "table_id": table_id,
        "table_title": table_title,
        "row_index": 1,
        "column_index": 1,
        "note_reference": note_reference,
        "note_child_reference": note_child,
    }
    evidence.update(extra_evidence or {})
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=20 if statement == "附注" else 10,
        location=f"{table_id}:1:1",
        entity="issuer",
        scope="合并",
        concept_id=concept,
        period=Period("as_of", as_of="2025-12-31"),
        measure_role=measure_role,
        currency="人民币",
        unit="百万元",
        source_type="CITED_NOTE" if statement == "附注" else "GENERIC_TABLE",
        source_path=(table_id,),
        method="pdf-text",
        confidence=0.95,
        evidence=evidence,
    )


def _main(label, concept="main-concept"):
    return _fact(
        "main",
        100,
        label=label,
        concept=concept,
        table_id="MAIN",
        table_title="合并资产负债表",
    )


def _note(
    fact_id="note",
    *,
    label="合计",
    title,
    concept="note-concept",
    value=100,
    note_reference="7",
    note_child="",
    measure_role="note_total",
    extra_evidence=None,
):
    return _fact(
        fact_id,
        value,
        label=label,
        concept=concept,
        table_id=f"NOTE-{fact_id}",
        statement="附注",
        note_reference=note_reference,
        note_child=note_child,
        measure_role=measure_role,
        table_title=title,
        extra_evidence=extra_evidence,
    )


def _run(facts):
    evaluation = build_structural_evaluation(
        FactBook(FactCollection(facts)),
        source_id="src",
        source_name="sample.pdf",
    )
    return VerificationExecutor(create_plan("l2", ("L2",))).execute(evaluation)


class L2TargetIdentityTests(unittest.TestCase):
    def test_generic_accounting_wording_variants_match_by_row_identity(self):
        cases = (
            (
                "Changes in the fair value of financial assets",
                "Fair value changes of financial assets",
                "投资回报及金融资产变动",
            ),
            (
                "(Losses)/Gains from financial assets",
                "Gains/(Losses) from financial assets",
                "金融资产投资回报",
            ),
            ("營業外收入", "营业外收入", "营业外收支"),
        )
        for main_label, note_label, title in cases:
            with self.subTest(main_label=main_label):
                main = _main(main_label)
                note = _note(
                    label=note_label,
                    title=title,
                    concept="note:different-raw-concept",
                )

                check = _run([main, note]).checks[0]

                self.assertEqual("一致", check.conclusion)
                self.assertEqual(note.id, check.metadata["target_fact_id"])
                identity = next(
                    item for item in check.metadata["dimension_evidence"]
                    if item["dimension"] == "identity"
                )
                self.assertEqual("matched", identity["status"])

    def test_family_title_cannot_override_a_conflicting_specific_row(self):
        main = _main("投资回报及保险合同金融变动额")
        note = _note(
            label="其他综合收益",
            title="投资回报及保险合同金融变动额",
            concept="note:other-comprehensive-income",
        )

        check = _run([main, note]).checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("TITLE_MISMATCH", check.resolution_status)
        self.assertEqual("", check.metadata["target_fact_id"])

    def test_same_value_targets_with_different_parent_groups_stay_ambiguous(self):
        main = _main("其他应收款")
        first = _note(
            "first",
            title="其他应收款",
            extra_evidence={
                "parent_label": "应收款项",
                "parent_row": 2,
                "row_group_type": "child_group",
            },
        )
        second = _note(
            "second",
            title="其他应收款",
            extra_evidence={
                "parent_label": "其他应收款",
                "parent_row": 5,
                "row_group_type": "child_group",
            },
        )

        check = _run([main, first, second]).checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("MULTIPLE_TARGETS", check.resolution_status)
        self.assertEqual(
            {first.id, second.id},
            set(check.metadata["candidate_fact_ids"]),
        )

    def test_same_value_duplicate_targets_merge_only_with_full_signature(self):
        main = _main("货币资金")
        first = _note("first", title="货币资金")
        second = _note("second", title="货币资金")

        check = _run([main, first, second]).checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual(
            {first.id, second.id},
            set(check.metadata["candidate_fact_ids"]),
        )

    def test_parent_note_reference_does_not_guess_among_child_notes(self):
        main = _main("货币资金")
        first = _note(
            "child-first",
            title="货币资金",
            note_reference="7",
            note_child="1",
        )
        second = _note(
            "child-second",
            title="货币资金",
            note_reference="7",
            note_child="2",
        )

        check = _run([main, first, second]).checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("MULTIPLE_TARGETS", check.resolution_status)
        self.assertEqual("", check.metadata["target_fact_id"])

    def test_parent_note_reference_matches_its_explicit_total(self):
        main = _main("货币资金")
        parent_total = _note(title="货币资金", note_reference="7")

        check = _run([main, parent_total]).checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual(parent_total.id, check.metadata["target_fact_id"])

    def test_title_fallback_does_not_fan_out_to_multiple_detail_rows(self):
        main = _main("货币资金")
        first = _note(
            "cash-demand",
            label="活期存款",
            title="货币资金",
            concept="note:cash-demand",
            measure_role="note_detail",
        )
        second = _note(
            "cash-time",
            label="定期存款",
            title="货币资金",
            concept="note:cash-time",
            measure_role="note_detail",
        )

        check = _run([main, first, second]).checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("TARGET_NOT_FOUND", check.resolution_status)
        self.assertEqual("", check.metadata["target_fact_id"])

    def test_explicit_total_wins_over_detail_title_fallback(self):
        main = _main("货币资金")
        total = _note(
            "cash-total",
            label="合计",
            title="货币资金",
            concept="main-concept",
            measure_role="note_total",
        )
        detail = _note(
            "cash-demand",
            label="活期存款",
            title="货币资金",
            concept="note:cash-demand",
            measure_role="note_detail",
        )

        check = _run([main, total, detail]).checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual(total.id, check.metadata["target_fact_id"])

    def test_invalid_candidates_do_not_become_multiple_targets(self):
        main = _main("货币资金")
        flow_period = Period(
            "flow",
            start_date="2025-01-01",
            end_date="2025-12-31",
        )
        first = replace(
            _note("cash-a", label="活期存款", title="货币资金"),
            period=flow_period,
        )
        second = replace(
            _note("cash-b", label="定期存款", title="货币资金"),
            period=flow_period,
        )

        check = _run([main, first, second]).checks[0]

        self.assertEqual("源文未披露", check.conclusion)
        self.assertEqual("NOTE_PERIOD_NOT_PROVIDED", check.resolution_status)
        self.assertEqual("", check.metadata["target_fact_id"])

    def test_ocr_fragment_remains_title_mismatch(self):
        main = _main("交易性金融资产")
        note = _note(
            label="的金融资产",
            title="交易性金融资产",
            concept="note:fragment",
            measure_role="note_detail",
        )

        check = _run([main, note]).checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("TITLE_MISMATCH", check.resolution_status)


if __name__ == "__main__":
    unittest.main()
