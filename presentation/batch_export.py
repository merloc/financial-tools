"""Batch report generation from stable run results.

Only this module knows JSON/CSV/XLSX/Markdown layout.  It consumes public
contracts and the presentation-only batch view; it never reads PDFs, invokes
OCR or imports application services.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from audit_core.contracts.audit_api import ExportArtifact, ExportRequest, ReconciliationRunResult
from presentation.batch_view import (
    BatchCheckView,
    BatchFactView,
    BatchFileView,
    BatchMetricView,
    BatchPendingView,
    BatchReportView,
    BatchWarningView,
)


REPORT_SCHEMA_VERSION = 1
CONTENT_TYPES = {
    "json": "application/json; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "markdown": "text/markdown; charset=utf-8",
}


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _metric_view(name: str, metric: Any, definitions: dict[str, dict[str, Any]]) -> BatchMetricView:
    definition = definitions.get(name, {})
    return BatchMetricView(
        name=name,
        value=metric.value,
        unit=metric.unit,
        numerator=metric.numerator,
        denominator=metric.denominator,
        status=metric.status,
        definition_version=metric.definition_version,
        formula=str(definition.get("formula") or ""),
        zero_policy=str(definition.get("zero_policy") or ""),
    )


def _check_view(item: Any, sha256: str, relative_path: str) -> BatchCheckView:
    return BatchCheckView(
        sha256=sha256,
        relative_path=relative_path,
        key=item.key,
        display_id=item.display_id,
        kind=item.kind,
        section=item.section,
        category=item.category,
        scope=item.scope,
        period=item.period,
        title=item.title,
        description=item.description,
        formula=item.formula,
        calculated=item.calculated,
        disclosed=item.disclosed,
        difference=item.difference,
        conclusion=item.conclusion,
        severity=item.severity,
        confidence=item.confidence,
        currency=item.currency,
        unit=item.unit,
        resolution_status=item.resolution_status,
        evidence=list(item.evidence),
        candidates=list(item.candidates),
        review=item.review.to_dict() if item.review else None,
    )


def _fact_view(item: dict[str, Any], sha256: str, relative_path: str) -> BatchFactView:
    evidence = dict(item.get("evidence") or {})
    return BatchFactView(
        sha256=sha256,
        relative_path=relative_path,
        fact_id=str(item.get("id") or ""),
        concept_id=str(item.get("concept_id") or ""),
        raw_amount=str(item.get("raw_amount") or ""),
        value=str(item.get("value") or ""),
        scope=str(item.get("scope") or ""),
        period=dict(item.get("period") or {}),
        measure_role=str(item.get("measure_role") or ""),
        currency=str(item.get("currency") or ""),
        unit=str(item.get("unit") or ""),
        page=item.get("page"),
        location=str(item.get("location") or ""),
        method=str(item.get("method") or ""),
        confidence=float(item.get("confidence") or 0.0),
        source_type=str(item.get("source_type") or ""),
        source_path=[str(path) for path in item.get("source_path") or ()],
        raw_label=str(evidence.get("raw_label") or ""),
        statement_type=str(evidence.get("statement_type") or ""),
        note_reference=str(evidence.get("note_reference") or ""),
    )


def _rule_rows(result: ReconciliationRunResult) -> Iterable[list[Any]]:
    for item in result.files:
        if not item.envelope:
            continue
        for row in item.envelope.coverage.get("reconciliation_items") or []:
            yield [
                item.relative_path,
                row.get("reference_id"),
                row.get("category"),
                row.get("implementation_status"),
                row.get("applicability_status"),
                row.get("execution_status"),
                row.get("evidence_status"),
                ";".join(str(value) for value in row.get("missing_reasons") or []),
                ";".join(str(value) for value in row.get("check_keys") or []),
                ";".join(str(value) for value in row.get("legacy_rule_ids") or []),
            ]


def _negative_case_rows(result: ReconciliationRunResult) -> Iterable[list[Any]]:
    for item in result.files:
        if not item.envelope:
            continue
        for row in item.envelope.coverage.get("reconciliation_items") or []:
            reasons = [str(value) for value in row.get("missing_reasons") or []]
            if not any(
                marker in reason.upper()
                for reason in reasons
                for marker in ("MULTIPLE", "AMBIGUOUS", "PRESENTATION")
            ):
                continue
            yield [
                item.relative_path,
                row.get("reference_id"),
                row.get("category"),
                row.get("execution_status"),
                ";".join(reasons),
                ";".join(str(value) for value in row.get("check_keys") or []),
            ]
        for check in item.envelope.checks:
            if not check.candidates:
                continue
            yield [
                item.relative_path,
                check.metadata.get("reference_id") or check.display_id,
                check.category,
                check.resolution_status,
                "CANDIDATE_REVIEW",
                check.key,
            ]


def build_report_view(
    result: ReconciliationRunResult,
    *,
    metric_definitions: dict[str, dict[str, Any]] | None = None,
    manifest: dict[str, Any] | None = None,
    detail_mode: str = "summary",
) -> BatchReportView:
    """Project a run into a lightweight view.

    The default summary walks file metrics and artifacts only.  Full canonical
    facts/checks/pending are materialized only when the caller explicitly asks
    for ``detail_mode="full"`` (for example an explicit full-details export or
    the XLSX check worksheet).
    """
    if detail_mode not in {"summary", "full"}:
        raise ValueError(f"不支持的明细模式: {detail_mode}")
    definitions = metric_definitions or {}
    files: list[BatchFileView] = []
    checks: list[BatchCheckView] = []
    facts: list[BatchFactView] = []
    pending: list[BatchPendingView] = []
    failures: list[BatchWarningView] = []
    warnings: list[BatchWarningView] = []
    for item in result.files:
        file_view = BatchFileView(
            sha256=item.sha256,
            relative_path=item.relative_path,
            status=item.status,
            error=item.error,
            company=item.company,
            year=item.year,
            page_count=item.page_count,
            duration_seconds=item.duration_seconds,
            metrics={name: _metric_view(name, metric, definitions)
                     for name, metric in item.metrics.items()},
            acceptance_status=item.acceptance.status if item.acceptance else "not_evaluated",
            failures=list(item.acceptance.failures) if item.acceptance else [],
            warnings=list(item.acceptance.warnings) if item.acceptance else [],
            artifacts=dict(item.artifacts),
        )
        files.append(file_view)
        for failure in file_view.failures:
            warnings_entry = BatchWarningView(
                scope="file", source=item.relative_path,
                rule_id=str(failure.get("rule_id") or ""),
                severity=str(failure.get("severity") or "fail"),
                message=str(failure.get("message") or ""),
                metric=str(failure.get("metric") or ""),
                value=failure.get("value"), threshold=failure.get("threshold"),
            )
            failures.append(warnings_entry)
        for warning in file_view.warnings:
            warnings.append(BatchWarningView(
                scope="file", source=item.relative_path,
                rule_id=str(warning.get("rule_id") or warning.get("kind") or ""),
                severity=str(warning.get("severity") or "warn"),
                message=str(warning.get("message") or ""),
                metric=str(warning.get("metric") or ""),
                value=warning.get("value"), threshold=warning.get("threshold"),
            ))
        if detail_mode == "full" and item.envelope:
            checks.extend(
                _check_view(check, item.sha256, item.relative_path)
                for check in item.envelope.checks
            )
            facts.extend(
                _fact_view(dict(fact), item.sha256, item.relative_path)
                for fact in item.envelope.facts
            )
            note_diagnostics = dict(item.diagnostics.get("note_fact_producer") or {})
            for pending_item in note_diagnostics.get("pending_items") or []:
                pending.append(BatchPendingView(
                    sha256=item.sha256, relative_path=item.relative_path,
                    item=dict(pending_item) if isinstance(pending_item, dict) else {"value": pending_item},
                ))
    for failure in result.acceptance.failures:
        failures.append(BatchWarningView(
            scope=str(failure.get("scope") or "run"), source="",
            rule_id=str(failure.get("rule_id") or ""),
            severity=str(failure.get("severity") or "fail"),
            message=str(failure.get("message") or ""),
            metric=str(failure.get("metric") or ""),
            value=failure.get("value"), threshold=failure.get("threshold"),
        ))
    for warning in result.acceptance.warnings:
        warnings.append(BatchWarningView(
            scope=str(warning.get("scope") or "run"), source=str(warning.get("source") or ""),
            rule_id=str(warning.get("rule_id") or warning.get("kind") or ""),
            severity=str(warning.get("severity") or "warn"),
            message=str(warning.get("message") or ""),
            metric=str(warning.get("metric") or ""),
            value=warning.get("value"), threshold=warning.get("threshold"),
        ))
    artifact_index = {
        item.relative_path: dict(item.artifacts)
        for item in result.files
    }
    return BatchReportView(
        schema_version=REPORT_SCHEMA_VERSION,
        run_id=result.run_id,
        status=result.status,
        app_version=result.app_version,
        api_version=result.api_version,
        pipeline_version=result.pipeline_version,
        started_at=result.started_at,
        finished_at=result.finished_at,
        duration_seconds=result.duration_seconds,
        input_root=result.input_root,
        output_dir=result.output_dir,
        run_metrics={name: _metric_view(name, metric, definitions)
                     for name, metric in result.metrics.items()},
        files=files,
        checks=checks,
        facts=facts,
        pending=pending,
        failures=failures,
        warnings=warnings,
        acceptance=result.acceptance.to_dict(),
        comparison=result.comparison.to_dict() if result.comparison else None,
        artifacts=dict(result.artifacts),
        manifest=dict(manifest or {}),
        detail_mode=detail_mode,
        artifact_index=artifact_index,
    )


def _json_bytes(view: BatchReportView) -> bytes:
    report = {
        "detail_mode": view.detail_mode,
        "run_id": view.run_id,
        "status": view.status,
        "app_version": view.app_version,
        "api_version": view.api_version,
        "pipeline_version": view.pipeline_version,
        "started_at": view.started_at,
        "finished_at": view.finished_at,
        "duration_seconds": view.duration_seconds,
        "input_root": view.input_root,
        "output_dir": view.output_dir,
        "metrics": {
            name: {
                "value": metric.value, "unit": metric.unit,
                "numerator": metric.numerator, "denominator": metric.denominator,
                "status": metric.status, "definition_version": metric.definition_version,
            }
            for name, metric in view.run_metrics.items()
        },
        "files": [
            {
                "sha256": file.sha256, "relative_path": file.relative_path,
                "status": file.status, "error": file.error, "company": file.company,
                "year": file.year, "page_count": file.page_count,
                "duration_seconds": file.duration_seconds,
                "metrics": {
                    name: {"value": metric.value, "status": metric.status,
                           "unit": metric.unit, "numerator": metric.numerator,
                           "denominator": metric.denominator}
                    for name, metric in file.metrics.items()
                },
                "acceptance_status": file.acceptance_status,
                "failures": file.failures, "warnings": file.warnings,
                "artifacts": file.artifacts,
            }
            for file in view.files
        ],
        "failures": [item.__dict__ for item in view.failures],
        "warnings": [item.__dict__ for item in view.warnings],
        "acceptance": view.acceptance,
        "comparison": view.comparison,
        "artifacts": view.artifacts,
        "artifact_index": view.artifact_index,
        "manifest": view.manifest,
    }
    if view.detail_mode == "full":
        report["checks"] = [check.__dict__ for check in view.checks]
        report["facts"] = [fact.__dict__ for fact in view.facts]
        report["pending"] = [item.item for item in view.pending]
    payload = {
        "export_schema_version": REPORT_SCHEMA_VERSION,
        "detail_mode": view.detail_mode,
        "report": report,
    }
    return (json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n").encode("utf-8")


def _write_csv_files(
    result: ReconciliationRunResult,
    view: BatchReportView,
    output_dir: Path,
    request: ExportRequest,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    temporary_dir = Path(tempfile.mkdtemp(prefix=".batch-report-", dir=output_dir))
    generated: list[str] = []
    try:
        file_results_path = temporary_dir / "file_results.csv"
        metric_names = sorted({name for file in view.files for name in file.metrics})
        with file_results_path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            headers = [
                "sha256", "relative_path", "status", "company", "year", "page_count",
                "duration_seconds", "acceptance_status", "error", *metric_names,
            ]
            writer.writerow(headers)
            for file in view.files:
                writer.writerow([
                    file.sha256, file.relative_path, file.status, file.company, file.year,
                    file.page_count, file.duration_seconds, file.acceptance_status, file.error,
                    *[file.metrics.get(name).value if file.metrics.get(name) else None
                      for name in metric_names],
                ])
        generated.append("file_results.csv")

        with (temporary_dir / "metrics.csv").open(
            "w", encoding="utf-8-sig", newline="",
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(["scope", "identity", "metric", "value", "unit", "numerator",
                             "denominator", "status", "definition_version"])
            for name, metric in view.run_metrics.items():
                writer.writerow(["run", view.run_id, name, metric.value, metric.unit,
                                 metric.numerator, metric.denominator, metric.status,
                                 metric.definition_version])
            for file in view.files:
                for name, metric in file.metrics.items():
                    writer.writerow(["file", file.sha256, name, metric.value, metric.unit,
                                     metric.numerator, metric.denominator, metric.status,
                                     metric.definition_version])
        generated.append("metrics.csv")

        with (temporary_dir / "extraction_quality.csv").open(
            "w", encoding="utf-8-sig", newline="",
        ) as stream:
            writer = csv.writer(stream)
            metrics = (
                "page_count", "ocr_pages", "ocr_attempted_pages", "ocr_accepted_pages",
                "table_count", "amount_cell_count", "bound_cell_count", "bound_rate",
                "fact_count", "total_fact_count", "bound_fact_count",
                "observed_fact_count", "structure_ready_fact_count",
                "semantic_ready_fact_count", "rule_ready_fact_count",
                "canonical_binding_rate", "contextual_role_fact_count",
                "contextual_role_rate", "unresolved_fact_count",
                "concept_unknown_cell_count", "concept_unknown_rate",
                "period_unbound_rate", "scope_unbound_rate", "currency_unbound_rate",
                "unit_unbound_rate", "binding_candidate_worklist_count",
                "ocr_required_target_count", "ocr_required_execution_rate",
                "ocr_required_acceptance_rate", "ocr_required_error_count",
                "main_table_count", "verified_main_table_count",
                "main_table_identity_rate", "main_note_reference_count",
                "main_note_resolved_count", "main_note_missing_count",
                "main_note_fact_need_count", "main_note_fact_need_unresolved_count",
                "main_note_fact_need_resolution_rate",
                "main_note_resolution_rate", "main_note_checked_count",
                "main_note_passed_count", "main_note_failed_count",
                "main_note_pass_rate", "unique_note_need_unresolved_count",
                "unique_note_need_unresolved_rate", "main_fact_note_link_gap_count",
                "main_fact_note_link_gap_rate", "table_total_candidate_count",
                "table_total_checked_count", "table_total_passed_count",
                "table_total_failed_count", "table_total_not_verifiable_count",
                "table_total_check_coverage", "table_total_pass_rate",
                "note_sum_candidate_count", "note_sum_checked_count",
                "note_sum_passed_count", "note_sum_failed_count",
                "note_sum_not_verifiable_count", "note_sum_check_coverage",
                "note_sum_pass_rate",
            )
            writer.writerow(["sha256", "relative_path", *metrics])
            for file in view.files:
                writer.writerow([
                    file.sha256, file.relative_path,
                    *[file.metrics.get(name).value if file.metrics.get(name) else None
                      for name in metrics],
                ])
        generated.append("extraction_quality.csv")

        with (temporary_dir / "reconciliation_quality.csv").open(
            "w", encoding="utf-8-sig", newline="",
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow([
                "relative_path", "reference_id", "category", "implementation_status",
                "applicability_status", "execution_status", "evidence_status",
                "missing_reasons", "check_keys", "legacy_rule_ids",
            ])
            writer.writerows(_rule_rows(result))
        generated.append("reconciliation_quality.csv")

        with (temporary_dir / "negative_cases.csv").open(
            "w", encoding="utf-8-sig", newline="",
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow([
                "relative_path", "reference_id", "category", "status",
                "reasons", "check_key",
            ])
            writer.writerows(_negative_case_rows(result))
        generated.append("negative_cases.csv")

        if request.include_checks:
            with (temporary_dir / "checks.csv").open(
                "w", encoding="utf-8-sig", newline="",
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow([
                    "sha256", "relative_path", "key", "display_id", "kind", "section",
                    "category", "scope", "period", "title", "formula", "calculated",
                    "disclosed", "difference", "conclusion", "severity", "confidence",
                    "currency", "unit", "resolution_status", "evidence", "review",
                ])
                for item in result.files:
                    if not item.envelope:
                        continue
                    for check in item.envelope.checks:
                        writer.writerow([
                            item.sha256, item.relative_path, check.key, check.display_id,
                            check.kind, check.section, check.category, check.scope,
                            check.period, check.title, check.formula, check.calculated,
                            check.disclosed, check.difference, check.conclusion,
                            check.severity, check.confidence, check.currency, check.unit,
                            check.resolution_status,
                            json.dumps(check.evidence, ensure_ascii=False),
                            json.dumps(check.review.to_dict(), ensure_ascii=False)
                            if check.review else "",
                        ])
            generated.append("checks.csv")

        if request.include_facts:
            with (temporary_dir / "facts.csv").open(
                "w", encoding="utf-8-sig", newline="",
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow([
                    "sha256", "relative_path", "fact_id", "concept_id", "raw_amount",
                    "value", "scope", "period", "measure_role", "currency", "unit",
                    "page", "location", "method", "confidence", "source_type",
                    "source_path", "raw_label", "statement_type", "note_reference",
                ])
                for item in result.files:
                    if not item.envelope:
                        continue
                    for raw_fact in item.envelope.facts:
                        fact = _fact_view(dict(raw_fact), item.sha256, item.relative_path)
                        writer.writerow([
                            fact.sha256, fact.relative_path, fact.fact_id,
                            fact.concept_id, fact.raw_amount, fact.value, fact.scope,
                            json.dumps(fact.period, ensure_ascii=False),
                            fact.measure_role, fact.currency, fact.unit, fact.page,
                            fact.location, fact.method, fact.confidence,
                            fact.source_type, json.dumps(fact.source_path, ensure_ascii=False),
                            fact.raw_label, fact.statement_type, fact.note_reference,
                        ])
            generated.append("facts.csv")

        if request.include_pending:
            with (temporary_dir / "pending.csv").open(
                "w", encoding="utf-8-sig", newline="",
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow(["sha256", "relative_path", "item"])
                for item in result.files:
                    note_diagnostics = dict(item.diagnostics.get("note_fact_producer") or {})
                    for pending_item in note_diagnostics.get("pending_items") or []:
                        value = (dict(pending_item) if isinstance(pending_item, dict)
                                 else {"value": pending_item})
                        writer.writerow([
                            item.sha256, item.relative_path,
                            json.dumps(value, ensure_ascii=False),
                        ])
            generated.append("pending.csv")

        with (temporary_dir / "failures_warnings.csv").open(
            "w", encoding="utf-8-sig", newline="",
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(["scope", "source", "severity", "rule_id", "metric", "value",
                             "threshold", "message"])
            for item in [*view.failures, *view.warnings]:
                writer.writerow([item.scope, item.source, item.severity, item.rule_id,
                                 item.metric, item.value, item.threshold, item.message])
        generated.append("failures_warnings.csv")

        # Publish only after every requested CSV has been generated successfully.
        for name in generated:
            os.replace(temporary_dir / name, output_dir / name)
    except Exception:
        shutil.rmtree(temporary_dir, ignore_errors=True)
        raise
    shutil.rmtree(temporary_dir, ignore_errors=True)
    return output_dir / "file_results.csv"


def _append_write_only_sheet(
    workbook: Workbook,
    title: str,
    headers: list[str],
    rows: Iterable[Iterable[Any]],
) -> Any:
    sheet = workbook.create_sheet(title=title)
    header_cells = []
    for header in headers:
        cell = WriteOnlyCell(sheet, value=header)
        cell.fill = PatternFill("solid", fgColor="17343B")
        cell.font = Font(color="FFFFFF", bold=True)
        header_cells.append(cell)
    sheet.append(header_cells)
    widths = [min(54, max(12, len(str(header)) + 2)) for header in headers]
    row_count = 0
    for row in rows:
        values = ["" if value is None else value for value in row]
        sheet.append(values)
        if row_count < 100:
            for index, value in enumerate(values[:len(widths)]):
                widths[index] = min(54, max(widths[index], len(str(value)) + 2))
        row_count += 1
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    if row_count:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{row_count + 1}"
    return sheet


def _check_rows(result: ReconciliationRunResult) -> Iterable[Iterable[Any]]:
    for item in result.files:
        if not item.envelope:
            continue
        for check in item.envelope.checks:
            yield [
                item.relative_path, check.display_id or check.key, check.kind,
                check.section, check.category, check.scope, check.period,
                check.title, check.formula, check.calculated, check.disclosed,
                check.difference, check.conclusion, check.severity,
                check.confidence,
                ",".join(
                    str(evidence.get("page")) for evidence in check.evidence
                    if evidence.get("page") is not None
                ),
                check.resolution_status,
            ]


def _write_xlsx(
    view: BatchReportView,
    result: ReconciliationRunResult,
    target: Path,
) -> Path:
    """Write XLSX using openpyxl's write-only mode and an atomic replace."""
    workbook = Workbook(write_only=True)
    _append_write_only_sheet(
        workbook,
        "批次汇总",
        ["文件", "SHA256", "状态", "公司", "年度", "页数", "耗时(秒)", "事实数",
         "检查项", "关键指标", "验收状态", "错误"],
        [[
            file.relative_path, file.sha256, file.status, file.company, file.year,
            file.page_count, file.duration_seconds,
            file.metrics.get("fact_count").value if file.metrics.get("fact_count") else None,
            file.metrics.get("check_count").value if file.metrics.get("check_count") else None,
            ("bound_rate={}; unique_note_need_unresolved_count={}; "
             "main_note_fact_need_unresolved_count={}; "
             "main_fact_note_link_gap_count={}; review_required_count={}").format(
                file.metrics.get("bound_rate").value if file.metrics.get("bound_rate") else None,
                file.metrics.get("unique_note_need_unresolved_count").value
                if file.metrics.get("unique_note_need_unresolved_count") else None,
                file.metrics.get("main_note_fact_need_unresolved_count").value
                if file.metrics.get("main_note_fact_need_unresolved_count") else None,
                file.metrics.get("main_fact_note_link_gap_count").value
                if file.metrics.get("main_fact_note_link_gap_count") else None,
                file.metrics.get("review_required_count").value if file.metrics.get("review_required_count") else None,
            ),
            file.acceptance_status, file.error,
        ] for file in view.files],
    )
    _append_write_only_sheet(
        workbook,
        "指标明细",
        ["文件", "指标", "值", "单位", "分子", "分母", "状态", "定义版本", "公式", "零值策略"],
        [[
            file.relative_path, metric.name, metric.value, metric.unit, metric.numerator,
            metric.denominator, metric.status, metric.definition_version, metric.formula,
            metric.zero_policy,
        ] for file in view.files for metric in file.metrics.values()],
    )
    _append_write_only_sheet(
        workbook,
        "检查项",
        ["文件", "检查编号", "类型", "部分", "类别", "口径", "期间", "标题", "公式",
         "计算值", "披露值", "差异", "结论", "严重程度", "置信度", "页码", "复核状态"],
        _check_rows(result),
    )
    rule_rows = list(_rule_rows(result))
    _append_write_only_sheet(
        workbook,
        "规则台账",
        ["文件", "范表编号", "类别", "实现状态", "适用性", "执行状态", "证据状态",
         "缺失原因", "检查键", "Legacy规则"],
        rule_rows,
    )
    _append_write_only_sheet(
        workbook,
        "规则缺口",
        ["文件", "范表编号", "类别", "执行状态", "证据状态", "缺失原因"],
        [row[0:1] + row[1:3] + row[5:8] for row in rule_rows
         if row[5] in {"data_missing", "not_applicable"}],
    )
    _append_write_only_sheet(
        workbook,
        "负向用例",
        ["文件", "范表编号", "类别", "状态", "原因", "检查键"],
        _negative_case_rows(result),
    )
    _append_write_only_sheet(
        workbook,
        "失败与警告",
        ["作用域", "来源", "严重级别", "规则", "指标", "实际值", "阈值", "说明"],
        [[
            item.scope, item.source, item.severity, item.rule_id, item.metric,
            item.value, item.threshold, item.message,
        ] for item in [*view.failures, *view.warnings]],
    )
    comparison = view.comparison or {}
    comparison_rows: list[list[Any]] = []
    for item in comparison.get("regressions", []):
        comparison_rows.append(["regression", item.get("identity") or item.get("metric"),
                                item.get("metric"), item.get("baseline"),
                                item.get("candidate"), item.get("delta")])
    for item in comparison.get("improvements", []):
        comparison_rows.append(["improvement", item.get("identity") or item.get("metric"),
                                item.get("metric"), item.get("baseline"),
                                item.get("candidate"), item.get("delta")])
    for item in comparison.get("new_failures", []):
        comparison_rows.append(["new_failure", item.get("identity"), item.get("failure"),
                                item.get("baseline_status"), item.get("candidate_status"), ""])
    for item in comparison.get("resolved_failures", []):
        comparison_rows.append(["resolved_failure", item.get("identity"), item.get("failure"),
                                item.get("baseline_status"), item.get("candidate_status"), ""])
    _append_write_only_sheet(
        workbook, "基线对比",
        ["类型", "身份/指标", "指标", "基线", "候选", "增减"], comparison_rows,
    )
    definitions = sorted(
        {metric.name: metric for metric in [
            *view.run_metrics.values(),
            *(metric for file in view.files for metric in file.metrics.values()),
        ]}.values(),
        key=lambda metric: metric.name,
    )
    _append_write_only_sheet(
        workbook, "指标定义",
        ["指标", "定义版本", "公式", "分母", "零值策略"],
        [[metric.name, metric.definition_version, metric.formula, "", metric.zero_policy]
         for metric in definitions],
    )
    _append_write_only_sheet(
        workbook, "运行配置",
        ["配置项", "值"],
        [
            ["run_id", view.run_id], ["status", view.status],
            ["app_version", view.app_version], ["api_version", view.api_version],
            ["pipeline_version", view.pipeline_version], ["input_root", view.input_root],
            ["output_dir", view.output_dir], ["started_at", view.started_at],
            ["finished_at", view.finished_at], ["duration_seconds", view.duration_seconds],
            ["detail_mode", view.detail_mode],
            ["acceptance", json.dumps(view.acceptance, ensure_ascii=False)],
            ["manifest", json.dumps(view.manifest, ensure_ascii=False)],
        ],
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    try:
        workbook.save(temporary)
        os.replace(temporary, target)
    except Exception:
        # The temporary workbook is intentionally retained for diagnosis.
        raise
    return target


def _markdown_bytes(view: BatchReportView) -> bytes:
    acceptance = view.acceptance
    lines = [
        f"# 批量抽取验收报告 {view.run_id}",
        "",
        f"- 批次状态：{view.status}",
        f"- 验收状态：{acceptance.get('status', 'not_evaluated')}",
        f"- 文件数：{len(view.files)}",
        f"- 明细模式：{view.detail_mode}",
        f"- 耗时：{view.duration_seconds:.3f} 秒",
        f"- 语义准确率：{'已评估' if acceptance.get('accuracy_evaluated') else '未评估'}",
        f"- 准确率说明：{acceptance.get('accuracy_reason', '')}",
        "",
        "## 文件结果",
        "",
        "| 文件 | 状态 | 页数 | 事实 | 检查项 | 绑定率 | 唯一注号未解决 | 事实需求未解决 | 主表事实缺口 | 验收 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for file in view.files:
        fact_count = file.metrics.get("fact_count")
        check_count = file.metrics.get("check_count")
        bound_rate = file.metrics.get("bound_rate")
        unique_note_gap = file.metrics.get("unique_note_need_unresolved_count")
        fact_need_gap = file.metrics.get("main_note_fact_need_unresolved_count")
        fact_link_gap = file.metrics.get("main_fact_note_link_gap_count")
        lines.append(
            f"| {file.relative_path} | {file.status} | {file.page_count or ''} | "
            f"{fact_count.value if fact_count else ''} | {check_count.value if check_count else ''} | "
            f"{bound_rate.value if bound_rate else ''} | "
            f"{unique_note_gap.value if unique_note_gap else ''} | "
            f"{fact_need_gap.value if fact_need_gap else ''} | "
            f"{fact_link_gap.value if fact_link_gap else ''} | "
            f"{file.acceptance_status} |"
        )
    lines.extend(["", "## 失败与警告", ""])
    entries = [*view.failures, *view.warnings]
    if entries:
        for item in entries:
            lines.append(
                f"- [{item.severity}] {item.rule_id or item.metric}: {item.message} "
                f"(实际={item.value}, 阈值={item.threshold})"
            )
    else:
        lines.append("- 无")
    lines.extend(["", "## 产物", ""])
    for name, path in view.artifacts.items():
        lines.append(f"- {name}: {path}")
    return ("\n".join(lines) + "\n").encode("utf-8")


class BatchExporter:
    """Write one requested batch report format."""

    def export(
        self,
        result: ReconciliationRunResult,
        request: ExportRequest,
        *,
        metric_definitions: dict[str, dict[str, Any]] | None = None,
        manifest: dict[str, Any] | None = None,
    ) -> ExportArtifact:
        if request.format not in CONTENT_TYPES:
            raise ValueError(f"不支持的导出格式: {request.format}")
        if request.detail_mode not in {"summary", "full"}:
            raise ValueError(f"不支持的明细模式: {request.detail_mode}")
        detail_mode = request.detail_mode
        # JSON embeds canonical details only when explicitly requested. XLSX
        # and CSV stream their detail rows directly from per-file results.
        view_detail_mode = (
            "full" if request.format == "json" and detail_mode == "full"
            else "summary"
        )
        view = build_report_view(
            result,
            metric_definitions=metric_definitions,
            manifest=manifest,
            detail_mode=view_detail_mode,
        )
        output = Path(request.output_path) if request.output_path else self._default_output(result)
        if request.format == "csv":
            directory = output if output.suffix == "" else output.parent
            target = _write_csv_files(result, view, directory, request)
        elif output.suffix.lower() != self._suffix(request.format):
            output.mkdir(parents=True, exist_ok=True)
            target = output / self._default_filename(request.format)
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            target = output
        if request.format == "json":
            payload = _json_bytes(view)
        elif request.format == "xlsx":
            _write_xlsx(view, result, target)
            payload = b""
        elif request.format == "markdown":
            payload = _markdown_bytes(view)
        else:
            payload = b""
        if payload:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(target.name + ".tmp")
            temp.write_bytes(payload)
            temp.replace(target)
        elif not target.exists():
            raise FileNotFoundError(f"CSV 导出未生成文件: {target}")
        size = target.stat().st_size
        digest = _file_sha256(target)
        return ExportArtifact(
            format=request.format,
            path=str(target.resolve()),
            sha256=digest,
            size_bytes=size,
            content_type=CONTENT_TYPES[request.format],
        )

    @staticmethod
    def _default_output(result: ReconciliationRunResult) -> Path:
        if result.output_dir:
            return Path(result.output_dir) / "reports"
        return Path.cwd() / "batch_reports"

    @staticmethod
    def _suffix(format_name: str) -> str:
        return ".md" if format_name == "markdown" else "." + format_name

    @staticmethod
    def _default_filename(format_name: str) -> str:
        return "batch_summary.md" if format_name == "markdown" else "batch_summary." + format_name


__all__ = ["BatchExporter", "REPORT_SCHEMA_VERSION", "build_report_view"]
