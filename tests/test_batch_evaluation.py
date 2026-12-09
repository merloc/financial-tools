import csv
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from docx import Document
from openpyxl import load_workbook

from audit_core.contracts.audit_api import (
    AcceptanceOptions,
    AcceptanceResult,
    ExecutionOptions,
    ExportRequest,
    MetricValue,
    ReconciliationFileResult,
    ReconciliationRunRequest,
    ReconciliationRunResult,
)
from audit_core.contracts.results import CheckResult, UnifiedResultEnvelope
from application import audit_api
from application.batch_service import scan_input_inventory
from application.batch_service import BatchService
from observability import LoggingFactory
from observability.factory import LoggingState
from observability.session import LogSession
from observability import LogContext
from observability.sinks import NullSink
from application.result_writer import write_reconciliation_result_json
from application.json_stream import JsonStreamReader
from application.evaluation_metrics import MetricEvaluator, stable_result_fingerprint
from application.evaluation_rules import (
    AcceptanceConfig,
    AcceptanceRule,
    compare_reconciliation_results,
    evaluate_acceptance,
    evaluate_golden,
    load_acceptance_rules,
)
from presentation.batch_export import BatchExporter


def make_envelope(*, conclusion="一致", value="100", source_id="source"):
    return UnifiedResultEnvelope(
        source={"id": source_id, "name": "sample.pdf", "sha256": "a" * 64},
        facts=[{
            "id": "GFACT-table-1-0-1",
            "document_sha256": "a" * 64,
            "raw_amount": value,
            "value": value,
            "page": 1,
            "location": "generic-table:table:row:0:column:1",
            "entity": "示例",
            "scope": "合并",
            "concept_id": "bs-assets",
            "period": {"kind": "as_of", "as_of": "2025-12-31", "restatement": "original"},
            "measure_role": "reported_amount",
            "currency": "人民币",
            "unit": "百万元",
            "source_type": "GENERIC_TABLE",
            "source_path": ["table", "row:0", "column:1"],
            "method": "pdf-text",
            "confidence": 0.9,
            "evidence": {"raw_label": "资产总计", "statement_type": "资产负债表"},
        }],
        checks=[CheckResult(
            key=f"{source_id}:BS-1",
            display_id="BS-1",
            kind="numeric_reconciliation",
            source_id=source_id,
            source_name="sample.pdf",
            category="资产负债表",
            scope="合并 2025",
            period="2025-12-31",
            title="资产=负债+权益",
            formula="资产 - 负债 - 权益",
            calculated="100",
            disclosed="100",
            difference="0",
            conclusion=conclusion,
            severity="—",
            confidence=0.9,
            evidence=[{"page": 1, "fact_id": "GFACT-table-1-0-1"}],
            resolution_status="CONFIRMED",
        )],
        catalog=[{"name": "资产负债表", "facts_count": 1, "auto": 1}],
        coverage={
            "status": "COVERED", "fact_count": 1, "main_statement_fact_count": 1,
            "reconciliation_summary": {
                "item_count": 1,
                "implementation_status_counts": {"implemented": 1},
                "execution_status_counts": {"executed": 1},
                "evidence_status_counts": {"complete": 1},
            },
            "reconciliation_items": [{
                "reference_id": "A11",
                "category": "资产负债表",
                "implementation_status": "implemented",
                "applicability_status": "applicable",
                "execution_status": "executed",
                "evidence_status": "complete",
                "missing_reasons": [],
                "check_keys": [f"{source_id}:BS-1"],
                "legacy_rule_ids": ["GEN-BS01"],
            }],
        },
    )


