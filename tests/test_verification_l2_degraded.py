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
    note_reference="7",
    statement="资产负债表",
    source_type="GENERIC_TABLE",
    measure_role="reported_amount",
    table_id="MAIN",
    row=1,
    table_title="",
    period_year="2025",
):
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=10,
        location=f"{table_id}:{row}:1",
        entity="issuer",
        scope="合并",
        concept_id="",
        period=Period("as_of", as_of=f"{period_year}-12-31"),
        measure_role=measure_role,
        currency="人民币",
        unit="百万元",
        source_type=source_type,
        source_path=(table_id,),
        method="pdf-text",
        confidence=0.9,
        evidence={
            "raw_label": label,
            "statement_type": statement,
            "table_id": table_id,
            "table_title": table_title,
            "row_index": row,
            "column_index": 1,
            "row_role": "total" if measure_role == "note_total" else "item",
            "note_reference": note_reference,
        },
    )


def _run(facts):
    evaluation = build_structural_evaluation(
        FactBook(FactCollection(facts)),
        source_id="src",
        source_name="sample.pdf",
    )
    return VerificationExecutor(create_plan("l2", ("L2",))).execute(evaluation)


def _note(
    fact_id,
    value,
    *,
    label,
    note_reference="7",
    measure_role="note_detail",
    table_id="NOTE",
    row=1,
    table_title="",
    period_year="2025",
):
    return _fact(
        fact_id,
        value,
        label=label,
        note_reference=note_reference,
        statement="附注",
        source_type="CITED_NOTE",
        measure_role=measure_role,
        table_id=table_id,
        row=row,
        table_title=table_title,
        period_year=period_year,
    )


class DegradedL2VerificationTests(unittest.TestCase):
    def test_raw_label_and_reference_match_without_canonical_concepts(self):
        run = _run([
            _fact("m", 100, label="保险服务收入"),
            _note("n", 100, label="保险服务收入"),
        ])

        self.assertEqual(1, len(run.checks))
        check = run.checks[0]
        self.assertEqual("一致", check.conclusion)
        self.assertEqual("raw_label_exact", check.metadata["match_basis"])

    def test_note_title_can_match_when_raw_row_labels_differ(self):
        run = _run([
            _fact("m", 100, label="货币资金"),
            _note("n", 100, label="库存现金", table_title="7.货币资金"),
        ])

        check = run.checks[0]
        self.assertEqual("一致", check.conclusion)
        self.assertEqual("title_exact", check.metadata["match_basis"])

    def test_multiple_same_label_targets_are_formal_multiple_targets_check(self):
        run = _run([
            _fact("m", 100, label="保险服务收入"),
            _note("n1", 100, label="保险服务收入", table_id="NOTE-A", row=1),
            _note("n2", 100, label="保险服务收入", table_id="NOTE-A", row=2),
        ])

        self.assertEqual(1, len(run.checks))
        self.assertEqual("无法核对", run.checks[0].conclusion)
        self.assertEqual("MULTIPLE_TARGETS", run.checks[0].resolution_status)

    def test_amount_only_candidates_are_not_used_to_choose_a_target(self):
        run = _run([
            _fact("m", 100, label="保险服务收入"),
            _note("n", 100, label="投资收益"),
        ])

        self.assertEqual(1, len(run.checks))
        self.assertEqual("无法核对", run.checks[0].conclusion)
        self.assertEqual(
            "NOT_VERIFIABLE_AMOUNT_ONLY",
            run.checks[0].resolution_status,
        )
        self.assertEqual("", run.checks[0].metadata["target_fact_id"])

    def test_missing_target_generates_target_not_found_check(self):
        run = _run([
            _fact("m", 100, label="保险服务收入"),
        ])

        self.assertEqual(1, len(run.checks))
        self.assertEqual("无法核对", run.checks[0].conclusion)
        self.assertEqual("TARGET_NOT_FOUND", run.checks[0].resolution_status)
        self.assertEqual(1, run.level_metrics["L2"]["generated"])
        self.assertEqual(1, run.level_metrics["L2"]["reference_needs"])

    def test_known_dimension_conflict_prevents_label_match(self):
        run = _run([
            _fact("m", 100, label="保险服务收入", period_year="2025"),
            _note("n", 100, label="保险服务收入", period_year="2024"),
        ])

        self.assertEqual("源文未披露", run.checks[0].conclusion)
        self.assertEqual("NOTE_PERIOD_NOT_PROVIDED", run.checks[0].resolution_status)

    def test_amount_like_row_suffix_does_not_create_l2_candidate(self):
        main = _fact("m", 132.894, label="2025amountedtoHK$132.894")
        main = replace(
            main,
            evidence={
                **main.evidence,
                "note_reference": "132(894)",
                "note_reference_source": "row_suffix",
            },
        )

        run = _run([main])

        self.assertEqual([], run.checks)
        self.assertEqual(0, run.level_metrics["L2"]["reference_needs"])

    def test_rejected_label_reference_is_retained_as_not_applicable(self):
        main = _fact("m", 100, label="一、营业总收入", note_reference="")
        main = replace(
            main,
            evidence={
                **main.evidence,
                "note_reference": "",
                "note_reference_source": "table_header",
                "rejected_note_references": ["7(1)"],
            },
        )

        run = _run([main])

        self.assertEqual(1, len(run.checks))
        check = run.checks[0]
        self.assertEqual("不适用", check.conclusion)
        self.assertEqual("REFERENCE_NOT_APPLICABLE", check.resolution_status)
        self.assertEqual("7(1)", check.metadata["note_reference"])
        self.assertEqual(1, run.level_metrics["L2"]["generated"])
        self.assertEqual(1, run.level_metrics["L2"]["reference_needs"])
        self.assertEqual(
            1,
            run.level_metrics["L2"]["reference_not_applicable"],
        )
        self.assertEqual(0, run.level_metrics["L2"]["not_verifiable"])

    def test_legacy_label_suffix_false_reference_is_reclassified(self):
        main = _fact("m", 100, label="一般风险准备")
        main = replace(
            main,
            evidence={
                **main.evidence,
                "note_reference": "202(1)",
                "note_reference_source": "row_suffix",
            },
        )

        run = _run([main])

        self.assertEqual(1, len(run.checks))
        self.assertEqual("不适用", run.checks[0].conclusion)
        self.assertEqual(
            "REFERENCE_NOT_APPLICABLE",
            run.checks[0].resolution_status,
        )


if __name__ == "__main__":
    unittest.main()
