"""Frozen public facade for batch reconciliation and audit evaluation.

External tools may depend on the names exported here only.  Task storage,
processing, metrics, rule evaluation and report rendering are internal details.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Any, Iterator

from audit_core.contracts.audit_api import (
    ACCEPTANCE_STATUSES,
    AcceptanceOptions,
    AcceptanceResult,
    AuditApiError,
    AuditCapabilities,
    ERROR_CODES,
    ExecutionOptions,
    ExportArtifact,
    ExportRequest,
    FILE_METRIC_NAMES,
    FILE_STATUSES,
    FileComparison,
    METRIC_DIRECTIONS,
    METRIC_NAMES,
    METRIC_STATUSES,
    MetricValue,
    PUBLIC_AUDIT_API_SCHEMA_VERSION,
    PUBLIC_RUN_SCHEMA_VERSION,
    ProgressEvent,
    RUN_METRIC_NAMES,
    RUN_STATUSES,
    ReconciliationComparison,
    ReconciliationFileResult,
    ReconciliationRunRequest,
    ReconciliationRunResult,
    SUPPORTED_EXPORT_FORMATS,
    SUPPORTED_MODES,
    SUPPORTED_PROFILES,
)
from audit_core.extraction.document import tesseract_runtime
from audit_core.extractor import GenericExtractionPipeline

from application.batch_service import SUPPORTED_INPUT_EXTENSIONS
from application.bootstrap import assemble_batch
from application.evaluation_metrics import METRIC_DEFINITIONS, metric_definition_catalog
from application.json_stream import iter_top_level_object
from application.evaluation_rules import (
    compare_reconciliation_results as _compare_results,
)
from presentation.batch_export import BatchExporter


ROOT = Path(__file__).resolve().parents[1]


def _app_version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip() or "development"
    except OSError:
        return "development"


def _load_baseline(path: str | Path) -> ReconciliationRunResult:
    return load_reconciliation_result(path)


def run_reconciliation(
    request: ReconciliationRunRequest,
    *,
    progress: Callable[[ProgressEvent], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> ReconciliationRunResult:
    """Run one or more documents through the current production chain."""
    if not isinstance(request, ReconciliationRunRequest):
        raise AuditApiError("INVALID_REQUEST", "request 必须是 ReconciliationRunRequest")
    baseline = (
        _load_baseline(request.acceptance.baseline_path)
        if request.acceptance.baseline_path else None
    )
    try:
        return assemble_batch(root=ROOT).run(
            request, progress=progress, cancel=cancel, baseline_result=baseline,
        )
    except AuditApiError:
        raise
    except FileNotFoundError as exc:
        raise AuditApiError("INPUT_NOT_FOUND", str(exc)) from exc
    except PermissionError as exc:
        raise AuditApiError("OUTPUT_NOT_WRITABLE", str(exc)) from exc
    except ValueError as exc:
        raise AuditApiError("INVALID_REQUEST", str(exc)) from exc
    except OSError as exc:
        raise AuditApiError("INTERNAL_ERROR", str(exc), {"error_type": type(exc).__name__}) from exc
    except Exception as exc:
        raise AuditApiError(
            "INTERNAL_ERROR", str(exc), {"error_type": type(exc).__name__},
        ) from exc


def load_reconciliation_result(
    result_path: str | Path,
) -> ReconciliationRunResult:
    """Load a persisted run from a run directory, result file or manifest."""
    path = Path(result_path)
    if not path.exists():
        raise AuditApiError("RESULT_NOT_FOUND", f"结果不存在: {path}")
    result_file: Path
    if path.is_dir():
        result_file = path / "audit_result.json"
        if not result_file.is_file() and (path / "manifest.json").is_file():
            path = path / "manifest.json"
            path_is_manifest = True
        else:
            path_is_manifest = False
    else:
        path_is_manifest = path.name == "manifest.json"
    if path_is_manifest:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AuditApiError("RESULT_INVALID", f"manifest 无法读取: {exc}") from exc
        artifact = (manifest.get("artifact_paths") or {}).get("audit_result")
        if artifact:
            candidate = Path(artifact)
            result_file = candidate if candidate.is_absolute() else path.parent / candidate
        else:
            result_file = path.parent / "audit_result.json"
    elif not path.is_dir():
        result_file = path
    if not result_file.is_file():
        raise AuditApiError("RESULT_NOT_FOUND", f"结果文件不存在: {result_file}")
    try:
        header: dict[str, Any] = {}
        files: list[ReconciliationFileResult] = []
        saw_files = False
        for key, value in iter_top_level_object(result_file):
            if key == "files":
                if saw_files or not isinstance(value, Iterator):
                    raise ValueError("files 必须是数组")
                saw_files = True
                for index, item in enumerate(value):
                    if not isinstance(item, dict) or not item.get("relative_path") or not item.get("status"):
                        raise ValueError(f"第 {index + 1} 个文件结果缺少 relative_path 或 status")
                    files.append(ReconciliationFileResult.from_dict(item))
            else:
                header[key] = value
        payload = {**header, "files": []}
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise AuditApiError("RESULT_INVALID", f"结果文件格式无效: {exc}") from exc
    if str(payload.get("schema_version") or "") != PUBLIC_RUN_SCHEMA_VERSION:
        raise AuditApiError(
            "RESULT_INVALID", f"结果 schema_version 无效: {payload.get('schema_version')}",
            {"expected": PUBLIC_RUN_SCHEMA_VERSION},
        )
    if not payload.get("run_id") or not saw_files:
        raise AuditApiError("RESULT_INVALID", "结果缺少 run_id 或 files")
    if not isinstance(payload.get("acceptance"), dict):
        raise AuditApiError("RESULT_INVALID", "结果缺少 acceptance")
    api_version = str(payload.get("api_version") or "")
    if api_version and api_version != str(PUBLIC_AUDIT_API_SCHEMA_VERSION):
        raise AuditApiError(
            "RESULT_INVALID", f"不兼容的 API 版本: {api_version}",
            {"expected": str(PUBLIC_AUDIT_API_SCHEMA_VERSION)},
        )
    try:
        result = ReconciliationRunResult.from_dict(payload)
        result.files = files
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        raise AuditApiError("RESULT_INVALID", f"结果数据结构无效: {exc}") from exc
    return result


def compare_reconciliation_results(
    baseline: ReconciliationRunResult,
    candidate: ReconciliationRunResult,
) -> ReconciliationComparison:
    """Compare two loaded run results by SHA-256 or normalized relative path."""
    if not isinstance(baseline, ReconciliationRunResult) or not isinstance(
        candidate, ReconciliationRunResult
    ):
        raise AuditApiError("INVALID_REQUEST", "baseline 和 candidate 必须是 ReconciliationRunResult")
    return _compare_results(baseline, candidate)


def _manifest_for_result(result: ReconciliationRunResult) -> dict[str, Any]:
    manifest_path = result.artifacts.get("manifest")
    if manifest_path:
        path = Path(manifest_path)
    elif result.output_dir:
        path = Path(result.output_dir) / "manifest.json"
    else:
        return {}
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def export_reconciliation_result(
    result: ReconciliationRunResult,
    request: ExportRequest,
) -> ExportArtifact:
    """Export an already-produced result without re-running extraction."""
    if not isinstance(result, ReconciliationRunResult):
        raise AuditApiError("INVALID_REQUEST", "result 必须是 ReconciliationRunResult")
    if not isinstance(request, ExportRequest):
        raise AuditApiError("INVALID_REQUEST", "request 必须是 ExportRequest")
    if request.format not in SUPPORTED_EXPORT_FORMATS:
        raise AuditApiError("UNSUPPORTED_FORMAT", f"不支持的导出格式: {request.format}")
    try:
        artifact = BatchExporter().export(
            result,
            request,
            metric_definitions=METRIC_DEFINITIONS,
            manifest=_manifest_for_result(result),
        )
    except (PermissionError, OSError) as exc:
        raise AuditApiError(
            "OUTPUT_NOT_WRITABLE", str(exc), {"output_path": request.output_path},
        ) from exc
    except ValueError as exc:
        raise AuditApiError("INVALID_REQUEST", str(exc)) from exc
    return artifact


def inspect_capabilities() -> AuditCapabilities:
    """Report environment and stable API capabilities without processing files."""
    executable, _data_dir, languages = tesseract_runtime()
    return AuditCapabilities(
        api_version=str(PUBLIC_AUDIT_API_SCHEMA_VERSION),
        app_version=_app_version(),
        pipeline_version=GenericExtractionPipeline.version,
        supported_input_formats=tuple(SUPPORTED_INPUT_EXTENSIONS),
        supported_modes=tuple(SUPPORTED_MODES),
        supported_acceptance_profiles=tuple(SUPPORTED_PROFILES),
        supported_export_formats=tuple(SUPPORTED_EXPORT_FORMATS),
        ocr_available=bool(executable),
        ocr_languages=tuple(str(item) for item in languages),
    )


__all__ = [
    "PUBLIC_AUDIT_API_SCHEMA_VERSION",
    "run_reconciliation",
    "load_reconciliation_result",
    "compare_reconciliation_results",
    "export_reconciliation_result",
    "inspect_capabilities",
    "AuditApiError",
]