def make_result(*, run_id="run", bound_rate=0.5, conclusion="一致", acceptance=None,
                sha256="a" * 64):
    envelope = make_envelope(conclusion=conclusion)
    metrics = {
        "page_count": MetricValue("page_count", 1),
        "bound_rate": MetricValue("bound_rate", bound_rate, numerator=1, denominator=2),
        "fact_count": MetricValue("fact_count", 1),
        "check_count": MetricValue("check_count", 1),
        "numeric_check_count": MetricValue("numeric_check_count", 1),
        "main_statement_count": MetricValue("main_statement_count", 1),
        "note_link_gap_count": MetricValue("note_link_gap_count", 0),
        "unique_note_need_unresolved_count": MetricValue(
            "unique_note_need_unresolved_count", 1,
        ),
        "unique_note_need_unresolved_rate": MetricValue(
            "unique_note_need_unresolved_rate", 0.5,
            numerator=1, denominator=2,
        ),
        "main_fact_note_link_gap_count": MetricValue(
            "main_fact_note_link_gap_count", 3,
        ),
        "main_fact_note_link_gap_rate": MetricValue(
            "main_fact_note_link_gap_rate", 1.0,
            numerator=3, denominator=3,
        ),
        "main_note_fact_need_count": MetricValue(
            "main_note_fact_need_count", 2,
        ),
        "main_note_fact_need_unresolved_count": MetricValue(
            "main_note_fact_need_unresolved_count", 1,
        ),
        "main_note_fact_need_resolution_rate": MetricValue(
            "main_note_fact_need_resolution_rate", 0.5,
            numerator=1, denominator=2,
        ),
        "pending_cell_count": MetricValue("pending_cell_count", 0),
        "note_pending_count": MetricValue("note_pending_count", 0),
        "result_fingerprint": MetricValue("result_fingerprint", stable_result_fingerprint(envelope)),
    }
    acceptance = acceptance or AcceptanceResult(
        profile="report", status="not_evaluated",
        accuracy_reason="未提供 golden 数据，仅输出结构、覆盖率和稳定性指标",
    )
    file_result = ReconciliationFileResult(
        source_id="source",
        sha256=sha256,
        relative_path="sample.pdf",
        status="done",
        company="示例",
        year="2025",
        page_count=1,
        duration_seconds=1.2,
        envelope=envelope,
        diagnostics={"note_fact_producer": {"pending_items": []}},
        metrics=metrics,
        acceptance=acceptance,
    )
    return ReconciliationRunResult(
        schema_version="1",
        run_id=run_id,
        status="completed",
        app_version="1.0.18",
        api_version="1",
        pipeline_version="generic-extraction-1",
        started_at="2026-12-01T00:00:00+08:00",
        finished_at="2026-12-01T00:01:00+08:00",
        duration_seconds=1.2,
        input_root="年报",
        output_dir="",
        files=[file_result],
        metrics={
            "total_files": MetricValue("total_files", 1),
            "completion_rate": MetricValue("completion_rate", 1.0, numerator=1, denominator=1),
            "failed_files": MetricValue("failed_files", 0),
            "total_pending": MetricValue("total_pending", 0),
        },
        acceptance=acceptance,
    )


