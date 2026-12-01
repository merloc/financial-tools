import unittest

from audit_core.extractor.facts import _match_concept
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


if __name__ == "__main__":
    unittest.main()
