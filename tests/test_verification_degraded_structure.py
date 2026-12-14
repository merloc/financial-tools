import unittest
from decimal import Decimal

from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.verification.executor import VerificationExecutor
from audit_core.organizer.verification.plan import create_plan
from audit_core.organizer.verification.policy import load_verification_policy
from audit_core.organizer.verification.structure import build_structural_evaluation


def _fact(
    fact_id,
    value,
    *,
    row,
    column=1,
    role="item",
    components=None,
    concept="",
    statement="资产负债表",
    period=None,
    scope="合并",
    currency="人民币",
    unit="百万元",
    table_id="T1",
):
    evidence = {
        "raw_label": "合计" if role in {"total", "subtotal"} else f"项目{row}",
        "statement_type": statement,
        "table_id": table_id,
        "table_title": "",
        "row_index": row,
        "column_index": column,
        "row_role": role,
        "note_reference": "7" if statement == "附注" else "",
    }
    if components is not None:
        evidence["component_fact_ids"] = list(components)
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=10,
        location=f"{table_id}:{row}:{column}",
        entity="issuer",
        scope=scope,
        concept_id=concept,
        period=period or Period("as_of", as_of="2025-12-31"),
        measure_role="note_total" if statement == "附注" and role == "total" else (
            "note_detail" if statement == "附注" else "reported_amount"
        ),
        currency=currency,
        unit=unit,
        source_type="CITED_NOTE" if statement == "附注" else "GENERIC_TABLE",
        source_path=(table_id,),
        method="pdf-text",
        confidence=0.9,
        evidence=evidence,
    )


def _run(facts, level):
    evaluation = build_structural_evaluation(
        FactBook(FactCollection(facts)),
        source_id="src",
        source_name="sample.pdf",
    )
    return VerificationExecutor(
        create_plan(level.lower(), (level,))
    ).execute(evaluation)