class BatchInventoryAndMetricTests(unittest.TestCase):
    def test_inventory_filters_hidden_temporary_and_duplicate_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.pdf").write_bytes(b"same")
            (root / "b.pdf").write_bytes(b"same")
            (root / "notes.txt").write_text("ignored", encoding="utf-8")
            (root / ".hidden").mkdir()
            (root / ".hidden" / "secret.pdf").write_bytes(b"secret")
            (root / "sub").mkdir()
            (root / "sub" / "c.pdf").write_bytes(b"different")
            (root / "~$temp.pdf").write_bytes(b"temp")
            request = ReconciliationRunRequest(input_dir=str(root))
            input_root, inventory = scan_input_inventory(request)
            self.assertEqual(root.resolve(), input_root.resolve())
            self.assertEqual(2, len(inventory))
            self.assertEqual(["a.pdf", "sub/c.pdf"], [item.relative_path for item in inventory])
            self.assertEqual(["b.pdf"], inventory[0].duplicate_paths)

    def test_explicit_unsupported_file_is_reported_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "report.txt"
            path.write_text("x", encoding="utf-8")
            _, inventory = scan_input_inventory(ReconciliationRunRequest(input_paths=(str(path),)))
            self.assertEqual(1, len(inventory))
            self.assertFalse(inventory[0].supported)
            self.assertEqual("unsupported", inventory[0].status)

    def test_zero_denominator_metrics_are_not_applicable(self):
        source = {
            "pages": 0,
            "diagnostics": {"input": {"sha256": "x", "size_bytes": 1}, "organizer": {"pending_count": 0}},
            "generic_extraction": {"counts": {"amount_cells": 0}},
            "generic_amount_cells": [],
        }
        metrics = MetricEvaluator().file_metrics(source, make_envelope())
        for name in (
            "bound_rate", "pending_rate", "facts_per_100_pages",
            "note_link_gap_rate", "unique_note_need_unresolved_rate",
            "main_fact_note_link_gap_rate",
        ):
            self.assertEqual("not_applicable", metrics[name].status)
            self.assertIsNone(metrics[name].value)

    def test_unique_note_gap_and_main_fact_gap_have_independent_denominators(self):
        source = {
            "pages": 1,
            "diagnostics": {
                "input": {"sha256": "x", "size_bytes": 1},
                "organizer": {
                    "unique_note_need_unresolved_count": 1,
                    "main_fact_note_link_gap_count": 3,
                    "note_link_gap_count": 3,
                    "table_relations": {"summary": {
                        "main_note_reference_count": 2,
                        "main_note_resolved_count": 1,
                        "main_note_ambiguous_count": 0,
                        "main_note_missing_count": 1,
                        "main_note_fact_need_count": 4,
                        "main_note_fact_need_unresolved_count": 3,
                        "main_note_fact_need_resolution_rate": 0.25,
                    }},
                },
                "note_fact_producer": {"linked_main_fact_count": 1},
            },
            "generic_extraction": {"counts": {"amount_cells": 0}},
            "generic_amount_cells": [],
        }

        metrics = MetricEvaluator().file_metrics(source, make_envelope())

        self.assertEqual(
            1, metrics["unique_note_need_unresolved_count"].value,
        )
        self.assertEqual(0.5, metrics["unique_note_need_unresolved_rate"].value)
        self.assertEqual(2, metrics["unique_note_need_unresolved_rate"].denominator)
        self.assertEqual(
            3, metrics["main_fact_note_link_gap_count"].value,
        )
        self.assertEqual(0.75, metrics["main_fact_note_link_gap_rate"].value)
        self.assertEqual(4, metrics["main_fact_note_link_gap_rate"].denominator)
        self.assertEqual(3, metrics["note_link_gap_count"].value)
        self.assertEqual(4, metrics["main_note_fact_need_count"].value)
        self.assertEqual(
            3,
            metrics["main_note_fact_need_unresolved_count"].value,
        )
        self.assertEqual(
            0.25,
            metrics["main_note_fact_need_resolution_rate"].value,
        )

    def test_metric_evaluator_prefers_canonical_envelope_organizer(self):
        envelope = make_envelope()
        envelope.diagnostics = {"organizer": {
            "note_link_gap_count": 2,
            "main_fact_note_link_gap_count": 2,
            "unique_note_need_unresolved_count": 1,
            "table_relations": {"summary": {
                "main_note_reference_count": 2,
                "main_note_resolved_count": 1,
                "main_note_missing_count": 1,
            }},
        }}
        source = {
            "pages": 1,
            "diagnostics": {
                "input": {"sha256": "x", "size_bytes": 1},
                "organizer": {
                    "note_link_gap_count": 99,
                    "unique_note_need_unresolved_count": 99,
                },
            },
            "generic_extraction": {"counts": {"amount_cells": 0}},
        }
        metrics = MetricEvaluator().file_metrics(source, envelope)
        self.assertEqual(2, metrics["main_fact_note_link_gap_count"].value)
        self.assertEqual(1, metrics["unique_note_need_unresolved_count"].value)

    def test_fingerprint_ignores_task_and_source_identity(self):
        first = make_envelope(source_id="source-a")
        second = make_envelope(source_id="source-b")
        self.assertEqual(stable_result_fingerprint(first), stable_result_fingerprint(second))
        changed = make_envelope(source_id="source-a", conclusion="不一致")
        self.assertNotEqual(stable_result_fingerprint(first), stable_result_fingerprint(changed))

    def test_run_metrics_completion_and_p95(self):
        files = [
            ReconciliationFileResult("s1", "1", "a.pdf", "done", duration_seconds=1.0,
                                     metrics={"fact_count": MetricValue("fact_count", 2)}),
            ReconciliationFileResult("s2", "2", "b.pdf", "done", duration_seconds=2.0,
                                     metrics={"fact_count": MetricValue("fact_count", 3)}),
            ReconciliationFileResult("s3", "3", "c.pdf", "failed", duration_seconds=0.5),
        ]
        metrics = MetricEvaluator().run_metrics(files, duration_seconds=3.5, duplicate_files=1)
        self.assertEqual(1, metrics["duplicate_files"].value)
        self.assertEqual(2, metrics["completed_files"].value)
        self.assertAlmostEqual(2 / 3, metrics["completion_rate"].value, places=6)
        self.assertEqual(5, metrics["total_facts"].value)
        self.assertAlmostEqual(2.0, metrics["p95_file_seconds"].value)


