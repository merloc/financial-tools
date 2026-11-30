import unittest
from decimal import Decimal

from audit_core.contracts.results import (
    CheckResult,
    ReviewDecision,
    UnifiedResultEnvelope,
)
from audit_core.facts import (
    AmountFact,
    CandidateDecision,
    Period,
    ReferenceTarget,
)


class DomainContractTests(unittest.TestCase):
    def test_explicit_fact_target_and_decision_contracts(self):
        period = Period("as_of", as_of="2024-12-31", restatement="original")
        target = ReferenceTarget("hash", "insurer", "合并", "资产负债表", "cash", period,
                                 ("54", "1"), "carrying_amount", "人民币", "百万元")
        fact = AmountFact("fact-1", "hash", "1,000", Decimal(1000), 253, "cell:1:2", "insurer",
                          "合并", "cash", period, "carrying_amount", "人民币", "百万元",
                          "CITED_NOTE", ("54", "1"))
        decision = CandidateDecision(fact.id, {"scope": "MATCH"}, (), True)
        self.assertEqual("1000", fact.to_dict()["value"])
        self.assertIsInstance(AmountFact.from_dict(fact.to_dict()), AmountFact)
        self.assertIsInstance(CandidateDecision.from_dict(decision.to_dict()), CandidateDecision)
        self.assertEqual(target.reference_path, ("54", "1"))

    def test_envelope_roundtrip_preserves_checks_and_reviews(self):
        check = CheckResult(
            key="source:BS01-合并2024",
            kind="numeric_reconciliation",
            source_id="source",
            source_name="sample.pdf",
            category="资产负债表",
            scope="合并 2024",
            period="2024",
            title="资产=负债+权益",
            conclusion="一致",
            display_id="BS01-合并2024",
        )
        envelope = UnifiedResultEnvelope(
            source={"id": "source", "name": "sample.pdf"},
            checks=[check],
        )
        envelope.with_review(ReviewDecision(result_key=check.key, decision="不一致"))
        restored = UnifiedResultEnvelope.from_dict(envelope.to_dict())
        self.assertEqual(check.key, restored.checks[0].key)
        self.assertEqual(check.display_id, restored.checks[0].display_id)
        self.assertEqual("不一致", envelope.checks[0].review.decision)
        self.assertEqual(check.key, restored.reviews[0].result_key)


if __name__ == "__main__":
    unittest.main()
