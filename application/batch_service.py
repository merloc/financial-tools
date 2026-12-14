"""Internal batch orchestration for the frozen public audit facade."""
from __future__ import annotations

import csv
import fnmatch
import hashlib
import json
import os
import platform
import shutil
import signal
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any, Callable, Iterable

from audit_core.contracts.audit_api import (
    AcceptanceResult,
    AuditApiError,
    MetricValue,
    ProgressEvent,
    PUBLIC_AUDIT_API_SCHEMA_VERSION,
    PUBLIC_RUN_SCHEMA_VERSION,
    ReconciliationFileResult,
    ReconciliationRunRequest,
    ReconciliationRunResult,
    SUPPORTED_MODES,
    SUPPORTED_PROFILES,
)
from audit_core.contracts.results import UnifiedResultEnvelope
from audit_core.extractor import GenericExtractionPipeline

from application.evaluation_metrics import MetricEvaluator, stable_result_fingerprint
from application.evaluation_rules import (
    AcceptanceConfig,
    compare_reconciliation_results,
    evaluate_acceptance,
    load_acceptance_rules,
)
from application.result_writer import write_reconciliation_result_json
from application.runtime_factory import AuditRuntime, build_runtime
from observability import LoggingFactory
from observability.contracts import LogLevel
from observability.resource import sample_resources


SUPPORTED_INPUT_EXTENSIONS = (".pdf", ".docx", ".doc")
TEMP_NAME_PATTERNS = ("~$*", "*.tmp", "*.temp", "*.part", "*.crdownload")