class AcceptanceAndComparisonTests(unittest.TestCase):
    def test_rule_operators_and_fail_status(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps({
                "schema_version": 1,
                "profile": "strict",
                "rules": [
                    {"id": "files_lt", "scope": "run", "metric": "total_files",
                     "operator": "<", "value": 2, "severity": "fail", "message": "..."},
                    {"id": "bound_ge", "scope": "file", "metric": "bound_rate",
                     "operator": ">=", "value": 0.3, "severity": "warn", "message": "..."},
                    {"id": "not_equal", "scope": "run", "metric": "failed_files",
                     "operator": "!=", "value": 1, "severity": "info", "message": "..."},
                ],
            }), encoding="utf-8")
            config = load_acceptance_rules(path, profile="strict")
            result = make_result()
            acceptance, per_file = evaluate_acceptance(result, config)
            self.assertEqual("pass", acceptance.status)
            self.assertEqual(sum(
                1 if rule.scope in {"run", "baseline_delta"} else len(result.files)
                for rule in config.rules
            ), acceptance.checked_rules)
            self.assertEqual("pass", per_file["source"].status)

            result.metrics["total_files"] = MetricValue("total_files", 2)
            acceptance, _ = evaluate_acceptance(result, config)
            self.assertEqual("fail", acceptance.status)
            self.assertEqual(["files_lt"], [item["rule_id"] for item in acceptance.failures])

    def test_compare_uses_hash_new_failures_and_metric_direction(self):
        baseline = make_result(run_id="base", bound_rate=0.6)
        baseline.files[0].acceptance = AcceptanceResult(profile="strict", status="pass")
        candidate = make_result(run_id="candidate", bound_rate=0.4, conclusion="不一致")
        candidate.files[0].acceptance = AcceptanceResult(
            profile="strict", status="fail",
            failures=[{"rule_id": "bound_floor", "severity": "fail"}],
        )
        candidate.files[0].envelope.facts[0]["value"] = "101"
        comparison = compare_reconciliation_results(baseline, candidate)
        self.assertEqual("sha256:" + "a" * 64, comparison.changed_files[0].identity)
        self.assertFalse(comparison.changed_files[0].fingerprint_match)
        self.assertIn("bound_floor", [item["failure"] for item in comparison.new_failures])
        self.assertTrue(any(item.get("metric") == "bound_rate" for item in comparison.regressions))
        self.assertTrue(comparison.changed_files[0].facts_diff)
        self.assertTrue(comparison.changed_files[0].facts_diff[0].startswith("fact_diff:"))
        self.assertTrue(comparison.changed_files[0].checks_diff[0].startswith("check_diff:"))

    def test_golden_metrics_and_absence_is_explicit(self):
        result = make_result()
        file_result = result.files[0]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            golden_dir = root / "golden"
            by_hash = golden_dir / "by-sha256"
            by_hash.mkdir(parents=True)
            expected_fact = dict(file_result.envelope.facts[0])
            expected_check = file_result.envelope.checks[0].to_dict()
            (by_hash / (file_result.sha256 + ".json")).write_text(json.dumps({
                "schema_version": 1,
                "facts": [expected_fact],
                "checks": [expected_check],
            }, ensure_ascii=False), encoding="utf-8")
            metrics = evaluate_golden([file_result], golden_dir)
            self.assertTrue(metrics["accuracy_evaluated"])
            self.assertEqual(1.0, metrics["metrics"]["fact_precision"])
            self.assertEqual(1.0, metrics["metrics"]["check_recall"])
        config = AcceptanceConfig(schema_version=1, profile="strict", rules=())
        acceptance, _ = evaluate_acceptance(result, config, golden_dir=None)
        self.assertFalse(acceptance.accuracy_evaluated)
        self.assertIn("未提供 golden", acceptance.accuracy_reason)


