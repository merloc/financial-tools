import unittest

from audit_core.extractor.facts import _concept_candidates, _match_concept
from audit_core.semantics.terminology import TerminologyStore


def store():
    def term(term_id, name, aliases=()):
        return {
            "id": term_id, "standard_name": name, "category": "资产",
            "statements": ["资产负债表"], "aliases": list(aliases) or [name],
            "industries": [], "value_type": "amount", "enabled": True,
            "variants": [], "level": 0, "priority": 0, "parent_id": None,
            "note_patterns": [],
        }
    return TerminologyStore([
        term("bs-cash", "货币资金"),
        term("bs-receivable", "应收账款"),
    ], 1, "test")


class SemanticMatchingTests(unittest.TestCase):
    def test_normalized_variant_binds_with_score_evidence(self):
        candidates = store().match("货币資金", statement="资产负债表")
        self.assertEqual(1, len(candidates))
        winner = candidates[0]
        self.assertEqual("normalized", winner["match_basis"])
        self.assertEqual(0.98, winner["match_score"])
        self.assertFalse(winner["requires_review"])
        concept_id, name, basis, reasons = _match_concept(
            store(), "货币資金", "资产负债表", "",
        )
        self.assertEqual("bs-cash", concept_id)
        self.assertEqual("货币资金", name)
        self.assertEqual("normalized", basis)
        self.assertEqual([], reasons)

    def test_exact_match_is_not_downgraded_by_similar_terms(self):
        base = store()
        entries = [dict(item) for item in base.entries]
        entries.append({
            "id": "bs-monetary-assets", "standard_name": "货币资产", "category": "资产",
            "statements": ["资产负债表"], "aliases": ["货币资产"], "industries": [],
            "value_type": "amount", "enabled": True, "variants": [], "level": 0,
            "priority": 0, "parent_id": None, "note_patterns": [],
        })
        expanded = TerminologyStore(entries, 1, "test")
        candidates = expanded.match("货币资金", statement="资产负债表")
        self.assertEqual(1, len(candidates))
        self.assertEqual("bs-cash", candidates[0]["id"])
        self.assertEqual("exact", candidates[0]["match_basis"])

    def test_fuzzy_candidate_is_reported_but_not_auto_bound(self):
        candidates = store().match("货币资全", statement="资产负债表")
        self.assertEqual(1, len(candidates))
        self.assertEqual("fuzzy", candidates[0]["match_basis"])
        self.assertTrue(candidates[0]["requires_review"])
        concept_id, _name, basis, reasons = _match_concept(
            store(), "货币资全", "资产负债表", "",
        )
        self.assertEqual("", concept_id)
        self.assertIn("fuzzy:", basis)
        self.assertEqual(["concept_candidate_review"], reasons)

    def test_ambiguous_candidates_do_not_auto_bind(self):
        candidates = store().match("货币资", statement="资产负债表")
        self.assertGreaterEqual(len(candidates), 1)
        concept_id, _name, basis, reasons = _match_concept(
            store(), "货币资", "资产负债表", "",
        )
        self.assertEqual("", concept_id)
        self.assertTrue(any(reason.startswith("concept_") for reason in reasons))

    def test_bilingual_label_matches_an_independent_cjk_segment(self):
        def term(term_id, name, aliases=()):
            return {
                "id": term_id, "standard_name": name, "category": "资产",
                "statements": ["利润表"], "aliases": list(aliases) or [name],
                "industries": ["保险"], "value_type": "amount", "enabled": True,
                "variants": [], "level": 0, "priority": 0, "parent_id": None,
                "note_patterns": [],
            }
        bilingual = TerminologyStore([
            term("pl-investment-return", "投资回报"),
            term("pl-net-investment-result", "净投资业绩", ["净投资收益"]),
        ], 1, "test")
        labels = _concept_candidates("Investment return投資回報")
        self.assertIn(("cjk", "投資回報"), [(item["kind"], item["text"]) for item in labels])
        concept_id, _name, basis, reasons = _match_concept(
            bilingual, "Investment return投資回報", "利润表", "保险",
        )
        self.assertEqual("pl-investment-return", concept_id)
        self.assertEqual("cjk_exact", basis)
        self.assertEqual([], reasons)

    def test_common_period_prefix_is_removed_only_for_core_matching(self):
        concept_id, _name, basis, reasons = _match_concept(
            store(), "本期货币资金", "资产负债表", "",
        )
        self.assertEqual("bs-cash", concept_id)
        self.assertEqual("normalized_core", basis)
        self.assertEqual([], reasons)

    def test_merged_or_structural_labels_never_bind(self):
        merged = "InsuranceInsuranceservicerevenueexpenses保險服務費用保險服務收入"
        structural = "Notes$’0002025"
        for label in (merged, structural, "fortheyearended", "中國太平保險控股有限公司2025年報"):
            with self.subTest(label=label):
                concept_id, _name, _basis, reasons = _match_concept(
                    store(), label, "利润表", "保险",
                )
                self.assertEqual("", concept_id)
                self.assertIn("concept_unknown", reasons)

    def test_multiple_bilingual_segments_can_resolve_to_one_concept(self):
        label = "Net cash flow經營活動現金淨額"
        candidates = _concept_candidates(label)
        self.assertIn("cjk", {item["kind"] for item in candidates})
        self.assertIn("latin", {item["kind"] for item in candidates})


if __name__ == "__main__":
    unittest.main()
