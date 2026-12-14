"""Frozen public DTOs for the batch audit API.

The dataclasses in this module are transport contracts.  They deliberately do
not depend on task storage, OCR, presentation or application services.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .results import UnifiedResultEnvelope


PUBLIC_AUDIT_API_SCHEMA_VERSION = 1
PUBLIC_RUN_SCHEMA_VERSION = "1"
SUPPORTED_MODES = ("reconciliation", "extraction")
SUPPORTED_PROFILES = ("report", "smoke", "regression", "strict")
SUPPORTED_EXPORT_FORMATS = ("json", "csv", "xlsx", "markdown")
RUN_STATUSES = ("completed", "partial", "failed", "cancelled")
FILE_STATUSES = ("done", "failed", "unsupported", "skipped", "cancelled")
ACCEPTANCE_STATUSES = ("pass", "warn", "fail", "not_evaluated")
METRIC_STATUSES = ("ok", "not_applicable", "incomplete", "invalid")
ERROR_CODES = (
    "INVALID_REQUEST",
    "INPUT_NOT_FOUND",
    "OUTPUT_NOT_WRITABLE",
    "UNSUPPORTED_FORMAT",
    "OCR_UNAVAILABLE",
    "RESULT_NOT_FOUND",
    "RESULT_INVALID",
    "CANCELLED",
    "INTERNAL_ERROR",
)

# Stable metric names.  New names may be appended, existing names may not be
# renamed or re-used for a different formula.
RUN_METRIC_NAMES = (
    "total_files",
    "duplicate_files",
    "completed_files",
    "failed_files",
    "unsupported_files",
    "completion_rate",
    "total_pages",
    "total_duration_seconds",
    "mean_file_seconds",
    "p95_file_seconds",
    "total_facts",
    "total_checks",
    "total_pending",
)
FILE_METRIC_NAMES = (
    "page_count",
    "processing_duration_seconds",
    "document_sha256",
    "document_size_bytes",
    "ocr_pages",
    "ocr_attempted_pages",
    "ocr_accepted_pages",
    "unreadable_pages",
    "replacement_character_pages",
    "page_method_counts",
    "table_count",
    "statement_section_count",
    "main_statement_count",
    "main_statement_types",
    "amount_cell_count",
    "bound_cell_count",
    "pending_cell_count",
    "bound_rate",
    "pending_rate",
    "fact_count",
    "observed_fact_count",
    "structure_ready_fact_count",
    "semantic_ready_fact_count",
    "rule_ready_fact_count",
    "facts_per_100_pages",
    "native_amount_token_count",
    "ocr_amount_token_count",
    "ocr_numeric_gain",
    "ocr_budget_exhausted_count",
    "ocr_accept_rate",
    "numeric_page_rate",
    "labels_without_amount_pages",
    "image_dominated_pages",
    "low_confidence_pages",
    "source_conflict_count",
    "concept_unknown_cell_count",
    "concept_unknown_rate",
    "low_confidence_cell_count",
    "low_confidence_rate",
    "invalid_amount_cell_count",
    "period_unbound_rate",
    "scope_unbound_rate",
    "currency_unbound_rate",
    "unit_unbound_rate",
    "cell_source_complete_rate",
    "note_page_count",
    "note_head_count",
    "note_table_count",
    "note_fact_count",
    "note_pending_count",
    "note_detail_count",
    "note_subtotal_count",
    "note_total_count",
    "linked_main_fact_count",
    "note_link_gap_count",
    "note_link_gap_rate",
    "note_table_per_note_head",
    "note_discovered",
    "note_facts_present",
    "note_linking_present",
    "check_count",
    "numeric_check_count",
    "note_check_count",
    "note_internal_check_count",
    "movement_check_count",
    "relation_gap_count",
    "review_required_count",
    "conclusion_counts",
    "check_density",
    "note_check_coverage",
    "main_table_count",
    "verified_main_table_count",
    "main_table_identity_rate",
    "main_note_reference_count",
    "main_note_resolved_count",
    "main_note_missing_count",
    "main_note_resolution_rate",
    "main_note_checked_count",
    "main_note_passed_count",
    "main_note_failed_count",
    "main_note_pass_rate",
    "table_total_candidate_count",
    "table_total_checked_count",
    "table_total_passed_count",
    "table_total_failed_count",
    "table_total_not_verifiable_count",
    "table_total_check_coverage",
    "table_total_pass_rate",
    "note_sum_candidate_count",
    "note_sum_checked_count",
    "note_sum_passed_count",
    "note_sum_failed_count",
    "note_sum_not_verifiable_count",
    "note_sum_check_coverage",
    "note_sum_pass_rate",
    "schema_valid",
    "artifact_complete",
    "diagnostics_complete",
    "result_fingerprint",
    "same_input_result_match",
    "unique_note_need_unresolved_count",
    "unique_note_need_unresolved_rate",
    "main_fact_note_link_gap_count",
    "main_fact_note_link_gap_rate",
    "main_note_fact_need_count",
    "main_note_fact_need_unresolved_count",
    "main_note_fact_need_resolution_rate",
)
METRIC_NAMES = (*RUN_METRIC_NAMES, *FILE_METRIC_NAMES)

# Direction is used by baseline comparison.  Neutral metrics are reported but
# are not classified as regressions or improvements.
METRIC_DIRECTIONS: dict[str, str] = {
    "completion_rate": "higher",
    "completed_files": "higher",
    "failed_files": "lower",
    "unsupported_files": "lower",
    "total_pending": "lower",
    "ocr_accept_rate": "higher",
    "numeric_page_rate": "higher",
    "bound_rate": "higher",
    "pending_rate": "lower",
    "facts_per_100_pages": "higher",
    "note_link_gap_count": "lower",
    "note_link_gap_rate": "lower",
    "unique_note_need_unresolved_count": "lower",
    "unique_note_need_unresolved_rate": "lower",
    "main_fact_note_link_gap_count": "lower",
    "main_fact_note_link_gap_rate": "lower",
    "main_note_fact_need_unresolved_count": "lower",
    "main_note_fact_need_resolution_rate": "higher",
    "note_check_coverage": "higher",
    "main_table_identity_rate": "higher",
    "main_note_resolved_count": "higher",
    "main_note_missing_count": "lower",
    "main_note_resolution_rate": "higher",
    "main_note_passed_count": "higher",
    "main_note_failed_count": "lower",
    "main_note_pass_rate": "higher",
    "table_total_checked_count": "higher",
    "table_total_passed_count": "higher",
    "table_total_failed_count": "lower",
    "table_total_not_verifiable_count": "lower",
    "table_total_check_coverage": "higher",
    "table_total_pass_rate": "higher",
    "note_sum_checked_count": "higher",
    "note_sum_passed_count": "higher",
    "note_sum_failed_count": "lower",
    "note_sum_not_verifiable_count": "lower",
    "note_sum_check_coverage": "higher",
    "note_sum_pass_rate": "higher",
    "concept_unknown_rate": "lower",
    "low_confidence_rate": "lower",
    "period_unbound_rate": "lower",
    "scope_unbound_rate": "lower",
    "currency_unbound_rate": "lower",
    "unit_unbound_rate": "lower",
    "cell_source_complete_rate": "higher",
    "structure_ready_fact_count": "higher",
    "semantic_ready_fact_count": "higher",
    "rule_ready_fact_count": "higher",
    "review_required_count": "lower",
    "relation_gap_count": "lower",
    "source_conflict_count": "lower",
}


def _dict(value: Any) -> dict[str, Any]:
    return dict(value or {})


def _list(value: Any) -> list[Any]:
    return list(value or [])


def _metric_map(value: Any) -> dict[str, "MetricValue"]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, MetricValue] = {}
    for name, item in value.items():
        if isinstance(item, MetricValue):
            result[name] = item
        elif isinstance(item, dict):
            result[name] = MetricValue.from_dict({**item, "name": item.get("name") or name})
    return result


@dataclass
class AuditApiError(Exception):
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": dict(self.details)}


@dataclass(frozen=True)
class ExecutionOptions:
    workers: int = 1
    timeout_seconds: int | None = None
    fail_fast: bool = False
    resume: bool = False
    force: bool = False
    keep_workdir: bool = False
    ocr_enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "workers": self.workers,
            "timeout_seconds": self.timeout_seconds,
            "fail_fast": self.fail_fast,
            "resume": self.resume,
            "force": self.force,
            "keep_workdir": self.keep_workdir,
            "ocr_enabled": self.ocr_enabled,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ExecutionOptions":
        data = data or {}
        return cls(
            workers=int(data.get("workers") or 1),
            timeout_seconds=(int(data["timeout_seconds"])
                            if data.get("timeout_seconds") is not None else None),
            fail_fast=bool(data.get("fail_fast")),
            resume=bool(data.get("resume")),
            force=bool(data.get("force")),
            keep_workdir=bool(data.get("keep_workdir")),
            ocr_enabled=bool(data.get("ocr_enabled", True)),
        )


@dataclass(frozen=True)
class AcceptanceOptions:
    profile: str = "report"
    rules_path: str | None = None
    baseline_path: str | None = None
    golden_dir: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "rules_path": self.rules_path,
            "baseline_path": self.baseline_path,
            "golden_dir": self.golden_dir,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AcceptanceOptions":
        data = data or {}
        return cls(
            profile=str(data.get("profile") or "report"),
            rules_path=data.get("rules_path") or None,
            baseline_path=data.get("baseline_path") or None,
            golden_dir=data.get("golden_dir") or None,
        )


@dataclass(frozen=True)
class ReconciliationRunRequest:
    input_paths: tuple[str, ...] = ()
    input_dir: str | None = None
    include_patterns: tuple[str, ...] = ("*.pdf", "*.docx", "*.doc")
    exclude_patterns: tuple[str, ...] = ()
    output_dir: str | None = None
    mode: str = "reconciliation"
    execution: ExecutionOptions = field(default_factory=ExecutionOptions)
    acceptance: AcceptanceOptions = field(default_factory=AcceptanceOptions)
    terminology_overlay_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_paths": list(self.input_paths),
            "input_dir": self.input_dir,
            "include_patterns": list(self.include_patterns),
            "exclude_patterns": list(self.exclude_patterns),
            "output_dir": self.output_dir,
            "mode": self.mode,
            "execution": self.execution.to_dict(),
            "acceptance": self.acceptance.to_dict(),
            "terminology_overlay_path": self.terminology_overlay_path,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReconciliationRunRequest":
        return cls(
            input_paths=tuple(str(item) for item in data.get("input_paths") or ()),
            input_dir=data.get("input_dir") or None,
            include_patterns=tuple(str(item) for item in (
                data.get("include_patterns") or ("*.pdf", "*.docx", "*.doc")
            )),
            exclude_patterns=tuple(str(item) for item in data.get("exclude_patterns") or ()),
            output_dir=data.get("output_dir") or None,
            mode=str(data.get("mode") or "reconciliation"),
            execution=ExecutionOptions.from_dict(data.get("execution")),
            acceptance=AcceptanceOptions.from_dict(data.get("acceptance")),
            terminology_overlay_path=data.get("terminology_overlay_path") or None,
        )


@dataclass(frozen=True)
class ProgressEvent:
    run_id: str
    file_index: int
    file_total: int
    relative_path: str
    stage: str
    percent: int
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "file_index": self.file_index,
            "file_total": self.file_total,
            "relative_path": self.relative_path,
            "stage": self.stage,
            "percent": self.percent,
            "message": self.message,
        }


@dataclass(frozen=True)
class MetricValue:
    name: str
    value: int | float | bool | str | None
    unit: str = ""
    numerator: int | float | None = None
    denominator: int | float | None = None
    status: str = "ok"
    definition_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "numerator": self.numerator,
            "denominator": self.denominator,
            "status": self.status,
            "definition_version": self.definition_version,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MetricValue":
        return cls(
            name=str(data.get("name") or ""),
            value=data.get("value"),
            unit=str(data.get("unit") or ""),
            numerator=data.get("numerator"),
            denominator=data.get("denominator"),
            status=str(data.get("status") or "ok"),
            definition_version=int(data.get("definition_version") or 1),
        )


@dataclass
class AcceptanceResult:
    profile: str
    status: str
    failures: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    checked_rules: int = 0
    accuracy_evaluated: bool = False
    accuracy_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "status": self.status,
            "failures": list(self.failures),
            "warnings": list(self.warnings),
            "checked_rules": self.checked_rules,
            "accuracy_evaluated": self.accuracy_evaluated,
            "accuracy_reason": self.accuracy_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AcceptanceResult":
        data = data or {}
        return cls(
            profile=str(data.get("profile") or "report"),
            status=str(data.get("status") or "not_evaluated"),
            failures=_list(data.get("failures")),
            warnings=_list(data.get("warnings")),
            checked_rules=int(data.get("checked_rules") or 0),
            accuracy_evaluated=bool(data.get("accuracy_evaluated")),
            accuracy_reason=str(data.get("accuracy_reason") or ""),
        )


@dataclass
class FileComparison:
    identity: str
    sha256: str = ""
    baseline_relative_path: str = ""
    candidate_relative_path: str = ""
    status: str = "unchanged"
    baseline_status: str = ""
    candidate_status: str = ""
    fingerprint_match: bool = True
    metric_deltas: dict[str, float | int | None] = field(default_factory=dict)
    regressions: list[dict[str, Any]] = field(default_factory=list)
    improvements: list[dict[str, Any]] = field(default_factory=list)
    facts_diff: list[str] = field(default_factory=list)
    checks_diff: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity,
            "sha256": self.sha256,
            "baseline_relative_path": self.baseline_relative_path,
            "candidate_relative_path": self.candidate_relative_path,
            "status": self.status,
            "baseline_status": self.baseline_status,
            "candidate_status": self.candidate_status,
            "fingerprint_match": self.fingerprint_match,
            "metric_deltas": dict(self.metric_deltas),
            "regressions": list(self.regressions),
            "improvements": list(self.improvements),
            "facts_diff": list(self.facts_diff),
            "checks_diff": list(self.checks_diff),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FileComparison":
        data = data or {}
        return cls(
            identity=str(data.get("identity") or ""),
            sha256=str(data.get("sha256") or ""),
            baseline_relative_path=str(data.get("baseline_relative_path") or ""),
            candidate_relative_path=str(data.get("candidate_relative_path") or ""),
            status=str(data.get("status") or "unchanged"),
            baseline_status=str(data.get("baseline_status") or ""),
            candidate_status=str(data.get("candidate_status") or ""),
            fingerprint_match=bool(data.get("fingerprint_match", True)),
            metric_deltas=dict(data.get("metric_deltas") or {}),
            regressions=_list(data.get("regressions")),
            improvements=_list(data.get("improvements")),
            facts_diff=[str(item) for item in data.get("facts_diff") or []],
            checks_diff=[str(item) for item in data.get("checks_diff") or []],
        )


@dataclass
class ReconciliationComparison:
    schema_version: int = 1
    baseline_run_id: str = ""
    candidate_run_id: str = ""
    added_files: list[dict[str, Any]] = field(default_factory=list)
    removed_files: list[dict[str, Any]] = field(default_factory=list)
    changed_files: list[FileComparison] = field(default_factory=list)
    metrics_delta: dict[str, float | int | None] = field(default_factory=dict)
    metrics_delta_pct: dict[str, float | None] = field(default_factory=dict)
    regressions: list[dict[str, Any]] = field(default_factory=list)
    improvements: list[dict[str, Any]] = field(default_factory=list)
    new_failures: list[dict[str, Any]] = field(default_factory=list)
    resolved_failures: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "baseline_run_id": self.baseline_run_id,
            "candidate_run_id": self.candidate_run_id,
            "added_files": list(self.added_files),
            "removed_files": list(self.removed_files),
            "changed_files": [item.to_dict() for item in self.changed_files],
            "metrics_delta": dict(self.metrics_delta),
            "metrics_delta_pct": dict(self.metrics_delta_pct),
            "regressions": list(self.regressions),
            "improvements": list(self.improvements),
            "new_failures": list(self.new_failures),
            "resolved_failures": list(self.resolved_failures),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ReconciliationComparison | None":
        if not data:
            return None
        return cls(
            schema_version=int(data.get("schema_version") or 1),
            baseline_run_id=str(data.get("baseline_run_id") or ""),
            candidate_run_id=str(data.get("candidate_run_id") or ""),
            added_files=_list(data.get("added_files")),
            removed_files=_list(data.get("removed_files")),
            changed_files=[FileComparison.from_dict(item)
                           for item in data.get("changed_files") or [] if isinstance(item, dict)],
            metrics_delta=dict(data.get("metrics_delta") or {}),
            metrics_delta_pct=dict(data.get("metrics_delta_pct") or {}),
            regressions=_list(data.get("regressions")),
            improvements=_list(data.get("improvements")),
            new_failures=_list(data.get("new_failures")),
            resolved_failures=_list(data.get("resolved_failures")),
        )


@dataclass
class ReconciliationFileResult:
    source_id: str
    sha256: str
    relative_path: str
    status: str
    error: str = ""
    company: str = ""
    year: str = ""
    page_count: int | None = None
    duration_seconds: float = 0.0
    envelope: UnifiedResultEnvelope | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, MetricValue] = field(default_factory=dict)
    acceptance: AcceptanceResult | None = None
    artifacts: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "sha256": self.sha256,
            "relative_path": self.relative_path,
            "status": self.status,
            "error": self.error,
            "company": self.company,
            "year": self.year,
            "page_count": self.page_count,
            "duration_seconds": self.duration_seconds,
            "envelope": self.envelope.to_dict() if self.envelope else None,
            "diagnostics": dict(self.diagnostics),
            "metrics": {name: metric.to_dict() for name, metric in self.metrics.items()},
            "acceptance": self.acceptance.to_dict() if self.acceptance else None,
            "artifacts": dict(self.artifacts),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReconciliationFileResult":
        payload = data.get("envelope")
        return cls(
            source_id=str(data.get("source_id") or ""),
            sha256=str(data.get("sha256") or ""),
            relative_path=str(data.get("relative_path") or ""),
            status=str(data.get("status") or "failed"),
            error=str(data.get("error") or ""),
            company=str(data.get("company") or ""),
            year=str(data.get("year") or ""),
            page_count=(int(data["page_count"]) if data.get("page_count") is not None else None),
            duration_seconds=float(data.get("duration_seconds") or 0.0),
            envelope=(UnifiedResultEnvelope.from_dict(payload)
                      if isinstance(payload, dict) else None),
            diagnostics=_dict(data.get("diagnostics")),
            metrics=_metric_map(data.get("metrics")),
            acceptance=(AcceptanceResult.from_dict(data.get("acceptance"))
                        if data.get("acceptance") else None),
            artifacts={str(key): str(value) for key, value in (data.get("artifacts") or {}).items()},
        )


@dataclass
class ReconciliationRunResult:
    schema_version: str
    run_id: str
    status: str
    app_version: str
    api_version: str
    pipeline_version: str
    started_at: str
    finished_at: str
    duration_seconds: float
    input_root: str
    output_dir: str
    files: list[ReconciliationFileResult]
    metrics: dict[str, MetricValue]
    acceptance: AcceptanceResult
    comparison: ReconciliationComparison | None = None
    artifacts: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "status": self.status,
            "app_version": self.app_version,
            "api_version": self.api_version,
            "pipeline_version": self.pipeline_version,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_seconds": self.duration_seconds,
            "input_root": self.input_root,
            "output_dir": self.output_dir,
            "files": [item.to_dict() for item in self.files],
            "metrics": {name: metric.to_dict() for name, metric in self.metrics.items()},
            "acceptance": self.acceptance.to_dict(),
            "comparison": self.comparison.to_dict() if self.comparison else None,
            "artifacts": dict(self.artifacts),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReconciliationRunResult":
        return cls(
            schema_version=str(data.get("schema_version") or PUBLIC_RUN_SCHEMA_VERSION),
            run_id=str(data.get("run_id") or ""),
            status=str(data.get("status") or "failed"),
            app_version=str(data.get("app_version") or ""),
            api_version=str(data.get("api_version") or ""),
            pipeline_version=str(data.get("pipeline_version") or ""),
            started_at=str(data.get("started_at") or ""),
            finished_at=str(data.get("finished_at") or ""),
            duration_seconds=float(data.get("duration_seconds") or 0.0),
            input_root=str(data.get("input_root") or ""),
            output_dir=str(data.get("output_dir") or ""),
            files=[ReconciliationFileResult.from_dict(item)
                   for item in data.get("files") or [] if isinstance(item, dict)],
            metrics=_metric_map(data.get("metrics")),
            acceptance=AcceptanceResult.from_dict(data.get("acceptance")),
            comparison=ReconciliationComparison.from_dict(data.get("comparison")),
            artifacts={str(key): str(value) for key, value in (data.get("artifacts") or {}).items()},
        )


@dataclass(frozen=True)
class ExportRequest:
    format: str
    output_path: str = ""
    include_facts: bool = True
    include_checks: bool = True
    include_pending: bool = True
    # "summary" keeps batch_summary lightweight; "full" explicitly embeds
    # canonical facts/checks/pending when the selected format supports them.
    detail_mode: str = "summary"

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "output_path": self.output_path,
            "include_facts": self.include_facts,
            "include_checks": self.include_checks,
            "include_pending": self.include_pending,
            "detail_mode": self.detail_mode,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExportRequest":
        return cls(
            format=str(data.get("format") or ""),
            output_path=str(data.get("output_path") or ""),
            include_facts=bool(data.get("include_facts", True)),
            include_checks=bool(data.get("include_checks", True)),
            include_pending=bool(data.get("include_pending", True)),
            detail_mode=str(data.get("detail_mode") or "summary"),
        )


@dataclass(frozen=True)
class ExportArtifact:
    format: str
    path: str
    sha256: str
    size_bytes: int
    content_type: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "path": self.path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "content_type": self.content_type,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExportArtifact":
        return cls(
            format=str(data.get("format") or ""),
            path=str(data.get("path") or ""),
            sha256=str(data.get("sha256") or ""),
            size_bytes=int(data.get("size_bytes") or 0),
            content_type=str(data.get("content_type") or ""),
        )


@dataclass(frozen=True)
class AuditCapabilities:
    api_version: str
    app_version: str
    pipeline_version: str
    supported_input_formats: tuple[str, ...]
    supported_modes: tuple[str, ...]
    supported_acceptance_profiles: tuple[str, ...]
    supported_export_formats: tuple[str, ...]
    ocr_available: bool
    ocr_languages: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "api_version": self.api_version,
            "app_version": self.app_version,
            "pipeline_version": self.pipeline_version,
            "supported_input_formats": list(self.supported_input_formats),
            "supported_modes": list(self.supported_modes),
            "supported_acceptance_profiles": list(self.supported_acceptance_profiles),
            "supported_export_formats": list(self.supported_export_formats),
            "ocr_available": self.ocr_available,
            "ocr_languages": list(self.ocr_languages),
        }


__all__ = [
    "ACCEPTANCE_STATUSES",
    "AuditApiError",
    "AcceptanceOptions",
    "AcceptanceResult",
    "AuditCapabilities",
    "ERROR_CODES",
    "ExecutionOptions",
    "ExportArtifact",
    "ExportRequest",
    "FILE_METRIC_NAMES",
    "FILE_STATUSES",
    "FileComparison",
    "METRIC_DIRECTIONS",
    "METRIC_NAMES",
    "METRIC_STATUSES",
    "MetricValue",
    "PUBLIC_AUDIT_API_SCHEMA_VERSION",
    "PUBLIC_RUN_SCHEMA_VERSION",
    "ProgressEvent",
    "RUN_METRIC_NAMES",
    "RUN_STATUSES",
    "ReconciliationComparison",
    "ReconciliationFileResult",
    "ReconciliationRunRequest",
    "ReconciliationRunResult",
    "SUPPORTED_EXPORT_FORMATS",
    "SUPPORTED_MODES",
    "SUPPORTED_PROFILES",
]