class StreamingResultWriterTests(unittest.TestCase):
    def test_stream_reader_handles_escaped_delimiters_across_chunks(self):
        from io import StringIO

        payload = {'files': [{'relative_path': 'a\\"{]\\b.pdf', 'status': 'done',
                              'envelope': {'diagnostics': {'text': '中文\\"{]'}}}]}
        reader = JsonStreamReader(StringIO(json.dumps(payload, ensure_ascii=False)), chunk_size=3)
        fields = dict(reader.object_items())
        self.assertEqual(payload, fields)

    def test_audit_result_is_streamed_and_roundtrips(self):
        result = make_result()
        result.files[0].envelope.diagnostics = {"escaped": 'quote " and bracket }', "count": 42}
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "audit_result.json"
            with patch.object(
                ReconciliationRunResult, "to_dict",
                side_effect=AssertionError("must not materialize the whole run"),
            ):
                write_reconciliation_result_json(result, target)
            payload = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual("run", payload["run_id"])
            self.assertEqual("1", payload["schema_version"])
            self.assertEqual(1, len(payload["files"]))
            self.assertEqual("未提供", payload["acceptance"]["accuracy_reason"][:3])
            loaded = audit_api.load_reconciliation_result(target)
            self.assertEqual(result.run_id, loaded.run_id)
            self.assertEqual(1, len(loaded.files))
            self.assertIsNotNone(loaded.files[0].envelope)
            self.assertEqual(result.files[0].envelope.diagnostics, loaded.files[0].envelope.diagnostics)

    def test_audit_result_rejects_missing_or_invalid_files(self):
        result = make_result().to_dict()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "audit_result.json"
            for files in (None, {}, ["invalid"]):
                payload = dict(result)
                if files is None:
                    payload.pop("files")
                else:
                    payload["files"] = files
                target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                with self.assertRaises(audit_api.AuditApiError) as context:
                    audit_api.load_reconciliation_result(target)
                self.assertEqual("RESULT_INVALID", context.exception.code)

    def test_audit_result_failure_keeps_previous_file_and_temporary_output(self):
        result = make_result()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "audit_result.json"
            target.write_text('{"previous": true}\n', encoding="utf-8")
            with patch.object(
                ReconciliationFileResult, "to_dict",
                side_effect=RuntimeError("injected serialization failure"),
            ):
                with self.assertRaises(RuntimeError):
                    write_reconciliation_result_json(result, target)
            self.assertEqual('{"previous": true}\n', target.read_text(encoding="utf-8"))
            self.assertTrue(list(Path(directory).glob("audit_result.json.*.tmp")))


