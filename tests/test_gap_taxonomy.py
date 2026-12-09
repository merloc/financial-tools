import unittest

from audit_core.organizer.gap_taxonomy import (
    FORMULA_NOT_DECLARED,
    INTERNAL_COMPONENT_MISSING,
    binding_diagnosis,
    internal_gap_diagnosis,
)


class GapTaxonomyTests(unittest.TestCase):
    def test_note_cell_binding_keeps_actionable_subreason(self):
        subreason, details = binding_diagnosis([
            "column_alignment_uncertain",
            "unit_unbound",
            "currency_unbound",
        ])

        self.assertEqual("currency_unbound", subreason)
        self.assertEqual([
            "column_alignment_uncertain",
            "unit_unbound",
            "currency_unbound",
        ], details)

    def test_concept_candidate_review_is_normalized(self):
        subreason, details = binding_diagnosis([
            "concept_candidate_review",
            "period_unbound",
        ])

        self.assertEqual("period_unbound", subreason)
        self.assertIn("concept_candidate_review", details)

    def test_internal_component_and_formula_gaps_are_stage_reasons(self):
        self.assertEqual(
            (INTERNAL_COMPONENT_MISSING, "component_missing",
             ["component_missing"]),
            internal_gap_diagnosis(["component_missing"]),
        )
        self.assertEqual(
            (FORMULA_NOT_DECLARED, "formula_not_declared",
             ["formula_not_declared"]),
            internal_gap_diagnosis(["formula_not_declared"]),
        )


if __name__ == "__main__":
    unittest.main()
