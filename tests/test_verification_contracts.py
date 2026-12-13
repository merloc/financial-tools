import unittest

from audit_core.contracts.results import (
    RESULT_SCHEMA_VERSION,
    CheckResult,
    UnifiedResultEnvelope,
)


class VerificationContractTests(unittest.TestCase):
    def test_check_result_level_roundtrip(self):
        check = CheckResult(
            key="k", kind="numeric_reconciliation", source_id="s",
            source_name="sample.pdf", conclusion="一致",
            check_level="L1", check_domain="data_verification",
        )
        restored = CheckResult.from_dict(check.to_dict())
        self.assertEqual("L1", restored.check_level)
        self.assertEqual("data_verification", restored.check_domain)

    def test_v1_envelope_without_level_is_readable(self):
        payload = {
            "schema_version": 1,
            "source": {"id": "s", "name": "sample.pdf"},
            "checks": [{
                "key": "k", "kind": "numeric_reconciliation",
                "source_id": "s", "source_name": "sample.pdf",
            }],
        }
        envelope = UnifiedResultEnvelope.from_dict(payload)
        self.assertEqual("", envelope.checks[0].check_level)
        self.assertEqual("", envelope.checks[0].check_domain)

    def test_writer_uses_schema_v2(self):
        self.assertEqual(2, RESULT_SCHEMA_VERSION)
        envelope = UnifiedResultEnvelope(source={"id": "s"})
        self.assertEqual(2, envelope.to_dict()["schema_version"])


if __name__ == "__main__":
    unittest.main()