class BatchExportTests(unittest.TestCase):
    def test_summary_json_is_lightweight_and_marks_detail_mode(self):
        result = make_result()
        result.files[0].artifacts = {
            "task": "artifacts/a/task.json",
            "summary": "artifacts/a/summary.json",
            "diagnostics": "artifacts/a/diagnostics.json",
            "checks": "artifacts/a/checks.csv",
            "facts": "artifacts/a/facts.csv",
            "pending": "artifacts/a/pending.csv",
        }
        with tempfile.TemporaryDirectory() as directory:
            artifact = BatchExporter().export(
                result,
                ExportRequest(format="json", output_path=directory),
            )
            payload = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
            report = payload["report"]
            self.assertEqual("summary", payload["detail_mode"])
            self.assertEqual("summary", report["detail_mode"])
            self.assertNotIn("checks", report)
            self.assertNotIn("facts", report)
            self.assertNotIn("pending", report)
            self.assertEqual(
                set(result.files[0].artifacts),
                set(report["artifact_index"]["sample.pdf"]),
            )

    def test_full_details_explicitly_embeds_canonical_items(self):
        result = make_result()
        with tempfile.TemporaryDirectory() as directory:
            artifact = BatchExporter().export(
                result,
                ExportRequest(
                    format="json", output_path=directory, detail_mode="full",
                ),
            )
            report = json.loads(Path(artifact.path).read_text(encoding="utf-8"))["report"]
            self.assertEqual("full", report["detail_mode"])
            self.assertEqual(1, len(report["checks"]))
            self.assertEqual(1, len(report["facts"]))
            self.assertIn("pending", report)

    def test_json_export_failure_preserves_previous_report(self):
        result = make_result()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "batch_summary.json"
            output.write_text('{"previous": true}\n', encoding="utf-8")
            with patch(
                "presentation.batch_export._json_bytes",
                side_effect=RuntimeError("injected export failure"),
            ):
                with self.assertRaises(RuntimeError):
                    BatchExporter().export(
                        result, ExportRequest(format="json", output_path=str(output)),
                    )
            self.assertEqual('{"previous": true}\n', output.read_text(encoding="utf-8"))

    def test_csv_export_failure_preserves_previous_file_set(self):
        result = make_result()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "file_results.csv").write_text("previous\n", encoding="utf-8")
            with patch(
                "presentation.batch_export._fact_view",
                side_effect=RuntimeError("injected CSV failure"),
            ):
                with self.assertRaises(RuntimeError):
                    BatchExporter().export(
                        result, ExportRequest(format="csv", output_path=str(output)),
                    )
            self.assertEqual(
                "previous\n",
                (output / "file_results.csv").read_text(encoding="utf-8"),
            )
            self.assertFalse((output / "checks.csv").exists())
            self.assertFalse(list(output.glob(".batch-report-*")))

    def test_json_csv_xlsx_and_markdown_exports(self):
        result = make_result()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "reports"
            exporter = BatchExporter()
            json_artifact = exporter.export(
                result, ExportRequest(format="json", output_path=str(output)),
            )
            csv_artifact = exporter.export(
                result, ExportRequest(format="csv", output_path=str(output)),
            )
            xlsx_artifact = exporter.export(
                result, ExportRequest(format="xlsx", output_path=str(output)),
            )
            markdown_artifact = exporter.export(
                result, ExportRequest(format="markdown", output_path=str(output)),
            )
            for artifact in (json_artifact, csv_artifact, xlsx_artifact, markdown_artifact):
                self.assertTrue(Path(artifact.path).is_file())
                self.assertEqual(64, len(artifact.sha256))
            for name in (
                "file_results.csv", "metrics.csv", "checks.csv", "facts.csv",
                "pending.csv", "extraction_quality.csv", "reconciliation_quality.csv",
                "negative_cases.csv",
            ):
                self.assertTrue((output / name).is_file(), name)
            with (output / "reconciliation_quality.csv").open(
                encoding="utf-8-sig",
            ) as stream:
                quality_rows = list(csv.DictReader(stream))
            self.assertEqual("A11", quality_rows[0]["reference_id"])
            with (output / "file_results.csv").open(
                encoding="utf-8-sig",
            ) as stream:
                file_rows = list(csv.DictReader(stream))
            self.assertEqual(
                "1", file_rows[0]["unique_note_need_unresolved_count"],
            )
            self.assertEqual(
                "3", file_rows[0]["main_fact_note_link_gap_count"],
            )
            self.assertEqual(
                "1", file_rows[0]["main_note_fact_need_unresolved_count"],
            )
            payload = json.loads(Path(json_artifact.path).read_text(encoding="utf-8"))
            self.assertEqual("run", payload["report"]["run_id"])
            self.assertEqual("未提供", payload["report"]["acceptance"]["accuracy_reason"][:3])
            workbook = load_workbook(xlsx_artifact.path, read_only=True)
            self.assertEqual([
                "批次汇总", "指标明细", "检查项", "规则台账", "规则缺口",
                "负向用例", "失败与警告", "基线对比", "指标定义", "运行配置",
            ], workbook.sheetnames)
            checks = list(workbook["检查项"].values)
            self.assertEqual("BS-1", checks[1][1])
            self.assertEqual("A11", list(workbook["规则台账"].values)[1][1])
            summary = list(workbook["批次汇总"].values)
            self.assertIn(
                "unique_note_need_unresolved_count=1",
                summary[1][9],
            )
            self.assertIn(
                "main_fact_note_link_gap_count=3",
                summary[1][9],
            )
            workbook.close()
            self.assertIn("批量抽取验收报告", Path(markdown_artifact.path).read_text(encoding="utf-8"))


