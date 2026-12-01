import ast
import inspect
import json
import unittest
from dataclasses import fields
from pathlib import Path

from audit_core.contracts import audit_api as contracts
from audit_core.contracts.results import CheckResult, UnifiedResultEnvelope
from application import audit_api


ROOT = Path(__file__).resolve().parents[1]


class PublicAuditApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = json.loads(
            (ROOT / "tests" / "contracts" / "audit_api_v1.json").read_text(encoding="utf-8")
        )

    def test_public_exports_are_frozen(self):
        self.assertEqual(self.snapshot["all"], audit_api.__all__)
        for name in audit_api.__all__:
            self.assertTrue(hasattr(audit_api, name))

    def test_public_function_signatures_are_frozen(self):
        for name, expected in self.snapshot["functions"].items():
            signature = inspect.signature(getattr(audit_api, name))
            self.assertEqual(expected["parameters"], list(signature.parameters))
            for parameter, default in expected["defaults"].items():
                self.assertEqual(default, signature.parameters[parameter].default)
        run_signature = inspect.signature(audit_api.run_reconciliation)
        self.assertEqual(
            inspect.Parameter.KEYWORD_ONLY,
            run_signature.parameters["progress"].kind,
        )
        self.assertEqual(
            inspect.Parameter.KEYWORD_ONLY,
            run_signature.parameters["cancel"].kind,
        )

    def test_public_states_errors_and_formats_are_frozen(self):
        self.assertEqual(tuple(self.snapshot["run_statuses"]), contracts.RUN_STATUSES)
        self.assertEqual(tuple(self.snapshot["file_statuses"]), contracts.FILE_STATUSES)
        self.assertEqual(tuple(self.snapshot["acceptance_statuses"]), contracts.ACCEPTANCE_STATUSES)
        self.assertEqual(tuple(self.snapshot["metric_statuses"]), contracts.METRIC_STATUSES)
        self.assertEqual(tuple(self.snapshot["error_codes"]), contracts.ERROR_CODES)
        self.assertEqual(tuple(self.snapshot["supported_modes"]), contracts.SUPPORTED_MODES)
        self.assertEqual(tuple(self.snapshot["supported_profiles"]), contracts.SUPPORTED_PROFILES)
        self.assertEqual(
            tuple(self.snapshot["supported_export_formats"]),
            contracts.SUPPORTED_EXPORT_FORMATS,
        )
        self.assertEqual(
            tuple(self.snapshot["run_metric_names"]), contracts.RUN_METRIC_NAMES,
        )
        self.assertEqual(
            tuple(self.snapshot["file_metric_names"]), contracts.FILE_METRIC_NAMES,
        )
        self.assertEqual(1, contracts.PUBLIC_AUDIT_API_SCHEMA_VERSION)

    def test_request_and_result_roundtrip(self):
        request = contracts.ReconciliationRunRequest(
            input_paths=("a.pdf",),
            output_dir="output",
            mode="extraction",
            execution=contracts.ExecutionOptions(workers=1, timeout_seconds=30, fail_fast=True),
            acceptance=contracts.AcceptanceOptions(profile="strict", golden_dir="golden"),
        )
        restored_request = contracts.ReconciliationRunRequest.from_dict(request.to_dict())
        self.assertEqual(request, restored_request)

        envelope = UnifiedResultEnvelope(
            source={"id": "source", "name": "a.pdf", "sha256": "abc"},
            facts=[{"id": "fact-1", "value": "100"}],
            checks=[CheckResult(
                key="source:check-1", display_id="check-1", kind="numeric_reconciliation",
                source_id="source", source_name="a.pdf", conclusion="一致",
            )],
            coverage={"status": "COVERED"},
        )
        result = contracts.ReconciliationRunResult(
            schema_version=contracts.PUBLIC_RUN_SCHEMA_VERSION,
            run_id="run-1",
            status="completed",
            app_version="1.0.18",
            api_version="1",
            pipeline_version="generic-extraction-1",
            started_at="2026-12-01T00:00:00+08:00",
            finished_at="2026-12-01T00:01:00+08:00",
            duration_seconds=60.0,
            input_root="年报",
            output_dir="产出/验收/run-1",
            files=[contracts.ReconciliationFileResult(
                source_id="source",
                sha256="abc",
                relative_path="a.pdf",
                status="done",
                page_count=3,
                envelope=envelope,
                metrics={"bound_rate": contracts.MetricValue("bound_rate", 0.5)},
                acceptance=contracts.AcceptanceResult(profile="smoke", status="pass"),
            )],
            metrics={"total_files": contracts.MetricValue("total_files", 1)},
            acceptance=contracts.AcceptanceResult(profile="smoke", status="pass"),
            comparison=contracts.ReconciliationComparison(baseline_run_id="base"),
        )
        payload = result.to_dict()
        restored = contracts.ReconciliationRunResult.from_dict(payload)
        self.assertEqual(payload, restored.to_dict())
        self.assertIsInstance(restored.files[0].envelope, UnifiedResultEnvelope)
        self.assertEqual("一致", restored.files[0].envelope.checks[0].conclusion)

    def test_dto_required_and_default_fields(self):
        request_fields = {item.name: item for item in fields(contracts.ReconciliationRunRequest)}
        self.assertEqual((), request_fields["input_paths"].default)
        execution_fields = {item.name: item for item in fields(contracts.ExecutionOptions)}
        self.assertEqual(1, execution_fields["workers"].default)
        self.assertTrue(execution_fields["ocr_enabled"].default)
        acceptance_fields = {item.name: item for item in fields(contracts.AcceptanceOptions)}
        self.assertEqual("report", acceptance_fields["profile"].default)

    def test_batch_cli_only_imports_the_public_facade(self):
        tree = ast.parse((ROOT / "tools" / "batch_eval.py").read_text(encoding="utf-8"))
        internal_imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module == "application" and any(alias.name == "audit_api" for alias in node.names):
                    continue
                if module.startswith(("application", "audit_core", "presentation")):
                    internal_imports.append(module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(("application", "audit_core", "presentation")):
                        internal_imports.append(alias.name)
        self.assertEqual([], internal_imports)


if __name__ == "__main__":
    unittest.main()