@dataclass
class InventoryFile:
    sha256: str
    absolute_path: Path
    relative_path: str
    size_bytes: int
    extension: str
    duplicate_paths: list[str] = field(default_factory=list)
    supported: bool = True
    status: str = "ready"

    def to_dict(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "relative_path": self.relative_path,
            "size_bytes": self.size_bytes,
            "extension": self.extension,
            "duplicate_paths": list(self.duplicate_paths),
            "status": self.status,
        }


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_text(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(payload, encoding="utf-8")
    temp.replace(path)


def _atomic_json(path: Path, payload: Any) -> None:
    _atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n")


def _json_compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _dir_is_ignored(relative: Path) -> bool:
    return any(part.startswith(".") for part in relative.parts)


def _name_is_temporary(name: str) -> bool:
    lowered = name.casefold()
    if lowered.startswith("~$"):
        return True
    return any(fnmatch.fnmatchcase(lowered, pattern.casefold()) for pattern in TEMP_NAME_PATTERNS)


def _matches(path: Path, patterns: tuple[str, ...]) -> bool:
    text = path.as_posix()
    name = path.name
    return any(fnmatch.fnmatchcase(text, pattern) or fnmatch.fnmatchcase(name, pattern)
               for pattern in patterns)


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.name


def _root_for_paths(paths: Iterable[Path]) -> Path:
    resolved = [path.resolve() for path in paths]
    if not resolved:
        return Path.cwd()
    try:
        return Path(os.path.commonpath([str(path.parent) for path in resolved]))
    except ValueError:
        return Path.cwd()


def scan_input_inventory(request: ReconciliationRunRequest) -> tuple[Path, list[InventoryFile]]:
    """Scan, filter, hash and de-duplicate the request inputs."""
    if not request.input_paths and not request.input_dir:
        raise AuditApiError("INVALID_REQUEST", "input_paths 和 input_dir 至少提供一个")
    include = request.include_patterns or ("*.pdf", "*.docx", "*.doc")
    exclude = request.exclude_patterns
    output_root = Path(request.output_dir).resolve() if request.output_dir else None
    explicit_paths: list[Path] = []
    directory_paths: list[Path] = []
    root: Path | None = None
    if request.input_dir:
        input_dir = Path(request.input_dir)
        if not input_dir.exists():
            raise AuditApiError("INPUT_NOT_FOUND", f"输入目录不存在: {input_dir}")
        if not input_dir.is_dir():
            raise AuditApiError("INVALID_REQUEST", f"input_dir 不是目录: {input_dir}")
        root = input_dir
        ignored_batch_roots = [
            child.resolve() for child in input_dir.iterdir()
            if child.is_dir() and (child / "manifest.json").is_file()
        ]
        if output_root is not None:
            ignored_batch_roots.append(output_root)
        for path in sorted(input_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(input_dir)
            if _dir_is_ignored(rel) or _name_is_temporary(path.name):
                continue
            if ignored_batch_roots:
                try:
                    resolved = path.resolve()
                    if any(resolved.is_relative_to(batch_root) for batch_root in ignored_batch_roots):
                        continue
                except (OSError, ValueError):
                    pass
            if _matches(Path(rel.as_posix()), include) and not _matches(Path(rel.as_posix()), exclude):
                directory_paths.append(path)
    for value in request.input_paths:
        path = Path(value)
        if not path.exists():
            raise AuditApiError("INPUT_NOT_FOUND", f"输入文件不存在: {path}")
        if path.is_dir():
            for child in sorted(path.rglob("*")):
                if child.is_file() and not _dir_is_ignored(child.relative_to(path)) \
                        and not _name_is_temporary(child.name) \
                        and _matches(Path(child.relative_to(path).as_posix()), include) \
                        and not _matches(Path(child.relative_to(path).as_posix()), exclude):
                    explicit_paths.append(child)
        elif path.is_file():
            explicit_paths.append(path)
    if root is None:
        root = _root_for_paths([*explicit_paths, *directory_paths])
    all_paths = [*directory_paths, *explicit_paths]
    # Paths from input_dir are relative to input_dir. Explicit paths discovered
    # under the same root use the same stable relative form.
    by_path: dict[str, Path] = {}
    for path in all_paths:
        by_path[_relative(path, root)] = path
    ordered_paths = [by_path[key] for key in sorted(by_path)]
    groups: dict[str, list[tuple[Path, str]]] = {}
    for path in ordered_paths:
        digest = _sha256(path)
        relative = _relative(path, root)
        groups.setdefault(digest, []).append((path, relative))
    inventory: list[InventoryFile] = []
    for digest, entries in groups.items():
        entries.sort(key=lambda item: item[1])
        canonical_path, canonical_relative = entries[0]
        aliases = [relative for _, relative in entries[1:]]
        extension = canonical_path.suffix.lower()
        supported = extension in SUPPORTED_INPUT_EXTENSIONS
        inventory.append(InventoryFile(
            sha256=digest,
            absolute_path=canonical_path,
            relative_path=canonical_relative,
            size_bytes=canonical_path.stat().st_size,
            extension=extension,
            duplicate_paths=aliases,
            supported=supported,
            status="ready" if supported else "unsupported",
        ))
    inventory.sort(key=lambda item: item.relative_path)
    return root, inventory


def _inventory_payload(root: Path, inventory: list[InventoryFile]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "input_root": str(root),
        "files": [item.to_dict() for item in inventory],
    }


def _acceptance_hash(config: AcceptanceConfig) -> str:
    if config.sha256:
        return config.sha256
    payload = {
        "profile": config.profile,
        "rules": [asdict(rule) for rule in config.rules],
    }
    return hashlib.sha256(_json_compact(payload).encode("utf-8")).hexdigest()


def _run_id() -> str:
    return datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]


def _status_for_files(files: list[ReconciliationFileResult], cancelled: bool) -> str:
    if cancelled:
        return "cancelled"
    terminal = {"done", "skipped"}
    if not files:
        return "failed"
    if all(item.status in terminal for item in files) and any(item.status == "done" for item in files):
        return "completed"
    if any(item.status == "done" for item in files):
        return "partial"
    return "failed"


def _write_csv(path: Path, headers: list[str], rows: Iterable[Iterable[Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["" if value is None else value for value in row])


def _write_relation_rows(
    path: Path,
    rows: Iterable[dict[str, Any]],
    preferred_headers: Iterable[str] = (),
) -> None:
    materialized = [dict(row) for row in rows]
    headers = list(preferred_headers)
    seen = set(headers)
    for row in materialized:
        for key in row:
            if key not in seen:
                headers.append(key)
                seen.add(key)
    _write_csv(path, headers, ([row.get(header) for header in headers] for row in materialized))


def _write_table_relation_artifacts(
    artifact_root: Path,
    report: dict[str, Any],
    relative_root: str,
) -> dict[str, str]:
    definitions = (
        ("table_inventory", "table_inventory.csv", "table_verification_summary"),
        ("main_statement_tables", "main_statement_tables.csv", "main_statement_tables"),
        ("main_note_usage", "main_note_usage_ledger.csv", "main_note_usage_ledger"),
        ("table_total_checks", "table_total_checks.csv", "table_total_checks"),
        ("main_note_checks", "main_note_checks.csv", "main_note_checks"),
        ("note_internal_sum_checks", "note_internal_sum_checks.csv", "note_internal_sum_checks"),
        ("table_verification_summary", "table_verification_summary.csv", "table_verification_summary"),
        ("relation_gap_ledger", "relation_gap_ledger.csv", "relation_gap_ledger"),
        ("amount_binding_gaps", "amount_binding_gaps.csv", "amount_binding_gaps"),
    )
    artifacts: dict[str, str] = {}
    for key, filename, report_key in definitions:
        target = artifact_root / filename
        _write_relation_rows(target, report.get(report_key) or [])
        artifacts[key] = f"{relative_root}/{filename}" if relative_root else str(target)
    summary_path = artifact_root / "r2_summary.json"
    _atomic_json(summary_path, dict(report.get("summary") or {}))
    artifacts["r2_summary"] = (
        f"{relative_root}/r2_summary.json" if relative_root else str(summary_path)
    )
    return artifacts


def _write_file_artifacts(
    *,
    artifact_root: Path,
    relative_path: str,
    file_result: ReconciliationFileResult,
    task: dict[str, Any],
    run_fingerprint: str,
    relative_root: str = "",
) -> dict[str, str]:
    artifact_root.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, str] = {}
    task_path = artifact_root / "task.json"
    _atomic_json(task_path, task)
    artifacts["task"] = f"{relative_root}/task.json" if relative_root else str(task_path)
    summary_payload = {
        "run_fingerprint": run_fingerprint,
        "file_result": file_result.to_dict(),
    }
    summary_path = artifact_root / "summary.json"
    _atomic_json(summary_path, summary_payload)
    artifacts["summary"] = f"{relative_root}/summary.json" if relative_root else str(summary_path)
    diagnostics_path = artifact_root / "diagnostics.json"
    _atomic_json(diagnostics_path, file_result.diagnostics)
    artifacts["diagnostics"] = f"{relative_root}/diagnostics.json" if relative_root else str(diagnostics_path)
    source = next(
        (item for item in task.get("files") or []
         if str(item.get("id") or "") == str(file_result.source_id)),
        {},
    )
    ledger_source = Path(str((source.get("artifacts") or {}).get("rule_ledger") or ""))
    if ledger_source.is_file():
        ledger_target = artifact_root / "rule_ledger.json"
        shutil.copyfile(ledger_source, ledger_target)
        artifacts["rule_ledger"] = (
            f"{relative_root}/rule_ledger.json" if relative_root else str(ledger_target)
        )
    checks_path = artifact_root / "checks.csv"
    checks = list(file_result.envelope.checks) if file_result.envelope else []
    _write_csv(
        checks_path,
        ["key", "display_id", "kind", "category", "scope", "period", "title",
         "formula", "calculated", "disclosed", "difference", "conclusion",
         "severity", "confidence", "currency", "unit", "resolution_status",
         "evidence", "review"],
        [[
            check.key, check.display_id, check.kind, check.category, check.scope,
            check.period, check.title, check.formula, check.calculated,
            check.disclosed, check.difference, check.conclusion, check.severity,
            check.confidence, check.currency, check.unit, check.resolution_status,
            _json_compact(check.evidence),
            _json_compact(check.review.to_dict()) if check.review else "",
        ] for check in checks],
    )
    artifacts["checks"] = f"{relative_root}/checks.csv" if relative_root else str(checks_path)
    facts_path = artifact_root / "facts.csv"
    facts = list(file_result.envelope.facts) if file_result.envelope else []
    _write_csv(
        facts_path,
        ["id", "concept_id", "raw_amount", "value", "scope", "period", "measure_role",
         "currency", "unit", "page", "location", "method", "confidence", "source_type",
         "source_path", "evidence"],
        [[
            fact.get("id"), fact.get("concept_id"), fact.get("raw_amount"), fact.get("value"),
            fact.get("scope"), _json_compact(fact.get("period")), fact.get("measure_role"),
            fact.get("currency"), fact.get("unit"), fact.get("page"), fact.get("location"),
            fact.get("method"), fact.get("confidence"), fact.get("source_type"),
            _json_compact(fact.get("source_path")), _json_compact(fact.get("evidence")),
        ] for fact in facts],
    )
    artifacts["facts"] = f"{relative_root}/facts.csv" if relative_root else str(facts_path)
    pending_path = artifact_root / "pending.csv"
    pending = list((file_result.diagnostics.get("note_fact_producer") or {}).get("pending_items") or [])
    _write_csv(
        pending_path,
        ["item"],
        [[_json_compact(item)] for item in pending],
    )
    artifacts["pending"] = f"{relative_root}/pending.csv" if relative_root else str(pending_path)
    table_relations = (
        (file_result.diagnostics.get("organizer") or {}).get("table_relations")
        if isinstance(file_result.diagnostics.get("organizer"), dict) else None
    )
    if isinstance(table_relations, dict):
        artifacts.update(_write_table_relation_artifacts(
            artifact_root, table_relations, relative_root,
        ))
    artifact_entries = []
    for key, location in sorted(artifacts.items()):
        target = artifact_root / Path(str(location)).name
        if target.is_file():
            artifact_entries.append({
                "key": key,
                "path": str(location),
                "sha256": _sha256(target),
                "size_bytes": target.stat().st_size,
            })
    manifest_payload = {
        "schema_version": 1,
        "source_sha256": str(file_result.sha256 or ""),
        "relative_path": relative_path,
        "run_fingerprint": run_fingerprint,
        "result_fingerprint": stable_result_fingerprint(file_result.envelope),
        "table_relation_schema_version": (
            table_relations.get("schema_version")
            if isinstance(table_relations, dict) else None
        ),
        "check_metric_contract_version": (
            (table_relations.get("summary") or {}).get("check_metric_contract_version")
            if isinstance(table_relations, dict) else ""
        ),
        "artifacts": artifact_entries,
    }
    manifest_path = artifact_root / "artifact_manifest.json"
    _atomic_json(manifest_path, manifest_payload)
    artifacts["artifact_manifest"] = (
        f"{relative_root}/artifact_manifest.json"
        if relative_root else str(manifest_path)
    )
    return artifacts


class BatchService:
    """Run one isolated batch through the production task/processing chain."""

    def __init__(
        self,
        *,
        runtime_factory: Callable[..., AuditRuntime] = build_runtime,
        metric_evaluator: MetricEvaluator | None = None,
        logging_factory: LoggingFactory | None = None,
        root: str | Path | None = None,
    ) -> None:
        self.runtime_factory = runtime_factory
        self.metrics = metric_evaluator or MetricEvaluator()
        self.logging_factory = logging_factory or LoggingFactory()
        self.root = Path(root) if root else Path(__file__).resolve().parents[1]

    def run(
        self,
        request: ReconciliationRunRequest,
        *,
        progress: Callable[[ProgressEvent], None] | None = None,
        cancel: Callable[[], bool] | None = None,
        baseline_result: ReconciliationRunResult | None = None,
    ) -> ReconciliationRunResult:
        self._validate_request(request)
        started_at = _now()
        run_id = _run_id()
        start_monotonic = perf_counter()
        work_dir, cleanup = self._work_dir(request, run_id)
        output_dir = Path(request.output_dir) if request.output_dir else None
        if output_dir:
            self._prepare_output(output_dir)
            reports_dir = output_dir / "reports"
            artifacts_dir = output_dir / "artifacts"
            logs_dir = output_dir / "logs"
            for directory in (reports_dir, artifacts_dir, logs_dir):
                directory.mkdir(parents=True, exist_ok=True)
        else:
            reports_dir = Path(work_dir) / "reports"
            artifacts_dir = Path(work_dir) / "artifacts"
            logs_dir = Path(work_dir) / "logs"
            for directory in (reports_dir, artifacts_dir, logs_dir):
                directory.mkdir(parents=True, exist_ok=True)
        logging = self.logging_factory.create(
            mode="batch", output_dir=output_dir or work_dir, run_id=run_id,
        )
        log = logging.session
        log.emit("run.started", data={"mode": request.mode})
        log.flush()
        sample_stop = threading.Event()

        def sample_loop() -> None:
            while not sample_stop.is_set():
                try:
                    log.emit("resource.sample", data={
                        **sample_resources(output_dir or Path(work_dir)), **log.status,
                    })
                    log.flush()
                except Exception:
                    pass
                sample_stop.wait(5)

        sampler = threading.Thread(target=sample_loop, daemon=True, name="batch-resource-sampler")
        sampler.start()
        runtime: AuditRuntime | None = None
        file_results: list[ReconciliationFileResult] = []
        cancelled = False
        try:
            with log.stage("inventory"):
                root, inventory = scan_input_inventory(request)
            log.flush()
            config = load_acceptance_rules(
                request.acceptance.rules_path, profile=request.acceptance.profile,
            )
            acceptance_hash = _acceptance_hash(config)
            if request.mode == "inventory":
                runtime = None
            else:
                with log.stage("runtime_assemble"):
                    runtime = self.runtime_factory(
                        work_dir=work_dir,
                        terminology_overlay_path=request.terminology_overlay_path,
                        ocr_enabled=request.execution.ocr_enabled,
                        root=self.root,
                    )
            inventory_payload = _inventory_payload(root, inventory)
            if output_dir:
                _atomic_json(output_dir / "inventory.json", inventory_payload)
            self._emit(progress, ProgressEvent(
                run_id=run_id, file_index=0, file_total=len(inventory),
                relative_path="", stage="inventory", percent=0,
                message=f"发现 {len(inventory)} 个唯一文件，{sum(len(item.duplicate_paths) for item in inventory)} 个重复路径",
            ))
            if request.mode == "inventory":
                for index, item in enumerate(inventory, start=1):
                    file_results.append(ReconciliationFileResult(
                        source_id="",
                        sha256=item.sha256,
                        relative_path=item.relative_path,
                        status="skipped" if item.supported else "unsupported",
                        duration_seconds=0.0,
                        diagnostics={"inventory": item.to_dict()},
                        artifacts={},
                    ))
                cancelled = False
            else:
                if runtime is None:
                    raise RuntimeError("runtime was not assembled")
                run_fingerprint_base = {
                    "application_version": runtime.application_version,
                    "pipeline_version": runtime.pipeline_version,
                    "terminology_digest": runtime.terminology_digest,
                    "grammar_hash": runtime.grammar_hash,
                    "note_rules_hash": runtime.note_rules_hash,
                    "presentation_rules_hash": runtime.present_rules_hash,
                    "acceptance_config_hash": acceptance_hash,
                    "mode": request.mode,
                    "ocr_enabled": request.execution.ocr_enabled,
                }
                for index, item in enumerate(inventory, start=1):
                    file_log = log.child(file_id=item.sha256, relative_path=item.relative_path)
                    file_log.emit("run.file_started")
                    if cancel and cancel():
                        cancelled = True
                        file_results.append(self._cancelled_result(item))
                        for pending_item in inventory[index:]:
                            file_results.append(self._skipped_result(pending_item, "cancelled"))
                        break
                    if not item.supported:
                        unsupported = self._unsupported_result(item)
                        file_results.append(unsupported)
                        file_log.emit("run.file_finished", level=LogLevel.WARNING,
                                      data={"status": unsupported.status, "error_code": "UNSUPPORTED_FILE"})
                        self._emit(progress, ProgressEvent(
                            run_id=run_id, file_index=index, file_total=len(inventory),
                            relative_path=item.relative_path, stage="failed",
                            percent=100, message="不支持的文件格式",
                        ))
                        if request.execution.fail_fast:
                            for pending_item in inventory[index:]:
                                file_results.append(self._skipped_result(
                                    pending_item, "fail_fast",
                                ))
                            break
                    else:
                        fingerprint = hashlib.sha256(_json_compact({
                            "file_sha256": item.sha256, **run_fingerprint_base,
                        }).encode("utf-8")).hexdigest()
                        resumed = None
                        if request.execution.resume and not request.execution.force:
                            resumed = self._load_resume_artifact(
                                artifacts_dir=artifacts_dir,
                                item=item,
                                run_fingerprint=fingerprint,
                            )
                        if resumed is not None:
                            file_results.append(resumed)
                            file_log.emit("run.file_finished", data={
                                "status": resumed.status, "reused": True,
                                "fact_count": self._metric_value(resumed, "fact_count"),
                                "check_count": self._metric_value(resumed, "check_count"),
                                "pending_count": self._metric_value(resumed, "pending_cell_count"),
                            }, duration_seconds=resumed.duration_seconds)
                            self._emit(progress, ProgressEvent(
                                run_id=run_id, file_index=index, file_total=len(inventory),
                                relative_path=item.relative_path, stage="done",
                                percent=100, message="复用已完成产物",
                            ))
                        else:
                            with file_log.stage("processing"):
                                file_result = self._process_one(
                                    runtime=runtime,
                                    item=item,
                                    index=index,
                                    total=len(inventory),
                                    run_id=run_id,
                                    run_fingerprint=fingerprint,
                                    artifacts_dir=artifacts_dir,
                                    mode=request.mode,
                                    timeout_seconds=request.execution.timeout_seconds,
                                    progress=progress,
                                    log=file_log,
                                )
                            file_results.append(file_result)
                            file_log.emit("run.file_finished", data={
                                "status": file_result.status,
                                "fact_count": self._metric_value(file_result, "fact_count"),
                                "check_count": self._metric_value(file_result, "check_count"),
                                "pending_count": self._metric_value(file_result, "pending_cell_count"),
                                "error_code": "PROCESSING_FAILED" if file_result.status == "failed" else "",
                            }, duration_seconds=file_result.duration_seconds)
                            if (
                                request.execution.fail_fast
                                and file_result.status in {"failed", "unsupported"}
                            ):
                                for pending_item in inventory[index:]:
                                    file_results.append(self._skipped_result(
                                        pending_item, "fail_fast",
                                    ))
                                break
            duration = perf_counter() - start_monotonic
            run_metrics = self.metrics.run_metrics(
                file_results,
                duration_seconds=duration,
                duplicate_files=sum(len(item.duplicate_paths) for item in inventory),
            )
            provisional = self._result_shell(
                run_id=run_id,
                files=file_results,
                metrics=run_metrics,
                acceptance=AcceptanceResult(profile=config.profile, status="not_evaluated"),
                input_root=str(root),
                output_dir=str(output_dir or ""),
                duration_seconds=duration,
                started_at=started_at,
                application_version=(runtime.application_version if runtime else "development"),
                pipeline_version=(runtime.pipeline_version if runtime else GenericExtractionPipeline.version),
                status=_status_for_files(file_results, cancelled),
            )
            comparison = (
                compare_reconciliation_results(baseline_result, provisional)
                if baseline_result is not None else None
            )
            provisional.comparison = comparison
            with log.stage("acceptance"):
                acceptance, per_file_acceptance = evaluate_acceptance(
                    provisional,
                    config,
                    golden_dir=request.acceptance.golden_dir,
                    comparison=comparison,
                )
            for item in file_results:
                key = item.source_id or item.sha256 or item.relative_path
                item.acceptance = per_file_acceptance.get(key)
            if baseline_result is not None:
                # Recompute after file-level acceptance is attached so
                # new_failures/resolved_failures reflect both processing errors
                # and configured acceptance rules.
                comparison = compare_reconciliation_results(baseline_result, provisional)
                provisional.comparison = comparison
                acceptance, per_file_acceptance = evaluate_acceptance(
                    provisional,
                    config,
                    golden_dir=request.acceptance.golden_dir,
                    comparison=comparison,
                )
                for item in file_results:
                    key = item.source_id or item.sha256 or item.relative_path
                    item.acceptance = per_file_acceptance.get(key)
            finished_at = _now()
            result = self._result_shell(
                run_id=run_id,
                files=file_results,
                metrics=run_metrics,
                acceptance=acceptance,
                input_root=str(root),
                output_dir=str(output_dir or ""),
                duration_seconds=duration,
                started_at=started_at,
                finished_at=finished_at,
                application_version=(runtime.application_version if runtime else "development"),
                pipeline_version=(runtime.pipeline_version if runtime else GenericExtractionPipeline.version),
                status=("completed" if request.mode == "inventory"
                        else _status_for_files(file_results, cancelled)),
            )
            result.comparison = comparison
            if cancel and cancel() and not cancelled:
                cancelled = True
                result.status = "cancelled"
            if output_dir:
                with log.stage("artifact_write"):
                    with log.stage("report_export"):
                        self._write_run_outputs(
                            result=result,
                            inventory=inventory,
                            inventory_payload=inventory_payload,
                            runtime=runtime,
                            request=request,
                            acceptance_hash=acceptance_hash,
                            work_dir=work_dir,
                        )
            log.emit("run.finished", data={"status": result.status,
                                           "file_count": len(result.files),
                                           "acceptance": result.acceptance.status},
                     duration_seconds=perf_counter() - start_monotonic)
            return result
        except Exception as exc:
            log.error(exc, code=getattr(exc, "code", "BATCH_FAILED"))
            log.emit("run.finished", level=LogLevel.ERROR, data={"status": "failed"},
                     duration_seconds=perf_counter() - start_monotonic)
            raise
        finally:
            sample_stop.set()
            sampler.join(timeout=1)
            log.close()
            if cleanup and not request.execution.keep_workdir:
                shutil.rmtree(work_dir, ignore_errors=True)

    @staticmethod
    def _metric_value(result: ReconciliationFileResult, name: str) -> int | float | None:
        metric = result.metrics.get(name)
        return metric.value if metric else None

    def _validate_request(self, request: ReconciliationRunRequest) -> None:
        modes = (*SUPPORTED_MODES, "inventory")
        if request.mode not in modes:
            raise AuditApiError("INVALID_REQUEST", f"不支持的 mode: {request.mode}")
        if request.acceptance.profile not in SUPPORTED_PROFILES:
            raise AuditApiError("INVALID_REQUEST", f"不支持的 profile: {request.acceptance.profile}")
        if request.execution.workers < 1:
            raise AuditApiError("INVALID_REQUEST", "workers 必须大于 0")
        if request.execution.timeout_seconds is not None and request.execution.timeout_seconds <= 0:
            raise AuditApiError("INVALID_REQUEST", "timeout_seconds 必须大于 0")
        if request.terminology_overlay_path and not Path(request.terminology_overlay_path).exists():
            raise AuditApiError("INPUT_NOT_FOUND", f"术语覆盖层不存在: {request.terminology_overlay_path}")

    def _work_dir(self, request: ReconciliationRunRequest, run_id: str) -> tuple[Path, bool]:
        if request.output_dir:
            work = Path(request.output_dir) / "work"
            work.mkdir(parents=True, exist_ok=True)
            return work, False
        directory = Path(tempfile.mkdtemp(prefix="annual-check-batch-"))
        return directory, True

    def _prepare_output(self, output: Path) -> None:
        try:
            output.mkdir(parents=True, exist_ok=True)
            probe = output / ".write-probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
        except OSError as exc:
            raise AuditApiError(
                "OUTPUT_NOT_WRITABLE", f"输出目录不可写: {output}", {"error": str(exc)},
            ) from exc

    def _emit(
        self,
        callback: Callable[[ProgressEvent], None] | None,
        event: ProgressEvent,
    ) -> None:
        if callback is not None:
            callback(event)

    def _result_shell(
        self,
        *,
        run_id: str,
        files: list[ReconciliationFileResult],
        metrics: dict[str, MetricValue],
        acceptance: AcceptanceResult,
        input_root: str,
        output_dir: str,
        duration_seconds: float,
        started_at: str,
        application_version: str,
        pipeline_version: str,
        status: str = "completed",
        finished_at: str = "",
    ) -> ReconciliationRunResult:
        return ReconciliationRunResult(
            schema_version=PUBLIC_RUN_SCHEMA_VERSION,
            run_id=run_id,
            status=status,
            app_version=application_version,
            api_version=str(PUBLIC_AUDIT_API_SCHEMA_VERSION),
            pipeline_version=pipeline_version,
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=round(duration_seconds, 6),
            input_root=input_root,
            output_dir=output_dir,
            files=files,
            metrics=metrics,
            acceptance=acceptance,
            artifacts={},
        )

    def _unsupported_result(self, item: InventoryFile) -> ReconciliationFileResult:
        return ReconciliationFileResult(
            source_id="",
            sha256=item.sha256,
            relative_path=item.relative_path,
            status="unsupported",
            error=f"不支持的文件格式: {item.extension}",
            page_count=None,
            duration_seconds=0.0,
            diagnostics={"inventory": item.to_dict()},
            artifacts={},
        )

    def _cancelled_result(self, item: InventoryFile) -> ReconciliationFileResult:
        return ReconciliationFileResult(
            source_id="",
            sha256=item.sha256,
            relative_path=item.relative_path,
            status="cancelled",
            error="批次已取消",
            diagnostics={"inventory": item.to_dict()},
        )

    def _skipped_result(self, item: InventoryFile, reason: str) -> ReconciliationFileResult:
        return ReconciliationFileResult(
            source_id="",
            sha256=item.sha256,
            relative_path=item.relative_path,
            status="skipped",
            error=reason,
            diagnostics={"inventory": item.to_dict(), "skip_reason": reason},
        )

    def _process_one(
        self,
        *,
        runtime: AuditRuntime,
        item: InventoryFile,
        index: int,
        total: int,
        run_id: str,
        run_fingerprint: str,
        artifacts_dir: Path,
        mode: str,
        timeout_seconds: int | None,
        progress: Callable[[ProgressEvent], None] | None,
        log=None,
    ) -> ReconciliationFileResult:
        self._emit(progress, ProgressEvent(
            run_id=run_id, file_index=index, file_total=total,
            relative_path=item.relative_path, stage="queued", percent=0,
        ))
        unique_source_id = uuid.uuid4().hex
        stored = unique_source_id + item.extension
        target = runtime.files_dir / stored
        shutil.copy2(item.absolute_path, target)
        source = {
            "id": unique_source_id,
            "name": item.relative_path,
            "stored": stored,
            "status": "queued",
            "sha256": item.sha256,
        }
        task = runtime.task_service.create(
            [source],
            stage="extraction" if mode == "extraction" else "reconciliation",
            terminology=runtime.terminology,
            pipeline_version=runtime.pipeline_version,
        )
        task_id = task["id"]
        started = perf_counter()
        processing_error = ""
        previous_error_callback = runtime.processing_service.error_callback
        previous_log = runtime.processing_service.log
        runtime.processing_service.log = log
        runtime.processing_service.error_callback = (
            lambda exc, source_id: log.child(file_id=source_id, stage="processing").error(
                exc, code="PROCESSING_FAILED")
        ) if log is not None else previous_error_callback
        try:
            self._emit(progress, ProgressEvent(
                run_id=run_id, file_index=index, file_total=total,
                relative_path=item.relative_path, stage="preparing", percent=5,
                message="准备生产链处理",
            ))
            self._process_with_timeout(runtime, task_id, timeout_seconds)
        except Exception as exc:  # ProcessingService normally converts these to file failure.
            processing_error = str(exc)[:500]
            if log is not None:
                log.child(stage="processing").error(exc, code="PROCESSING_FAILED")
        finally:
            runtime.processing_service.error_callback = previous_error_callback
            runtime.processing_service.log = previous_log
        task = runtime.task_service.get(task_id)
        source = task["files"][0]
        duration = max(0.0, perf_counter() - started)
        if source.get("status") != "done":
            source["status"] = "failed"
            source.setdefault("error", processing_error or "处理未完成")
        envelope = None
        payload = source.get("result_envelope")
        if isinstance(payload, dict):
            try:
                envelope = UnifiedResultEnvelope.from_dict(payload)
            except (TypeError, ValueError, KeyError):
                envelope = None
        if envelope is None and source.get("status") == "done":
            source["status"] = "failed"
            source.setdefault("error", "canonical result envelope 缺失或无法反序列化")
        metrics = self.metrics.file_metrics(source, envelope, status=source.get("status"))
        file_result = ReconciliationFileResult(
            source_id=str(source.get("id") or unique_source_id),
            sha256=item.sha256,
            relative_path=item.relative_path,
            status=str(source.get("status") or "failed"),
            error=str(source.get("error") or processing_error),
            company=str(source.get("company") or ""),
            year=str(source.get("year") or ""),
            page_count=(int(source["pages"]) if source.get("pages") is not None else metrics[
                "page_count"].value),
            duration_seconds=round(duration, 6),
            envelope=envelope,
            diagnostics=dict(source.get("diagnostics") or {}),
            metrics=metrics,
            artifacts={},
        )
        artifact_root = artifacts_dir / item.sha256
        file_result.artifacts = _write_file_artifacts(
            artifact_root=artifact_root,
            relative_path=item.relative_path,
            file_result=file_result,
            task=task,
            run_fingerprint=run_fingerprint,
            relative_root=f"artifacts/{item.sha256}",
        )
        self._emit(progress, ProgressEvent(
            run_id=run_id, file_index=index, file_total=total,
            relative_path=item.relative_path,
            stage="done" if file_result.status == "done" else "failed",
            percent=100, message=file_result.error or "处理完成",
        ))
        return file_result

    def _process_with_timeout(
        self,
        runtime: AuditRuntime,
        task_id: str,
        timeout: int | None,
    ) -> None:
        if timeout is None:
            runtime.processing_service.process(task_id)
            return
        if threading.current_thread() is not threading.main_thread() or not hasattr(signal, "SIGALRM"):
            runtime.processing_service.process(task_id)
            return

        def _raise_timeout(signum, frame):
            raise TimeoutError(f"单文件处理超时: {timeout}s")

        previous = signal.getsignal(signal.SIGALRM)
        try:
            signal.signal(signal.SIGALRM, _raise_timeout)
            signal.setitimer(signal.ITIMER_REAL, float(timeout))
            runtime.processing_service.process(task_id)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def _load_resume_artifact(
        self,
        *,
        artifacts_dir: Path,
        item: InventoryFile,
        run_fingerprint: str,
    ) -> ReconciliationFileResult | None:
        summary_path = artifacts_dir / item.sha256 / "summary.json"
        if not summary_path.is_file():
            return None
        try:
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
            if payload.get("run_fingerprint") != run_fingerprint:
                return None
            restored = ReconciliationFileResult.from_dict(payload.get("file_result") or {})
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return None
        if restored.status != "done" or restored.envelope is None:
            return None
        restored.relative_path = item.relative_path
        restored.artifacts = {
            key: str(value) for key, value in (payload.get("file_result") or {}).get("artifacts", {}).items()
        }
        return restored

    def _write_run_outputs(
        self,
        *,
        result: ReconciliationRunResult,
        inventory: list[InventoryFile],
        inventory_payload: dict[str, Any],
        runtime: AuditRuntime | None,
        request: ReconciliationRunRequest,
        acceptance_hash: str,
        work_dir: Path,
    ) -> None:
        output = Path(request.output_dir or "")
        reports = output / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        artifact_paths = {
            "manifest": str(output / "manifest.json"),
            "audit_result": str(output / "audit_result.json"),
            "inventory": str(output / "inventory.json"),
            "file_results_json": str(reports / "file_results.json"),
            "file_results_csv": str(reports / "file_results.csv"),
            "acceptance": str(reports / "acceptance.json"),
            "log": str(output / "logs" / "batch.log"),
        }
        result.artifacts.update(artifact_paths)
        file_results_payload = [
            {
                "sha256": item.sha256,
                "relative_path": item.relative_path,
                "status": item.status,
                "error": item.error,
                "company_detected": item.company,
                "year_detected": item.year,
                "page_count": item.page_count,
                "duration_seconds": item.duration_seconds,
                "metrics": {name: metric.value for name, metric in item.metrics.items()},
                "acceptance": item.acceptance.to_dict() if item.acceptance else None,
                "artifacts": dict(item.artifacts),
            }
            for item in result.files
        ]
        _atomic_json(reports / "file_results.json", file_results_payload)
        _write_csv(
            reports / "file_results.csv",
            ["sha256", "relative_path", "status", "company", "year", "page_count",
             "duration_seconds", "fact_count", "observed_fact_count",
             "structure_ready_fact_count", "semantic_ready_fact_count",
             "rule_ready_fact_count", "check_count", "bound_rate",
             "unique_note_need_unresolved_count", "main_fact_note_link_gap_count",
             "note_link_gap_count", "main_table_count",
             "verified_main_table_count", "main_note_reference_count",
             "main_note_resolved_count", "main_note_missing_count",
             "main_note_fact_need_count", "main_note_fact_need_unresolved_count",
             "table_total_checked_count", "table_total_passed_count",
             "table_total_failed_count", "table_total_not_verifiable_count",
             "note_sum_checked_count", "note_sum_passed_count",
             "note_sum_failed_count", "note_sum_not_verifiable_count",
             "acceptance_status", "error"],
            [[
                item.sha256, item.relative_path, item.status, item.company, item.year,
                item.page_count, item.duration_seconds,
                item.metrics.get("fact_count").value if item.metrics.get("fact_count") else None,
                item.metrics.get("observed_fact_count").value if item.metrics.get("observed_fact_count") else None,
                item.metrics.get("structure_ready_fact_count").value if item.metrics.get("structure_ready_fact_count") else None,
                item.metrics.get("semantic_ready_fact_count").value if item.metrics.get("semantic_ready_fact_count") else None,
                item.metrics.get("rule_ready_fact_count").value if item.metrics.get("rule_ready_fact_count") else None,
                item.metrics.get("check_count").value if item.metrics.get("check_count") else None,
                item.metrics.get("bound_rate").value if item.metrics.get("bound_rate") else None,
                item.metrics.get("unique_note_need_unresolved_count").value if item.metrics.get("unique_note_need_unresolved_count") else None,
                item.metrics.get("main_fact_note_link_gap_count").value if item.metrics.get("main_fact_note_link_gap_count") else None,
                item.metrics.get("note_link_gap_count").value if item.metrics.get("note_link_gap_count") else None,
                item.metrics.get("main_table_count").value if item.metrics.get("main_table_count") else None,
                item.metrics.get("verified_main_table_count").value if item.metrics.get("verified_main_table_count") else None,
                item.metrics.get("main_note_reference_count").value if item.metrics.get("main_note_reference_count") else None,
                item.metrics.get("main_note_resolved_count").value if item.metrics.get("main_note_resolved_count") else None,
                item.metrics.get("main_note_missing_count").value if item.metrics.get("main_note_missing_count") else None,
                item.metrics.get("main_note_fact_need_count").value if item.metrics.get("main_note_fact_need_count") else None,
                item.metrics.get("main_note_fact_need_unresolved_count").value if item.metrics.get("main_note_fact_need_unresolved_count") else None,
                item.metrics.get("table_total_checked_count").value if item.metrics.get("table_total_checked_count") else None,
                item.metrics.get("table_total_passed_count").value if item.metrics.get("table_total_passed_count") else None,
                item.metrics.get("table_total_failed_count").value if item.metrics.get("table_total_failed_count") else None,
                item.metrics.get("table_total_not_verifiable_count").value if item.metrics.get("table_total_not_verifiable_count") else None,
                item.metrics.get("note_sum_checked_count").value if item.metrics.get("note_sum_checked_count") else None,
                item.metrics.get("note_sum_passed_count").value if item.metrics.get("note_sum_passed_count") else None,
                item.metrics.get("note_sum_failed_count").value if item.metrics.get("note_sum_failed_count") else None,
                item.metrics.get("note_sum_not_verifiable_count").value if item.metrics.get("note_sum_not_verifiable_count") else None,
                item.acceptance.status if item.acceptance else "not_evaluated",
                item.error,
            ] for item in result.files],
        )
        _atomic_json(reports / "acceptance.json", result.acceptance.to_dict())
        manifest = {
            "schema_version": 1,
            "tool_version": result.app_version,
            "application_version": result.app_version,
            "api_version": result.api_version,
            "pipeline_version": result.pipeline_version,
            "terminology_digest": runtime.terminology_digest if runtime else "",
            "grammar_hash": runtime.grammar_hash if runtime else "",
            "note_rules_hash": runtime.note_rules_hash if runtime else "",
            "presentation_rules_hash": runtime.present_rules_hash if runtime else "",
            "extraction_policy_hash": runtime.extraction_policy_hash if runtime else "",
            "provider_runtime": runtime.provider_diagnostics if runtime else {},
            "acceptance_config_hash": acceptance_hash,
            "ocr_runtime": runtime.runtime_diagnostics.get("tesseract", {}) if runtime else {},
            "python_version": platform.python_version(),
            "operating_system": platform.system() + " " + platform.release(),
            "architecture": platform.machine(),
            "cpu_count": os.cpu_count(),
            "input_root": result.input_root,
            "run_id": result.run_id,
            "run_status": result.status,
            "run_parameters": request.to_dict(),
            "started_at": result.started_at,
            "finished_at": result.finished_at,
            "duration_seconds": result.duration_seconds,
            "files": [item.to_dict() for item in inventory],
            "uses_golden": bool(request.acceptance.golden_dir),
            "compares_baseline": request.acceptance.baseline_path is not None,
            "artifact_paths": artifact_paths,
        }
        # Write the canonical result before publishing the new manifest so a
        # serialization failure leaves the previous valid manifest/result pair
        # usable.  File records are serialized one at a time.
        write_reconciliation_result_json(result, output / "audit_result.json")
        _atomic_json(output / "manifest.json", manifest)
        _atomic_json(output / "inventory.json", inventory_payload)
        # The logging session owns batch.log; its append-only records survive interruption.


__all__ = [
    "BatchService",
    "InventoryFile",
    "SUPPORTED_INPUT_EXTENSIONS",
    "scan_input_inventory",
]