class BatchProductionChainTests(unittest.TestCase):
    def test_logging_failure_does_not_change_inventory_result(self):
        class NoFileLoggingFactory(LoggingFactory):
            def create(self, *, mode, output_dir, run_id, version="", memory_sink=None):
                return LoggingState(LogSession(LogContext(service=mode, run_id=run_id), NullSink()),
                                    False, "log directory unavailable")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "sample.pdf"
            source.write_bytes(b"inventory only")
            request = ReconciliationRunRequest(input_paths=(str(source),),
                                               output_dir=str(root / "output"), mode="inventory")
            logged = BatchService().run(request)
            unavailable = BatchService(logging_factory=NoFileLoggingFactory()).run(request)
            self.assertEqual(logged.status, unavailable.status)
            self.assertEqual([item.status for item in logged.files],
                             [item.status for item in unavailable.files])
            self.assertEqual(logged.acceptance.status, unavailable.acceptance.status)

    def test_failed_file_does_not_stop_other_files_and_reports_are_written(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "bad.pdf").write_bytes(b"not a pdf")
            document = Document()
            document.add_paragraph("合成年报 2025")
            document.save(root / "good.docx")
            output = root / "验收"
            request = ReconciliationRunRequest(
                input_dir=str(root),
                output_dir=str(output),
                mode="reconciliation",
                execution=ExecutionOptions(ocr_enabled=False),
                acceptance=AcceptanceOptions(profile="smoke"),
            )
            inventory_logged = []

            def progress(event):
                if event.stage == "inventory":
                    log_path = output / "logs" / "events.jsonl"
                    inventory_logged.append(log_path.is_file() and
                                            "stage.finished" in log_path.read_text(encoding="utf-8"))

            result = audit_api.run_reconciliation(request, progress=progress)
            self.assertEqual([True], inventory_logged)
            statuses = {item.relative_path: item.status for item in result.files}
            self.assertEqual("failed", statuses["bad.pdf"])
            self.assertEqual("done", statuses["good.docx"])
            self.assertEqual("partial", result.status)
            self.assertEqual("fail", result.acceptance.status)
            events = [json.loads(line) for line in
                      (output / "logs" / "events.jsonl").read_text(encoding="utf-8").splitlines()]
            completed = [event for event in events if event["event_type"] == "run.file_finished"]
            self.assertEqual(2, len(completed))
            self.assertTrue(all(event["context"]["run_id"] == result.run_id for event in completed))
            self.assertIn("status=partial", (output / "logs" / "batch.log").read_text())
            errors = [json.loads(line) for line in
                      (output / "logs" / "errors.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(event["context"]["relative_path"] == "bad.pdf"
                                and event["error"]["stack"] for event in errors))
            for path in (
                output / "manifest.json",
                output / "audit_result.json",
                output / "inventory.json",
                output / "reports" / "file_results.json",
                output / "reports" / "acceptance.json",
            ):
                self.assertTrue(path.is_file(), path)
            loaded = audit_api.load_reconciliation_result(output)
            self.assertEqual(result.run_id, loaded.run_id)
            self.assertEqual(2, len(loaded.files))
            loaded_manifest = audit_api.load_reconciliation_result(output / "manifest.json")
            self.assertEqual(result.run_id, loaded_manifest.run_id)
            invalid = root / "invalid_result.json"
            invalid.write_text("{}", encoding="utf-8")
            with self.assertRaises(audit_api.AuditApiError) as context:
                audit_api.load_reconciliation_result(invalid)
            self.assertEqual("RESULT_INVALID", context.exception.code)

    def test_resume_reuses_completed_artifact_with_same_run_fingerprint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            document = Document()
            document.add_paragraph("合成年报 2025")
            document.save(root / "sample.docx")
            output = root / "验收"
            request = ReconciliationRunRequest(
                input_dir=str(root),
                output_dir=str(output),
                execution=ExecutionOptions(resume=True, ocr_enabled=False),
                acceptance=AcceptanceOptions(profile="report"),
            )
            first = audit_api.run_reconciliation(request)
            second = audit_api.run_reconciliation(request)
            self.assertEqual(first.files[0].source_id, second.files[0].source_id)
            self.assertEqual("done", second.files[0].status)


if __name__ == "__main__":
    unittest.main()