class DegradedStructuralVerificationTests(unittest.TestCase):
    def test_l1_explicit_total_passes_without_canonical_concepts(self):
        facts = [
            _fact("a", 60, row=1),
            _fact("b", 40, row=2),
            _fact("t", 100, row=3, role="total", components=["a", "b"]),
        ]
        run = _run(facts, "L1")

        self.assertEqual("一致", run.checks[0].conclusion)
        self.assertEqual("explicit_role", run.checks[0].metadata["role_basis"])
        self.assertFalse(any(fact.concept_id for fact in facts))

    def test_numeric_closure_creates_structural_candidate(self):
        run = _run([
            _fact("a", 60, row=1),
            _fact("b", 40, row=2),
            _fact("t", 100, row=3),
        ], "L1")

        self.assertEqual(1, len(run.checks))
        self.assertEqual("一致", run.checks[0].conclusion)
        check = run.checks[0]
        self.assertEqual("numeric_closure", check.metadata["role_basis"])
        self.assertEqual(1, check.metadata["block_start_row"])
        self.assertEqual(2, check.metadata["block_end_row"])
        self.assertEqual(3, check.metadata["total_row"])
        self.assertEqual(1, run.level_metrics["L1"]["numeric_closure_candidates"])

    def test_multiple_numeric_closures_are_ambiguous(self):
        run = _run([
            _fact("a", 10, row=1),
            _fact("b", 20, row=2),
            _fact("c", 30, row=3),
            _fact("d", 60, row=4),
        ], "L1")

        self.assertEqual("无法核对", run.checks[0].conclusion)
        self.assertEqual("candidate_ambiguous", run.checks[0].resolution_status)
        self.assertEqual(1, run.level_metrics["L1"]["candidate_ambiguous"])

    def test_known_dimension_conflict_blocks_explicit_total(self):
        run = _run([
            _fact(
                "a", 60, row=1,
                period=Period("as_of", as_of="2025-12-31"),
            ),
            _fact(
                "b", 40, row=2,
                period=Period("as_of", as_of="2024-12-31"),
            ),
            _fact(
                "t", 100, row=3, role="total",
                components=["a", "b"],
                period=Period("as_of", as_of="2025-12-31"),
            ),
        ], "L1")

        self.assertEqual("无法核对", run.checks[0].conclusion)
        self.assertEqual("dimension_conflict", run.checks[0].resolution_status)
        self.assertEqual("conflict", run.checks[0].metadata["dimension_status"])

    def test_unknown_dimensions_pass_with_review_flag(self):
        facts = [
            _fact("a", 60, row=1, period=Period("unknown")),
            _fact("b", 40, row=2, period=Period("unknown")),
            _fact(
                "t", 100, row=3, role="total", components=["a", "b"],
                period=Period("unknown"),
            ),
        ]
        run = _run(facts, "L1")

        self.assertEqual("一致", run.checks[0].conclusion)
        self.assertEqual("unknown", run.checks[0].metadata["dimension_status"])
        self.assertIn("period", run.checks[0].metadata["dimension_unknown"])
        self.assertTrue(run.checks[0].metadata["review_required"])

    def test_missing_physical_structure_creates_explicit_gap(self):
        fact = _fact("t", 100, row=1, role="total")
        fact = AmountFact.from_dict({
            **fact.to_dict(),
            "evidence": {
                **fact.evidence,
                "row_index": None,
                "column_index": None,
            },
        })
        run = _run([fact], "L1")

        self.assertEqual([], run.checks)
        self.assertEqual("structure_incomplete", run.gaps[0].reason_code)
        self.assertEqual(1, run.level_metrics["L1"]["structure_incomplete"])

    def test_missing_total_candidate_is_layer_gap_not_fact_loss(self):
        run = _run([
            _fact("a", 10, row=1),
            _fact("b", 20, row=2),
            _fact("c", 25, row=3),
        ], "L1")

        self.assertEqual([], run.checks)
        self.assertEqual("candidate_not_found", run.gaps[0].reason_code)
        self.assertEqual(1, run.level_metrics["L1"]["candidate_not_found"])

    def test_l3_note_total_uses_structure_without_concepts(self):
        run = _run([
            _fact("n1", 60, row=1, statement="附注"),
            _fact("n2", 40, row=2, statement="附注"),
            _fact(
                "nt", 100, row=3, role="total", statement="附注",
                components=["n1", "n2"], table_id="N1",
            ),
        ], "L3")

        self.assertEqual("一致", run.checks[0].conclusion)
        self.assertEqual("附注内部勾稽", run.checks[0].category)

    def test_same_total_row_across_columns_compacts_unverifiable_checks(self):
        facts = [
            _fact("t0", 100, row=3, column=0, role="total"),
            _fact("t1", 200, row=3, column=1, role="total"),
            _fact("t2", 300, row=3, column=2, role="total"),
        ]
        run = _run(facts, "L1")

        self.assertEqual(1, len(run.checks))
        self.assertEqual(1, len(run.gaps))
        check = run.checks[0]
        self.assertEqual("无法核对", check.conclusion)
        self.assertEqual([0, 1, 2], check.metadata["column_indexes"])
        self.assertEqual(3, check.metadata["column_count"])
        self.assertEqual(
            {"total:column0", "total:column1", "total:column2"},
            {item["role"] for item in check.evidence},
        )

    def test_same_total_row_across_passed_columns_stays_one_check(self):
        facts = []
        for column, (first, second) in enumerate(((60, 40), (70, 30), (80, 20))):
            facts.extend([
                _fact(f"a{column}", first, row=1, column=column),
                _fact(f"b{column}", second, row=2, column=column),
                _fact(
                    f"t{column}", 100, row=3, column=column, role="total",
                    components=[f"a{column}", f"b{column}"],
                ),
            ])

        run = _run(facts, "L1")

        self.assertEqual(1, len(run.checks))
        check = run.checks[0]
        self.assertEqual("一致", check.conclusion)
        self.assertEqual([0, 1, 2], check.metadata["column_indexes"])
        self.assertEqual(
            {"passed"},
            {item["status"] for item in check.metadata["column_details"]},
        )

    def test_verification_policy_loads_through_manifest(self):
        policy = load_verification_policy()
        self.assertTrue(policy.allow_incomplete_facts)
        self.assertTrue(policy.allow_numeric_closure)
        self.assertEqual(2, policy.min_components)
        self.assertFalse(policy.amount_only_match)
        self.assertEqual(64, len(policy.sha256))

if __name__ == "__main__":
    unittest.main()
