import unittest
from dataclasses import replace
from decimal import Decimal

from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.verification.structure import build_structural_evaluation


def fact(
    fact_id, concept, value, *, statement="资产负债表", row=1,
    role="item", note_reference="", components=None, table_title="",
    measure_role="reported_amount", source_type="GENERIC_TABLE",
):
    period = (
        Period("as_of", as_of="2025-12-31")
        if statement in {"资产负债表", "附注"}
        else Period("flow", start_date="2025-01-01", end_date="2025-12-31")
    )
    evidence = {
        "raw_label": concept,
        "statement_type": statement,
        "table_id": "T1",
        "table_title": table_title,
        "row_index": row,
        "column_index": 1,
        "row_role": role,
        "note_reference": note_reference,
    }
    if components is not None:
        evidence["component_fact_ids"] = list(components)
    return AmountFact(
        id=fact_id, document_sha256="hash", raw_amount=str(value),
        value=Decimal(str(value)), page=1, location="table:1", entity="test",
        scope="合并", concept_id=concept, period=period,
        measure_role=measure_role, currency="人民币", unit="百万元",
        source_type=source_type, source_path=("table",), method="pdf-text",
        confidence=0.95, evidence=evidence,
    )


class StructuralEvaluationTests(unittest.TestCase):
    def test_equivalent_identical_total_rows_resolve_as_one_target_group(self):
        main = fact(
            "main", "交易性金融资产", 100,
            row=1, note_reference="7",
        )
        first = fact(
            "total-a", "合计", 100, statement="附注", row=7, role="total",
            measure_role="note_total", note_reference="7",
            source_type="CITED_NOTE", table_title="交易性金融资产",
        )
        second = fact(
            "total-b", "合计", 100, statement="附注", row=10, role="total",
            measure_role="note_total", note_reference="7",
            source_type="CITED_NOTE", table_title="交易性金融资产",
        )

        evaluation = build_structural_evaluation(
            FactBook(FactCollection([main, first, second])),
        )
        resolution = evaluation.note_resolutions[0]

        self.assertEqual("passed", resolution.comparison.status)
        self.assertIn(
            resolution.selection.note_fact.id,
            {first.id, second.id},
        )
        self.assertEqual(
            {first.id, second.id},
            {fact.id for fact in resolution.selection.candidate_facts},
        )

    def test_conflicting_duplicate_total_rows_stay_ambiguous(self):
        main = fact(
            "main", "交易性金融资产", 100,
            row=1, note_reference="7",
        )
        first = fact(
            "total-a", "合计", 100, statement="附注", row=7, role="total",
            measure_role="note_total", note_reference="7",
            source_type="CITED_NOTE", table_title="交易性金融资产",
        )
        second = fact(
            "total-b", "合计", 101, statement="附注", row=10, role="total",
            measure_role="note_total", note_reference="7",
            source_type="CITED_NOTE", table_title="交易性金融资产",
        )

        evaluation = build_structural_evaluation(
            FactBook(FactCollection([main, first, second])),
        )
        resolution = evaluation.note_resolutions[0]

        self.assertEqual("not_verifiable", resolution.comparison.status)
        self.assertEqual("MULTIPLE_TARGETS", resolution.gap.reason)

    def test_concept_alias_row_resolves_against_different_note_title(self):
        main = fact(
            "main", "pl-insurance-finance-result", -100,
            statement="利润表", row=1, note_reference="7",
        )
        main.evidence["raw_label"] = "承保财务损益"
        note = fact(
            "note", "pl-insurance-finance-result", 100,
            statement="附注", row=1, measure_role="note_detail",
            note_reference="7", source_type="CITED_NOTE",
            table_title="净投资回报及保险合同金融变动额",
        )
        note = replace(
            note,
            period=Period(
                "flow",
                start_date="2025-01-01",
                end_date="2025-12-31",
            ),
        )
        note.evidence["raw_label"] = "在损益中确认的保险合同金融变动额"
        note.evidence["concept_match_basis"] = "alias"

        evaluation = build_structural_evaluation(
            FactBook(FactCollection([main, note])),
        )
        resolution = evaluation.note_resolutions[0]

        self.assertEqual("passed", resolution.comparison.status)
        self.assertEqual(note.id, resolution.selection.note_fact.id)

    def test_comprehensive_income_formula_uses_declared_accounting_relation(self):
        facts = [
            fact("net", "净利润", 60, statement="利润表", row=1),
            fact(
                "oci", "其他综合收益的税后净额", 40,
                statement="利润表", row=2,
            ),
            fact(
                "total", "综合收益总额", 100,
                statement="利润表", row=3, role="total",
            ),
        ]

        evaluation = build_structural_evaluation(
            FactBook(FactCollection(facts)),
        )
        check = evaluation.main_total_checks[0]

        self.assertEqual("formula", check.component_source)
        self.assertEqual("comprehensive_income", check.inference_reason)
        self.assertEqual("passed", check.status)
        self.assertEqual(Decimal("100"), check.calculated)

    def test_cash_flow_net_formula_handles_signed_outflow(self):
        facts = [
            fact(
                "inflow", "经营活动现金流入小计", 100,
                statement="现金流量表", row=1,
            ),
            fact(
                "outflow", "经营活动现金流出小计", -60,
                statement="现金流量表", row=2,
            ),
            fact(
                "net", "经营活动产生的现金流量净额", 40,
                statement="现金流量表", row=3, role="total",
            ),
        ]

        evaluation = build_structural_evaluation(
            FactBook(FactCollection(facts)),
        )
        check = evaluation.main_total_checks[0]

        self.assertEqual("formula", check.component_source)
        self.assertEqual("passed", check.status)
        self.assertEqual(Decimal("40"), check.calculated)

    def test_cash_ending_balance_formula_allows_flow_and_as_of_components(self):
        net = fact(
            "net", "现金及现金等价物净增加额", 20,
            statement="现金流量表", row=1,
        )
        opening = replace(
            fact(
                "opening", "加：期初现金及现金等价物余额", 80,
                statement="现金流量表", row=2,
            ),
            period=Period("as_of", as_of="2024-12-31"),
        )
        ending = replace(
            fact(
                "ending", "期末现金及现金等价物余额", 100,
                statement="现金流量表", row=3, role="total",
            ),
            period=Period("as_of", as_of="2025-12-31"),
        )

        evaluation = build_structural_evaluation(
            FactBook(FactCollection([net, opening, ending])),
        )
        check = evaluation.main_total_checks[0]

        self.assertEqual("formula", check.component_source)
        self.assertEqual("ending_cash_balance", check.inference_reason)
        self.assertEqual("passed", check.status)
        self.assertEqual(Decimal("100"), check.calculated)

    def test_equity_statement_is_not_forced_into_vertical_sum_checks(self):
        facts = [
            fact(
                "equity", "综合收益总额", 100,
                statement="股东权益变动表", row=1, role="total",
            ),
        ]

        evaluation = build_structural_evaluation(
            FactBook(FactCollection(facts)),
        )

        self.assertEqual([], evaluation.main_total_checks)

    def test_l3_skips_matrix_and_unnumbered_note_tables(self):
        facts = [
            fact(
                "matrix", "资产合计", 100, statement="附注", row=1,
                role="total", note_reference="10(9)",
                measure_role="note_total",
                table_title="长期股权投资",
            ),
            fact(
                "unnumbered", "合计", 100, statement="附注", row=1,
                role="total", measure_role="note_total",
                table_title="未编号表",
            ),
        ]

        evaluation = build_structural_evaluation(
            FactBook(FactCollection(facts)),
        )

        self.assertEqual([], evaluation.note_total_checks)

    def test_declared_main_total_is_typed_and_passes(self):
        facts = [
            fact("a", "甲", 60, row=1),
            fact("b", "乙", 40, row=2),
            fact("t", "合计", 100, row=3, role="total", components=["a", "b"]),
        ]
        evaluation = build_structural_evaluation(FactBook(FactCollection(facts)))
        self.assertEqual(1, len(evaluation.main_total_checks))
        row = evaluation.main_total_checks[0]
        self.assertEqual("declared", row.component_source)
        self.assertEqual("passed", row.status)
        self.assertEqual(Decimal("100"), row.calculated)
        self.assertEqual((), row.missing_reasons)

    def test_missing_components_is_not_verifiable_not_dropped(self):
        facts = [
            fact("a", "甲", 60, row=1),
            fact("t", "合计", 100, row=2, role="total"),
        ]
        evaluation = build_structural_evaluation(FactBook(FactCollection(facts)))
        self.assertEqual(1, len(evaluation.main_total_checks))
        self.assertEqual("not_verifiable", evaluation.main_total_checks[0].status)
        self.assertIn(
            "component_missing", evaluation.main_total_checks[0].missing_reasons,
        )

    def test_note_single_component_is_not_applicable(self):
        facts = [
            fact("n1", "明细", 60, statement="附注", row=1, measure_role="note_detail"),
            fact(
                "nt", "合计", 60, statement="附注", row=2, role="total",
                measure_role="note_total", components=["n1"], note_reference="7",
            ),
        ]
        evaluation = build_structural_evaluation(FactBook(FactCollection(facts)))
        self.assertEqual([], evaluation.note_total_checks)
        self.assertEqual(1, evaluation.note_single_component_count)

    def test_note_total_with_two_components_pass(self):
        facts = [
            fact("n1", "明细甲", 60, statement="附注", row=1, measure_role="note_detail"),
            fact("n2", "明细乙", 40, statement="附注", row=2, measure_role="note_detail"),
            fact(
                "nt", "合计", 100, statement="附注", row=3, role="total",
                measure_role="note_total", components=["n1", "n2"],
                note_reference="7",
            ),
        ]
        evaluation = build_structural_evaluation(FactBook(FactCollection(facts)))
        self.assertEqual(1, len(evaluation.note_total_checks))
        self.assertEqual("passed", evaluation.note_total_checks[0].status)

    def test_l2_unique_target_resolves(self):
        facts = [
            fact("m", "货币资金", 50, row=1, note_reference="7"),
            fact(
                "n", "货币资金", 50, statement="附注", row=1,
                measure_role="note_total", note_reference="7",
                table_title="货币资金", source_type="CITED_NOTE",
            ),
        ]
        evaluation = build_structural_evaluation(FactBook(FactCollection(facts)))
        self.assertEqual(1, len(evaluation.note_resolutions))
        resolution = evaluation.note_resolutions[0]
        self.assertEqual("passed", resolution.comparison.status)
        self.assertEqual("exact_key", resolution.match_basis)

    def test_l2_multiple_targets_is_not_verifiable(self):
        facts = [
            fact("m", "货币资金", 50, row=1, note_reference="7"),
            fact(
                "n1", "货币资金", 50, statement="附注", row=1,
                measure_role="note_total", note_reference="7",
                table_title="货币资金", source_type="CITED_NOTE",
            ),
            fact(
                "n2", "货币资金", 51, statement="附注", row=2,
                measure_role="note_total", note_reference="7",
                table_title="货币资金", source_type="CITED_NOTE",
            ),
        ]
        evaluation = build_structural_evaluation(FactBook(FactCollection(facts)))
        resolution = evaluation.note_resolutions[0]
        self.assertEqual("not_verifiable", resolution.comparison.status)
        self.assertEqual("MULTIPLE_TARGETS", resolution.gap.reason)


if __name__ == "__main__":
    unittest.main()
