import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from audit_core.config import load_config
from audit_core.facts import AmountFact, Period
from audit_core.organizer.gap_taxonomy import (
    GapTaxonomyPolicy,
    binding_diagnosis,
    internal_gap_diagnosis,
    target_fact_diagnosis,
)
from audit_core.organizer.gap_taxonomy_config import load_gap_taxonomy_policy


def _amount(concept, period, *, fact_id, restatement="unknown"):
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount="1",
        value=Decimal("1"),
        page=1,
        location=fact_id,
        entity="issuer",
        scope="consolidated",
        concept_id=concept,
        period=period,
        measure_role="note_total",
        currency="CNY",
        unit="M",
        source_type="CITED_NOTE",
        source_path=(fact_id,),
        evidence={"raw_label": concept, "statement_type": "note"},
    )


class GapTaxonomyConfigTests(unittest.TestCase):
    def test_manifest_loads_gap_taxonomy_policy_with_digest(self):
        artifact = load_config("gap_taxonomy")
        self.assertEqual(1, artifact.payload["schema_version"])
        self.assertEqual(64, len(artifact.sha256))
        policy = load_gap_taxonomy_policy()
        self.assertEqual("2026.12.09", policy.taxonomy_version)
        self.assertEqual(64, len(policy.sha256))
        self.assertEqual("period_unbound", policy.cell_binding_subreason_priority[0])

    def test_binding_priority_can_be_overridden_without_changing_details(self):
        policy = GapTaxonomyPolicy(
            cell_binding_subreason_priority=(
                "unit_unbound",
                "currency_unbound",
                "period_unbound",
                "scope_unbound",
                "invalid_amount",
                "concept_ambiguous",
            ),
        )

        subreason, details = binding_diagnosis(
            ["currency_unbound", "unit_unbound"], policy=policy,
        )

        self.assertEqual("unit_unbound", subreason)
        self.assertEqual(["currency_unbound", "unit_unbound"], details)

    def test_target_priority_can_choose_period_before_restatement(self):
        main = _amount(
            "same", Period("as_of", as_of="2025-12-31"),
            fact_id="main", restatement="original",
        )
        targets = [
            _amount(
                "same", Period("as_of", as_of="2024-12-31"),
                fact_id="period", restatement="original",
            ),
            _amount(
                "same", Period("as_of", as_of="2025-12-31", restatement="restated"),
                fact_id="restatement", restatement="restated",
            ),
        ]
        policy = GapTaxonomyPolicy(
            target_fact_subreason_priority=(
                "period_mismatch",
                "restatement_mismatch",
                "concept_mismatch",
                "no_total",
            ),
        )

        self.assertEqual(
            "restatement_mismatch",
            target_fact_diagnosis(main, targets)[0],
        )
        self.assertEqual(
            "period_mismatch",
            target_fact_diagnosis(main, targets, policy=policy)[0],
        )

    def test_internal_priority_can_choose_formula_first(self):
        policy = GapTaxonomyPolicy(
            internal_subreason_priority=(
                "formula_not_declared",
                "component_missing",
            ),
        )

        self.assertEqual(
            "INTERNAL_COMPONENT_MISSING",
            internal_gap_diagnosis(
                ["component_missing", "formula_not_declared"],
            )[0],
        )
        self.assertEqual(
            "FORMULA_NOT_DECLARED",
            internal_gap_diagnosis(
                ["component_missing", "formula_not_declared"],
                policy=policy,
            )[0],
        )

    def test_non_period_dimension_conflicts_are_not_period_mismatch(self):
        main = _amount(
            "same", Period("as_of", as_of="2025-12-31"), fact_id="main",
        )
        target = _amount(
            "same", Period("as_of", as_of="2025-12-31"), fact_id="target",
        )

        for field, value in (
            ("scope", "parent"),
            ("currency", "HKD"),
            ("unit", "K"),
        ):
            with self.subTest(field=field):
                changed = replace(target, **{field: value})
                subreason, details = target_fact_diagnosis(main, [changed])
                self.assertNotEqual("period_mismatch", subreason)
                self.assertEqual([], details)

    def test_invalid_priority_config_is_rejected(self):
        payload = {
            "schema_version": 1,
            "taxonomy_version": "test",
            "cell_binding_subreason_priority": [
                "period_unbound", "period_unbound",
            ],
            "cell_binding_reason_aliases": {},
            "target_fact_subreason_priority": [
                "no_total", "concept_mismatch",
                "restatement_mismatch", "period_mismatch",
            ],
            "internal_subreason_priority": [
                "component_missing", "formula_not_declared",
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gap_taxonomy.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_gap_taxonomy_policy(path)


if __name__ == "__main__":
    unittest.main()
