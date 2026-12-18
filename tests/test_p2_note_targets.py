import unittest
from dataclasses import replace
from decimal import Decimal

from audit_core.facts import AmountFact, FactCollection, Period, SHARED_SCOPE
from audit_core.extractor.note_targets import link_main_facts
from audit_core.extractor.notes import _note_role
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.note_reference_index import note_title_matches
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
    period_year="2025",
    scope="合并",
    currency="人民币",
    unit="百万元",
    links=(),
):
    evidence = {
        "raw_label": label,
        "standard_label": label,
        "statement_type": statement,
        "table_id": table_id,
        "table_title": table_title,
        "row_index": 1,
        "column_index": 1,
        "row_role": "total" if measure_role == "note_total" else "item",
        "note_reference": note_reference,
        "note_child_reference": note_child,
    }
    if links:
        evidence["note_links"] = [dict(link) for link in links]
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=127 if statement != "附注" else 221,
        location=f"{table_id}:1:1",
        entity="issuer",
        scope=scope,
        concept_id=concept,
        period=Period("as_of", as_of=f"{period_year}-12-31"),
        measure_role=measure_role,
        currency=currency,
        unit=unit,
        source_type="CITED_NOTE" if statement == "附注" else "GENERIC_TABLE",
        source_path=(table_id,),
        method="pdf-text",
        confidence=0.9,
        evidence=evidence,
    )


def _run(facts):
    evaluation = build_structural_evaluation(
        FactBook(FactCollection(facts)),
        source_id="src",
        source_name="sample.pdf",
    )
    return VerificationExecutor(create_plan("l2", ("L2",))).execute(evaluation)


def _main(fact_id="main", value=100, *, label, concept="bs-item"):
    return _fact(
        fact_id,
        value,
        label=label,
        concept=concept,
        table_id=f"MAIN-{fact_id}",
        table_title="合并资产负债表",
    )


def _note(
    fact_id="note",
    value=100,
    *,
    label="合计",
    concept="bs-item",
    title,
    main_fact_id="",
    note_reference="7",
    period_year="2025",
    scope="合并",
    currency="人民币",
    unit="百万元",
    measure_role="note_total",
):
    links = []
    if main_fact_id:
        links.append({
            "main_fact_id": main_fact_id,
            "source_multiplier": "1",
            "target_selection": "semantic_path_label_role",
        })
    return _fact(
        fact_id,
        value,
        label=label,
        concept=concept,
        table_id=f"NOTE-{fact_id}",
        statement="附注",
        note_reference=note_reference,
        measure_role=measure_role,
        table_title=title,
        period_year=period_year,
        scope=scope,
        currency=currency,
        unit=unit,
        links=links,
    )


