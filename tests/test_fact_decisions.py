import unittest
from dataclasses import replace
from decimal import Decimal

from audit_core.facts import AmountFact, Period, ReferenceTarget, resolve_target
from audit_core.presentation_rules import PresentationRule, compare_facts
from audit_core.presentation_rules import load_presentation_rules, select_presentation_rule
from audit_core.reference_binding import bind_references
from audit_core.extraction.regions import select_note_pages
from audit_core.extraction.note_tree import build_note_tree
from audit_core.note_resolution import resolve_period
from audit_core.note_resolution import compare_amounts
from audit_core.extraction.document import image_table_regions
from audit_core.candidate_search import candidate_decisions
from audit_core.semantics.relations import Derivation, derive_amount
import pymupdf as fitz
from pathlib import Path


class FactDecisionTests(unittest.TestCase):
    def setUp(self):
        self.period = Period("as_of", as_of="2024-12-31", restatement="original")
        self.target = ReferenceTarget("hash", "insurer", "合并", "资产负债表", "cash", self.period,
                                      ("54", "1"), "carrying_amount", "人民币", "百万元")
        self.fact = AmountFact("cell-1", "hash", "1,000", Decimal(1000), 253, "cell:1:2", "insurer",
                               "合并", "cash", self.period, "carrying_amount", "人民币", "百万元",
                               "CITED_NOTE", ("54", "1"))

    def test_unique_source_is_independent_of_main_amount(self):
        status, selected, decisions = resolve_target(self.target, [self.fact])
        self.assertEqual(("CONFIRMED", "cell-1"), (status, selected.id))
        self.assertTrue(decisions[0].selected)
        self.assertEqual("1000", self.fact.to_dict()["value"])

    def test_missing_scope_or_period_does_not_confirm(self):
        for fact in (replace(self.fact, scope="unknown"),
                     replace(self.fact, period=Period("as_of", as_of=""))):
            with self.subTest(fact=fact):
                status, selected, decisions = resolve_target(self.target, [fact])
                self.assertEqual("EVIDENCE_INCOMPLETE", status)
                self.assertIsNone(selected)
                self.assertIn("UNKNOWN", decisions[0].constraints.values())

    def test_equal_amounts_in_distinct_cells_remain_competing(self):
        second = replace(self.fact, id="cell-2", page=254, location="cell:5:2")
        status, selected, decisions = resolve_target(self.target, [self.fact, second])
        self.assertEqual("MULTIPLE_AMOUNT_CANDIDATES", status)
        self.assertIsNone(selected)
        self.assertEqual(2, len(decisions))

    def test_opening_and_closing_periods_conflict(self):
        opening = replace(self.fact, period=Period("as_of", as_of="2024-01-01", restatement="original"))
        status, selected, decisions = resolve_target(self.target, [opening])
        self.assertEqual("NOT_FOUND_AMOUNT", status)
        self.assertEqual("CONFLICT", decisions[0].constraints["period"])

    def test_unknown_restatement_needs_evidence_and_convertible_units_remain_candidates(self):
        unknown = replace(self.fact, period=replace(self.period, restatement="unknown"))
        self.assertEqual("EVIDENCE_INCOMPLETE", resolve_target(self.target, [unknown])[0])
        converted = replace(self.fact, unit="千元")
        self.assertEqual("CONFIRMED", resolve_target(self.target, [converted])[0])
        self.assertEqual("NOT_FOUND_AMOUNT", resolve_target(self.target,
                         [replace(self.fact, unit="百万美元")])[0])

    def test_presentation_mapping_is_selected_by_evidence_not_amount(self):
        source = replace(self.fact, raw_amount="3,415", value=Decimal(3415),
                         measure_role="expense_occurrence", concept_id="expense",
                         evidence={"presentation": "expense_positive"})
        main = replace(self.fact, id="main", raw_amount="(3,415)", value=Decimal(-3415),
                       measure_role="profit_effect", concept_id="expense")
        rule = PresentationRule("expense_direction", "1", "expense", "expense_occurrence",
                                "profit_effect", Decimal(-1), "presentation", "expense_positive")
        self.assertEqual("MATCHED_AFTER_PRESENTATION_MAPPING", compare_facts(main, source, [rule])["status"])
        self.assertEqual("SIGN_CONVENTION_DIFFERENCE", compare_facts(main, source)["status"])
        reversal = compare_facts(replace(main, raw_amount="307", value=Decimal(307)),
                                 replace(source, raw_amount="(307)", value=Decimal(-307)), [rule])
        self.assertEqual("MATCHED_AFTER_PRESENTATION_MAPPING", reversal["status"])
        real_difference = compare_facts(main, replace(source, raw_amount="3,400", value=Decimal(3400)), [rule])
        self.assertEqual(("DIFFERENT", "-15000000"),
                         (real_difference["status"], real_difference["normalized_difference"]))

    def test_unit_conversion_precision_and_currency(self):
        main = replace(self.fact, raw_amount="1.00", value=Decimal("1.00"), unit="百万元")
        source = replace(self.fact, raw_amount="1,000", value=Decimal(1000), unit="千元")
        result = compare_facts(main, source)
        self.assertEqual(("MATCHED", "0.001"), (result["status"], result["unit_factor"]))
        self.assertEqual("NOT_COMPARABLE", compare_facts(main, replace(source, currency="美元"))["status"])

    def test_reference_scope_uses_note_evidence_in_reversed_order(self):
        columns = [{"scope": "合并"}, {"scope": "公司"}]
        indexed = {("合并", (8, None)): [], ("公司", (54, 1)): []}
        self.assertEqual({(54, 1): "公司", (8, None): "合并"},
                         bind_references([(54, 1), (8, None)], columns, indexed))
        self.assertEqual({(8, None): None},
                         bind_references([(8, None)], columns,
                                         {("合并", (8, None)): [], ("公司", (8, None)): []}))
        self.assertEqual({(19, None): "合并"}, bind_references(
            [(19, None)], columns,
            {("合并", (19, None)): [{"title": "固定资产"}],
             ("公司", (19, None)): [{"title": "可比公司法"}]}, "固定资产"))

    def test_explicit_note_section_before_later_statement_is_searched(self):
        pages = [{"page": 1, "raw": "合并财务报表项目附注\n8 货币资金\n合计\n100"},
                 {"page": 2, "raw": "8 货币资金（续）\n合计\n90"},
                 {"page": 3, "raw": "资产负债表\n货币资金\n8\n100"}]
        selected, regions = select_note_pages(pages, [{"name": "资产负债表", "pages": [pages[2]]}])
        self.assertEqual([1, 2], [page["page"] for page in selected])
        self.assertEqual(["explicit_heading", "explicit_heading"], [r["basis"] for r in regions])
        tree = build_note_tree([{"ref": (54, 1), "scope": "公司", "scope_basis": "heading:page:1:line:1",
                                 "title": "货币资金", "page_number": 1, "start": 3, "end": 9}])
        self.assertEqual((["54", "1"], ["54"], "公司"),
                         (tree[0]["path"], tree[0]["parent_path"], tree[0]["scope"]))

    def test_unknown_period_type_is_not_treated_as_matching(self):
        item = {"period": "2024", "period_type": None, "restated": None,
                "currency": "人民币", "unit": "百万元", "confidence": 0.9}
        self.assertEqual("PERIOD_NOT_BOUND",
                         resolve_period([item], "2024", "balance", ("人民币", "百万元"))[0])

    def test_full_period_headers_reject_opening_and_interim_flow_as_annual_match(self):
        base = {"period_type": "flow", "restated": False, "currency": "人民币",
                "unit": "百万元", "confidence": 0.9, "raw_amount": "10", "value": "10"}
        self.assertEqual("PERIOD_NOT_BOUND", resolve_period(
            [{**base, "period": "2024"}], "2024年6月30日", "flow", ("人民币", "百万元"))[0])
        self.assertEqual("PERIOD_NOT_BOUND", resolve_period(
            [{**base, "period": "2024"}], "2024年1月1日", "balance", ("人民币", "百万元"))[0])
        self.assertEqual("CONFIRMED", resolve_period(
            [{**base, "period": "2024"}], "2024年度", "flow", ("人民币", "百万元"))[0])

    def test_legacy_comparison_converts_units_and_keeps_trace(self):
        code, status, difference, trace = compare_amounts(
            Decimal("1.00"), Decimal(1000), 0.95, main_unit="百万元", note_unit="千元",
            main_raw="1.00", note_raw="1,000")
        self.assertEqual(("MATCHED", "一致", Decimal(0)), (code, status, difference))
        self.assertEqual(("0.001", "0.0055", "1"),
                         (trace["unit_factor"], trace["tolerance"], trace["normalized_note"]))
        self.assertEqual("DIFFERENT", compare_amounts(
            Decimal(1), Decimal(998), 0.95, main_unit="百万元", note_unit="千元",
            main_raw="1.000", note_raw="998")[0])

    def test_configured_presentation_rule_keeps_real_difference(self):
        path = Path(__file__).resolve().parents[1] / "config" / "presentation_rules.json"
        rules, metadata = load_presentation_rules(path)
        rule = select_presentation_rule(rules, "利润表", "信用减值损失", "信用减值损失")
        self.assertEqual("expense_occurrence_to_profit_effect", rule["id"])
        matched = compare_amounts(Decimal(-3415), Decimal(3415), 0.95,
                                  main_raw="(3,415)", note_raw="3,415", presentation_rule=rule)
        self.assertEqual("MATCHED_AFTER_PRESENTATION_MAPPING", matched[0])
        different = compare_amounts(Decimal(-3415), Decimal(3400), 0.95,
                                    main_raw="(3,415)", note_raw="3,400", presentation_rule=rule)
        self.assertEqual(("DIFFERENT", Decimal(-15)), (different[0], different[2]))
        self.assertEqual("LOW_CONFIDENCE", compare_amounts(
            Decimal(-3415), Decimal(3415), 0.6, presentation_rule=rule)[0])
        self.assertIsNone(select_presentation_rule(rules, "资产负债表", "递延所得税负债", "递延所得税负债"))
        self.assertIsNone(select_presentation_rule(rules, "利润表", "减：信用减值损失", "信用减值损失"))
        self.assertTrue(metadata["sha256"])

    def test_candidate_exclusion_does_not_use_amount(self):
        candidate = {"id": "cell-a", "scope": "公司", "period": "2024", "period_type": "balance",
                     "currency": "人民币", "unit": "百万元", "match_basis": "原文科目",
                     "source_type": "CITED_NOTE", "value": "100"}
        first = candidate_decisions([candidate], scope="合并", period="2024", period_type="balance",
                                    currency="人民币", unit="百万元")
        second = candidate_decisions([{**candidate, "value": "999"}], scope="合并", period="2024",
                                     period_type="balance", currency="人民币", unit="百万元")
        self.assertEqual(first, second)
        self.assertEqual("excluded", first[0]["status"])
        wrong_unit = candidate_decisions([{**candidate, "scope": "合并", "unit": "百万美元"}],
                                         scope="合并", period="2024", period_type="balance",
                                         currency="人民币", unit="百万元")
        self.assertEqual("CONFLICT", wrong_unit[0]["constraints"]["unit"])

    def test_derivation_rejects_cycles_and_incomplete_groups(self):
        facts = {"a": self.fact, "b": replace(self.fact, id="b", value=Decimal(25))}
        complete = Derivation("sum", "reported_group", "sum", (("a", Decimal(1)), ("b", Decimal(1))),
                              "two exclusive columns exhaust the group", True)
        self.assertEqual(("DERIVED", Decimal(1025)), derive_amount(complete, facts))
        self.assertEqual("INCOMPLETE_DERIVATION", derive_amount(
            replace(complete, mutually_exclusive=False), facts)[0])
        self.assertEqual("CIRCULAR_DERIVATION", derive_amount(
            replace(complete, target_fact_id="a"), facts)[0])

    def test_large_unreadable_image_region_is_flagged_separately(self):
        page = fitz.Rect(0, 0, 1000, 1000)
        blocks = [{"type": 0, "bbox": (0, 0, 1000, 100),
                   "lines": [{"spans": [{"text": "Readable narrative remains on this page"}]}]},
                  {"type": 1, "bbox": (100, 200, 900, 800)}]
        self.assertEqual([fitz.Rect(100, 200, 900, 800)], image_table_regions(blocks, page))


if __name__ == "__main__":
    unittest.main()