class P2NoteTargetTests(unittest.TestCase):
    def test_prebound_title_mismatch_is_not_compared(self):
        main = _main(label="定期存款", concept="bs-term-deposits")
        note = _note(
            "note-wrong-title",
            concept="bs-term-deposits",
            title="保险合同服务边际释放进展",
            main_fact_id=main.id,
        )

        self.assertFalse(note_title_matches(main, note))
        run = _run([main, note])
        check = run.checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("TITLE_MISMATCH", check.resolution_status)
        self.assertEqual("TITLE_MISMATCH", check.metadata["reason_code"])
        self.assertEqual("", check.metadata["target_fact_id"])
        self.assertIsNone(check.difference)
        self.assertIn("note_title_mismatch", check.metadata["missing_reasons"])
        identity = next(
            item for item in check.metadata["dimension_evidence"]
            if item["dimension"] == "identity"
        )
        self.assertEqual("conflict", identity["status"])

    def test_known_dimension_conflicts_never_produce_amount_conclusion(self):
        cases = (
            ("period", {"period_year": "2024"}),
            ("scope", {"scope": "母公司"}),
            ("currency", {"currency": "港币"}),
            ("unit", {"unit": "千元"}),
        )
        for name, overrides in cases:
            with self.subTest(name=name):
                main = _main(label="货币资金", concept="bs-cash")
                note = _note(
                    f"note-{name}",
                    concept="bs-cash",
                    title="货币资金",
                    main_fact_id=main.id,
                    **overrides,
                )
                run = _run([main, note])
                check = run.checks[0]

                expected_status = (
                    "NOTE_PERIOD_NOT_PROVIDED"
                    if name == "period" else "TARGET_NOT_FOUND"
                )
                self.assertEqual(
                    "源文未披露"
                    if name in {"period", "scope"}
                    else "无法核对",
                    check.conclusion,
                )
                if name == "scope":
                    expected_status = "SOURCE_NOT_DISCLOSED"
                self.assertEqual(expected_status, check.resolution_status)
                self.assertEqual("", check.metadata["target_fact_id"])
                self.assertIsNone(check.difference)
                self.assertTrue(any(
                    item["dimension"] == name and item["status"] == "conflict"
                    for item in check.metadata["dimension_evidence"]
                ))

    def test_unknown_restatement_does_not_block_same_report_period(self):
        main = _main(label="货币资金", concept="bs-cash")
        note = _note(
            "note-restated",
            concept="bs-cash",
            title="货币资金",
            main_fact_id=main.id,
        )
        note = replace(
            note,
            period=replace(note.period, restatement="restated"),
        )

        check = _run([main, note]).checks[0]

        self.assertEqual("一致", check.conclusion)
        period_evidence = next(
            item for item in check.metadata["dimension_evidence"]
            if item["dimension"] == "period"
        )
        self.assertEqual("matched", period_evidence["status"])

    def test_unique_title_fallback_succeeds_without_concept_match(self):
        main = _main(label="货币资金", concept="bs-cash")
        note = _note(
            "note-level-cash",
            concept="note-level-cash",
            title="货币资金",
        )

        run = _run([main, note])
        check = run.checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual("title_exact", check.metadata["match_basis"])
        self.assertEqual(note.id, check.metadata["target_fact_id"])

    def test_period_lane_missing_not_claimed_when_same_period_title_conflict_exists(self):
        main = _main(label="货币资金", concept="bs-cash")
        other_period = _note(
            "note-old", concept="bs-cash", title="货币资金", period_year="2024",
        )
        same_period_wrong_title = _note(
            "note-wrong", concept="bs-cash", title="其他应付款",
            period_year="2025",
        )

        check = _run([main, other_period, same_period_wrong_title]).checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("TITLE_MISMATCH", check.resolution_status)
        self.assertEqual("", check.metadata["target_fact_id"])

    def test_period_lane_missing_not_claimed_when_note_period_is_unknown(self):
        main = _main(label="货币资金", concept="bs-cash")
        note = _note("note-unknown", concept="bs-cash", title="货币资金")
        note = replace(note, period=Period("unknown"))

        check = _run([main, note]).checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("TARGET_NOT_FOUND", check.resolution_status)
        self.assertEqual("", check.metadata["target_fact_id"])

    def test_period_lane_missing_not_claimed_with_scope_conflict(self):
        main = _main(label="货币资金", concept="bs-cash")
        note = _note(
            "note-both", concept="bs-cash", title="货币资金",
            period_year="2024", scope="母公司",
        )

        check = _run([main, note]).checks[0]

        self.assertEqual("源文未披露", check.conclusion)
        self.assertEqual("SOURCE_NOT_DISCLOSED", check.resolution_status)
        self.assertEqual("", check.metadata["target_fact_id"])

    def test_multiple_title_candidates_are_explicitly_ambiguous(self):
        main = _main(label="货币资金", concept="bs-cash")
        first = _note(
            "note-a", 100, concept="bs-cash", title="货币资金",
            main_fact_id=main.id,
        )
        second = _note(
            "note-b", 101, concept="bs-cash", title="货币资金",
            main_fact_id="",
        )

        run = _run([main, first, second])
        check = run.checks[0]

        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual("MULTIPLE_TARGETS", check.resolution_status)
        self.assertEqual("", check.metadata["target_fact_id"])
        self.assertEqual({first.id, second.id}, set(check.metadata["candidate_fact_ids"]))

    def test_same_value_duplicate_targets_are_merged_with_provenance(self):
        main = _main(label="货币资金", concept="bs-cash")
        first = _note("note-a", concept="bs-cash", title="货币资金")
        second = _note("note-b", concept="bs-cash", title="货币资金")
        first.evidence["column_headers"] = ["2025年12月31日", "2025年12月31日"]
        second.evidence["column_headers"] = ["2025年", "12月31日"]

        check = _run([main, first, second]).checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual(
            {first.id, second.id},
            set(check.metadata["candidate_fact_ids"]),
        )
        self.assertIn(
            check.metadata["target_fact_id"],
            {first.id, second.id},
        )

    def test_net_column_wins_without_using_amount(self):
        main = _main(label="其他应收款", concept="bs-other-receivables")
        gross = _note("gross", label="合计", title="其他应收款")
        provision = _note("provision", label="合计", title="其他应收款")
        net = _note("net", label="合计", title="其他应收款")
        for item, headers in (
            (gross, ["2025年12月31日", "账面余额"]),
            (provision, ["2025年12月31日", "减值准备"]),
            (net, ["2025年12月31日", "净值"]),
        ):
            item.evidence["column_headers"] = headers

        check = _run([main, gross, provision, net]).checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual(net.id, check.metadata["target_fact_id"])

    def test_traditional_net_amount_wins_in_prebound_target_selection(self):
        main = replace(
            _main(
                label="以攤餘成本計量的金融資產",
                concept="bs-amortized-cost-assets",
                value=62337442,
            ),
            unit="千元",
        )
        total = _note(
            "total",
            66967763,
            label="合計",
            concept="bs-amortized-cost-assets",
            title="以攤餘成本計量的金融資產",
            measure_role=_note_role("合計"),
        )
        net = _note(
            "net",
            62337442,
            label="淨額",
            concept="bs-amortized-cost-assets",
            title="以攤餘成本計量的金融資產",
            measure_role=_note_role("淨額"),
        )
        for fact in (total, net):
            fact = replace(fact, unit="千元")
            if fact.id == "total":
                total = fact
            else:
                net = fact

        linked = link_main_facts([total, net], [main])

        self.assertEqual(1, linked)
        self.assertFalse(total.evidence.get("note_links"))
        self.assertEqual(
            main.id,
            net.evidence["note_links"][0]["main_fact_id"],
        )
        check = _run([main, total, net]).checks[0]
        self.assertEqual("一致", check.conclusion)
        self.assertEqual(net.id, check.metadata["target_fact_id"])

    def test_shared_scope_note_fact_matches_both_disclosed_scopes(self):
        main = _main(
            "main-consolidated",
            100,
            label="保险服务收入",
            concept="pl-insurance-revenue",
        )
        parent = replace(main, id="main-parent", scope="母公司")
        note = _note(
            "note-shared",
            100,
            label="合计",
            concept="pl-insurance-revenue",
            title="保险服务收入",
        )
        note = replace(
            note,
            scope=SHARED_SCOPE,
            evidence={
                **note.evidence,
                "applicable_scopes": ["合并", "母公司"],
            },
        )

        run = _run([main, parent, note])

        self.assertEqual(2, len(run.checks))
        for check in run.checks:
            self.assertEqual("一致", check.conclusion)
            self.assertEqual(note.id, check.metadata["target_fact_id"])
            scope = next(
                item for item in check.metadata["dimension_evidence"]
                if item["dimension"] == "scope"
            )
            self.assertEqual("matched", scope["status"])

    def test_amortized_cost_column_wins_over_fair_value(self):
        main = _main(
            label="持有至到期投资",
            concept="bs-held-to-maturity-investments",
        )
        amortized = _note("amortized", label="合计", title="持有至到期投资")
        fair_value = _note("fair-value", label="合计", title="持有至到期投资")
        amortized.evidence["column_headers"] = ["2023年12月31日", "摊余成本"]
        fair_value.evidence["column_headers"] = ["2023年12月31日", "公允价值"]
        fair_value = replace(
            fair_value,
            raw_amount="101",
            value=Decimal("101"),
        )

        check = _run([main, amortized, fair_value]).checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual(amortized.id, check.metadata["target_fact_id"])

    def test_unique_family_uses_note_row_identity_when_project_title_is_broader(self):
        main = _main(
            label="分出保费的分摊",
            concept="income-reinsurance-premium",
        )
        main = replace(
            main,
            evidence={
                **main.evidence,
                "statement_type": "利润表",
                "note_reference": "26",
            },
        )
        note = _note(
            "note-reinsurance",
            -100,
            label="分出保费的分摊合计",
            concept="note:reinsurance-premium",
            title="保险服务收入和费用",
            note_reference="26",
        )
        main = replace(
            main,
            raw_amount="-100",
            value=Decimal("-100"),
        )

        check = _run([main, note]).checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual(
            "raw_label_contains",
            check.metadata["dimension_evidence"][-1]["detail"],
        )

    def test_every_amount_conclusion_has_one_target_and_dimension_evidence(self):
        main_pass = _main("main-pass", label="货币资金", concept="bs-cash")
        note_pass = _note(
            "note-pass", concept="bs-cash", title="货币资金",
            main_fact_id=main_pass.id,
        )
        main_fail = _main("main-fail", 90, label="定期存款", concept="bs-term-deposits")
        note_fail = _note(
            "note-fail", concept="bs-term-deposits", title="定期存款",
            main_fact_id=main_fail.id,
        )

        run = _run([main_pass, note_pass, main_fail, note_fail])
        conclusions = {check.metadata["main_fact_id"]: check for check in run.checks}

        for main_id in (main_pass.id, main_fail.id):
            check = conclusions[main_id]
            self.assertIn(check.conclusion, {"一致", "不一致"})
            self.assertTrue(check.metadata["target_fact_id"])
            evidence = {
                item["dimension"]: item["status"]
                for item in check.metadata["dimension_evidence"]
            }
            for dimension in (
                "note_path", "period", "scope", "currency", "unit",
                "measure_role", "identity",
            ):
                self.assertEqual("matched", evidence[dimension])

    def test_legal_prebound_link_still_compares_with_presentation_multiplier(self):
        main = _fact(
            "main-expense", -100, label="业务及管理费",
            concept="pl-admin-expenses", table_id="MAIN-PL",
            statement="利润表", table_title="利润表",
        )
        note = _fact(
            "note-expense", 100, label="业务及管理费",
            concept="pl-admin-expenses", table_id="NOTE-38",
            statement="附注", measure_role="note_total",
            note_reference="7", table_title="业务及管理费",
            links=[{
                "main_fact_id": main.id,
                "source_multiplier": "-1",
                "target_selection": "semantic_path_label_role",
            }],
        )

        check = _run([main, note]).checks[0]

        self.assertEqual("一致", check.conclusion)
        self.assertEqual(note.id, check.metadata["target_fact_id"])
        self.assertEqual("-1", check.metadata["source_multiplier"])
        self.assertEqual("0", check.difference)

    def test_known_wrong_link_shapes_all_degrade_to_not_verifiable(self):
        cases = (
            ("term-deposit", "定期存款", "bs-term-deposits",
             "保险合同服务边际释放进展"),
            ("cash", "货币资金", "bs-cash", "其他应付款"),
        )
        facts = []
        for suffix, label, concept, title in cases:
            main = _main(f"main-{suffix}", label=label, concept=concept)
            note = _note(
                f"note-{suffix}", concept=concept, title=title,
                main_fact_id=main.id,
            )
            facts.extend([main, note])

        run = _run(facts)

        self.assertEqual(len(cases), len(run.checks))
        for check in run.checks:
            self.assertEqual("无法核对", check.conclusion)
            self.assertEqual("TITLE_MISMATCH", check.resolution_status)
            self.assertEqual("", check.metadata["target_fact_id"])


if __name__ == "__main__":
    unittest.main()
