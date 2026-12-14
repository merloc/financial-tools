"""Configurable acceptance rules, baseline comparison and optional golden checks."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from audit_core.contracts.audit_api import (
    AcceptanceResult,
    FileComparison,
    MetricValue,
    ReconciliationComparison,
    ReconciliationFileResult,
    ReconciliationRunResult,
)
from audit_core.contracts.results import UnifiedResultEnvelope


PROFILE_REPORT = "report"
PROFILE_SMOKE = "smoke"
PROFILE_REGRESSION = "regression"
PROFILE_STRICT = "strict"
SUPPORTED_PROFILES = (PROFILE_REPORT, PROFILE_SMOKE, PROFILE_REGRESSION, PROFILE_STRICT)
SUPPORTED_OPERATORS = ("<", "<=", "==", "!=", ">", ">=")
SUPPORTED_SCOPES = ("run", "file", "file_group", "baseline_delta")
SUPPORTED_SEVERITIES = ("fail", "warn", "info", "skip")
LOWER_IS_BETTER = {
    "failed_files", "unsupported_files", "total_pending", "pending_rate",
    "note_link_gap_count", "note_link_gap_rate",
    "unique_note_need_unresolved_count", "unique_note_need_unresolved_rate",
    "main_fact_note_link_gap_count", "main_fact_note_link_gap_rate",
    "main_note_fact_need_unresolved_count",
    "concept_unknown_rate",
    "low_confidence_rate", "invalid_amount_cell_count", "period_unbound_rate",
    "scope_unbound_rate", "currency_unbound_rate", "unit_unbound_rate",
    "review_required_count", "relation_gap_count", "source_conflict_count",
    "labels_without_amount_pages", "image_dominated_pages", "low_confidence_pages",
    "ocr_budget_exhausted_count",
}
HIGHER_IS_BETTER = {
    "completed_files", "completion_rate", "bound_rate", "numeric_page_rate",
    "ocr_accept_rate", "cell_source_complete_rate", "note_check_coverage",
    "main_statement_count", "note_fact_count", "linked_main_fact_count",
    "observed_fact_count", "structure_ready_fact_count",
    "semantic_ready_fact_count", "rule_ready_fact_count",
}


@dataclass(frozen=True)
class AcceptanceRule:
    id: str
    scope: str
    metric: str
    operator: str
    value: Any
    severity: str
    message: str


@dataclass(frozen=True)
class AcceptanceConfig:
    schema_version: int
    profile: str
    rules: tuple[AcceptanceRule, ...]
    source_path: str = ""
    sha256: str = ""


SMOKE_RULES = (
    AcceptanceRule("all_files_completed", "run", "failed_files", "<=", 0, "fail",
                   "存在处理失败文件"),
    AcceptanceRule("completion_rate_full", "run", "completion_rate", ">=", 1.0, "fail",
                   "存在未完成文件"),
    AcceptanceRule("no_unsupported_files", "run", "unsupported_files", "<=", 0, "fail",
                   "存在不支持的文件"),
    AcceptanceRule("main_table_required", "file", "main_statement_count", ">=", 1, "warn",
                   "未识别到主表"),
    AcceptanceRule("cell_bound_rate_floor", "file", "bound_rate", ">=", 0.3, "warn",
                   "金额单元格绑定率偏低"),
)
REGRESSION_RULES = (
    *SMOKE_RULES,
    AcceptanceRule("no_new_failures", "baseline_delta", "new_failures", "<=", 0, "fail",
                   "相对基线出现新增失败"),
)
STRICT_RULES = (
    *SMOKE_RULES,
    AcceptanceRule("numeric_check_present", "file", "numeric_check_count", ">=", 1, "warn",
                   "未生成数字勾稽检查"),
    AcceptanceRule("result_fingerprint_present", "file", "result_fingerprint", "!=", "", "fail",
                   "canonical 结果指纹缺失"),
)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_acceptance_rules(
    path: str | Path | None = None,
    *,
    profile: str = PROFILE_REPORT,
) -> AcceptanceConfig:
    if profile not in SUPPORTED_PROFILES:
        raise ValueError(f"不支持的验收 profile: {profile}")
    external: list[AcceptanceRule] = []
    source_path = ""
    sha256 = ""
    if path:
        rules_path = Path(path)
        if not rules_path.is_file():
            raise FileNotFoundError(f"验收规则文件不存在: {rules_path}")
        try:
            payload = json.loads(rules_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"无法读取验收规则: {exc}") from exc
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ValueError("验收规则 schema_version 必须为 1")
        file_profile = str(payload.get("profile") or profile)
        if file_profile not in SUPPORTED_PROFILES:
            raise ValueError(f"验收规则包含不支持的 profile: {file_profile}")
        if profile == PROFILE_REPORT and payload.get("rules"):
            profile = file_profile
        rules = payload.get("rules")
        if not isinstance(rules, list):
            raise ValueError("验收规则 rules 必须为列表")
        for index, item in enumerate(rules):
            if not isinstance(item, dict):
                raise ValueError(f"验收规则第 {index + 1} 项不是对象")
            rule_id = str(item.get("id") or "").strip()
            scope = str(item.get("scope") or "").strip()
            metric = str(item.get("metric") or "").strip()
            operator = str(item.get("operator") or "").strip()
            severity = str(item.get("severity") or "").strip()
            missing = [
                name for name, value in (
                    ("id", rule_id), ("scope", scope), ("metric", metric),
                    ("operator", operator), ("severity", severity),
                ) if not value
            ]
            if "value" not in item:
                missing.append("value")
            if missing:
                raise ValueError(f"验收规则第 {index + 1} 项缺少字段: {', '.join(missing)}")
            if scope not in SUPPORTED_SCOPES:
                raise ValueError(f"验收规则 {rule_id} 的 scope 无效: {scope}")
            if operator not in SUPPORTED_OPERATORS:
                raise ValueError(f"验收规则 {rule_id} 的 operator 无效: {operator}")
            if severity not in SUPPORTED_SEVERITIES:
                raise ValueError(f"验收规则 {rule_id} 的 severity 无效: {severity}")
            external.append(AcceptanceRule(
                id=rule_id, scope=scope, metric=metric, operator=operator,
                value=item.get("value"), severity=severity,
                message=str(item.get("message") or rule_id),
            ))
        source_path = str(rules_path.resolve())
        sha256 = _digest(rules_path)

    builtin: list[AcceptanceRule] = []
    if profile == PROFILE_SMOKE:
        builtin = list(SMOKE_RULES)
    elif profile == PROFILE_REGRESSION:
        builtin = list(REGRESSION_RULES)
    elif profile == PROFILE_STRICT:
        builtin = list(STRICT_RULES)
    # Explicit rules extend the selected profile.  Duplicate ids are invalid.
    rules = [*builtin, *external]
    ids = [rule.id for rule in rules]
    duplicate = [item for item, count in Counter(ids).items() if count > 1]
    if duplicate:
        raise ValueError("验收规则 id 重复: " + ", ".join(sorted(duplicate)))
    return AcceptanceConfig(
        schema_version=1,
        profile=profile,
        rules=tuple(rules),
        source_path=source_path,
        sha256=sha256,
    )


def _metric_value(metrics: dict[str, MetricValue], name: str) -> Any:
    metric = metrics.get(name)
    return None if metric is None else metric.value


def _coerce_pair(actual: Any, expected: Any) -> tuple[Any, Any]:
    if isinstance(actual, bool) or isinstance(expected, bool):
        if isinstance(actual, str):
            actual = actual.strip().casefold() in {"true", "1", "yes", "是"}
        if isinstance(expected, str):
            expected = expected.strip().casefold() in {"true", "1", "yes", "是"}
        return bool(actual), bool(expected)
    try:
        return float(actual), float(expected)
    except (TypeError, ValueError):
        return str(actual), str(expected)


def _compare(actual: Any, operator: str, expected: Any) -> bool:
    if actual is None:
        return False
    left, right = _coerce_pair(actual, expected)
    if operator == "<":
        return left < right
    if operator == "<=":
        return left <= right
    if operator == "==":
        return left == right
    if operator == "!=":
        return left != right
    if operator == ">":
        return left > right
    if operator == ">=":
        return left >= right
    raise ValueError(f"不支持的 operator: {operator}")


def _result_entry(rule: AcceptanceRule, actual: Any, *, source: str = "",
                  scope: str = "") -> dict[str, Any]:
    return {
        "rule_id": rule.id,
        "scope": scope or rule.scope,
        "source": source,
        "metric": rule.metric,
        "operator": rule.operator,
        "value": actual,
        "threshold": rule.value,
        "severity": rule.severity,
        "message": rule.message,
    }


def _acceptance_status(failures: list[dict[str, Any]], warnings: list[dict[str, Any]]) -> str:
    if failures:
        return "fail"
    if warnings:
        return "warn"
    return "pass"


def evaluate_acceptance(
    result: ReconciliationRunResult,
    config: AcceptanceConfig,
    *,
    golden_dir: str | Path | None = None,
    comparison: ReconciliationComparison | None = None,
) -> tuple[AcceptanceResult, dict[str, AcceptanceResult]]:
    """Evaluate run/file rules and return run + per-file acceptance."""
    if config.profile == PROFILE_REPORT:
        run_acceptance = AcceptanceResult(
            profile=config.profile,
            status="not_evaluated",
            checked_rules=0,
            accuracy_evaluated=False,
            accuracy_reason="report profile 仅输出指标，不做通过/失败判断",
        )
        file_acceptance = {
            item.source_id or item.sha256 or item.relative_path: AcceptanceResult(
                profile=config.profile,
                status="not_evaluated",
                accuracy_evaluated=False,
                accuracy_reason=run_acceptance.accuracy_reason,
            )
            for item in result.files
        }
        return run_acceptance, file_acceptance

    failures: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    infos: list[dict[str, Any]] = []
    checked = 0
    per_file_failures: dict[str, list[dict[str, Any]]] = {}
    per_file_warnings: dict[str, list[dict[str, Any]]] = {}
    per_file_infos: dict[str, list[dict[str, Any]]] = {}
    per_file_checked: Counter[str] = Counter()

    def target_key(item: ReconciliationFileResult) -> str:
        return item.source_id or item.sha256 or item.relative_path

    for rule in config.rules:
        if rule.severity == "skip":
            continue
        if rule.scope in {"run", "baseline_delta"}:
            checked += 1
            if rule.scope == "baseline_delta":
                if comparison is None:
                    infos.append({
                        **_result_entry(rule, None),
                        "reason": "未提供基线，baseline_delta 规则未执行",
                    })
                    continue
                if rule.metric == "new_failures":
                    actual: Any = len(comparison.new_failures)
                elif rule.metric == "regressions":
                    actual = len(comparison.regressions)
                elif rule.metric == "improvements":
                    actual = len(comparison.improvements)
                else:
                    actual = comparison.metrics_delta.get(rule.metric)
            else:
                actual = _metric_value(result.metrics, rule.metric)
            if actual is None:
                infos.append({**_result_entry(rule, actual), "reason": "指标数据不足"})
                continue
            if not _compare(actual, rule.operator, rule.value):
                entry = _result_entry(rule, actual, scope=rule.scope)
                if rule.severity == "fail":
                    failures.append(entry)
                else:
                    warnings.append(entry)
            continue

        # File/file_group rules are evaluated per source and aggregated into
        # the run result with a stable file identity.
        for item in result.files:
            checked += 1
            key = target_key(item)
            per_file_checked[key] += 1
            actual = _metric_value(item.metrics, rule.metric)
            if actual is None:
                per_file_infos.setdefault(key, []).append({
                    **_result_entry(rule, actual, source=item.relative_path, scope="file"),
                    "reason": "指标数据不足",
                })
                continue
            passed = _compare(actual, rule.operator, rule.value)
            entry = _result_entry(rule, actual, source=item.relative_path, scope="file")
            bucket = per_file_infos if rule.severity == "info" else (
                [] if passed else (
                    per_file_failures if rule.severity == "fail" else per_file_warnings
                )
            )
            if bucket is per_file_infos:
                bucket.setdefault(key, []).append(entry)
            elif not passed:
                bucket.setdefault(key, []).append(entry)
                (failures if rule.severity == "fail" else warnings).append(entry)

    accuracy_evaluated = False
    accuracy_reason = "未提供 golden 数据，仅输出结构、覆盖率和稳定性指标"
    if golden_dir:
        golden = evaluate_golden(result.files, golden_dir)
        accuracy_evaluated = True
        accuracy_reason = "已按文件 SHA-256 加载 golden 数据并计算语义指标"
        if golden.get("missing_golden_files"):
            infos.append({
                "kind": "golden",
                "severity": "info",
                "message": "部分文件缺少 golden",
                "value": golden["missing_golden_files"],
            })
        for name, value in golden.get("metrics", {}).items():
            infos.append({
                "kind": "golden_metric",
                "metric": name,
                "severity": "info",
                "value": value,
            })

    run_status = _acceptance_status(failures, warnings)
    run_acceptance = AcceptanceResult(
        profile=config.profile,
        status=run_status,
        failures=failures,
        warnings=[*warnings, *infos],
        checked_rules=checked,
        accuracy_evaluated=accuracy_evaluated,
        accuracy_reason=accuracy_reason,
    )
    file_acceptance: dict[str, AcceptanceResult] = {}
    for item in result.files:
        key = target_key(item)
        file_failures = per_file_failures.get(key, [])
        file_warnings = per_file_warnings.get(key, [])
        file_acceptance[key] = AcceptanceResult(
            profile=config.profile,
            status=_acceptance_status(file_failures, file_warnings),
            failures=file_failures,
            warnings=[*file_warnings, *per_file_infos.get(key, [])],
            checked_rules=per_file_checked[key],
            accuracy_evaluated=accuracy_evaluated,
            accuracy_reason=accuracy_reason,
        )
    return run_acceptance, file_acceptance


class AcceptanceEvaluator:
    """Small internal facade around rule loading and evaluation."""

    def __init__(self, *, profile: str = PROFILE_REPORT, rules_path: str | Path | None = None):
        self.config = load_acceptance_rules(rules_path, profile=profile)

    def evaluate(
        self,
        result: ReconciliationRunResult,
        *,
        golden_dir: str | Path | None = None,
        comparison: ReconciliationComparison | None = None,
    ) -> tuple[AcceptanceResult, dict[str, AcceptanceResult]]:
        return evaluate_acceptance(
            result, self.config, golden_dir=golden_dir, comparison=comparison,
        )


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _file_identity(item: ReconciliationFileResult) -> str:
    if item.sha256:
        return "sha256:" + item.sha256
    normalized = item.relative_path.replace("\\", "/").strip().casefold()
    return "path:" + normalized


def _acceptance_failure_keys(item: ReconciliationFileResult) -> set[str]:
    keys: set[str] = set()
    if item.status == "failed":
        keys.add("file:failed")
    if item.acceptance:
        for failure in item.acceptance.failures:
            keys.add(str(failure.get("rule_id") or failure.get("message") or "failure"))
    return keys


def _fact_identity(item: dict[str, Any]) -> tuple[Any, ...]:
    period = item.get("period") if isinstance(item.get("period"), dict) else {}
    return (
        item.get("concept_id"), item.get("scope"), period.get("as_of"),
        period.get("start_date"), period.get("end_date"), item.get("currency"),
        item.get("unit"), item.get("role") or item.get("measure_role"),
    )


def _check_identity(item: dict[str, Any]) -> tuple[Any, ...]:
    return (item.get("display_id") or item.get("key"), item.get("kind"), item.get("category"))


def _first_fact_difference(
    baseline: UnifiedResultEnvelope | None,
    candidate: UnifiedResultEnvelope | None,
) -> str:
    old = [dict(item) for item in (baseline.facts if baseline else [])]
    new = [dict(item) for item in (candidate.facts if candidate else [])]
    old_by_key = {_fact_identity(item): item for item in old}
    new_by_key = {_fact_identity(item): item for item in new}
    old_only = sorted(set(old_by_key) - set(new_by_key), key=str)
    new_only = sorted(set(new_by_key) - set(old_by_key), key=str)
    if old_only:
        key = old_only[0]
        return f"fact_diff: removed concept={key[0]} scope={key[1]} period={key[2] or key[3] or ''}"
    if new_only:
        key = new_only[0]
        return f"fact_diff: added concept={key[0]} scope={key[1]} period={key[2] or key[3] or ''}"
    for key in sorted(set(old_by_key) & set(new_by_key), key=str):
        previous = old_by_key[key]
        current = new_by_key[key]
        for field in ("value", "raw_amount", "page", "method", "confidence", "evidence"):
            if previous.get(field) != current.get(field):
                return (
                    f"fact_diff: concept={key[0]} scope={key[1]} "
                    f"period={key[2] or key[3] or ''} field={field} "
                    f"old={previous.get(field)} new={current.get(field)}"
                )
    return ""


def _first_check_difference(
    baseline: UnifiedResultEnvelope | None,
    candidate: UnifiedResultEnvelope | None,
) -> str:
    old = [check.to_dict() for check in (baseline.checks if baseline else [])]
    new = [check.to_dict() for check in (candidate.checks if candidate else [])]
    old_by_key = {_check_identity(item): item for item in old}
    new_by_key = {_check_identity(item): item for item in new}
    old_only = sorted(set(old_by_key) - set(new_by_key), key=str)
    new_only = sorted(set(new_by_key) - set(old_by_key), key=str)
    if old_only:
        return f"check_diff: removed key={old_only[0][0]} kind={old_only[0][1]}"
    if new_only:
        return f"check_diff: added key={new_only[0][0]} kind={new_only[0][1]}"
    for key in sorted(set(old_by_key) & set(new_by_key), key=str):
        previous = old_by_key[key]
        current = new_by_key[key]
        for field in ("conclusion", "calculated", "disclosed", "difference", "evidence"):
            if previous.get(field) != current.get(field):
                return (
                    f"check_diff: key={key[0]} field={field} "
                    f"old={previous.get(field)} new={current.get(field)}"
                )
    return ""


def _facts_fingerprint(envelope: UnifiedResultEnvelope | None) -> str:
    if envelope is None:
        return ""
    normalized = [
        {
            key: fact.get(key)
            for key in (
                "document_sha256", "raw_amount", "value", "page", "location", "entity",
                "scope", "concept_id", "period", "measure_role", "currency", "unit",
                "source_type", "source_path", "method", "confidence", "evidence",
            )
        }
        for fact in envelope.facts
    ]
    return _canonical_hash(sorted(normalized, key=lambda item: json.dumps(
        item, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )))


def _checks_fingerprint(envelope: UnifiedResultEnvelope | None) -> str:
    if envelope is None:
        return ""
    normalized = []
    for check in envelope.checks:
        payload = check.to_dict()
        normalized.append({
            key: payload.get(key)
            for key in (
                "display_id", "kind", "category", "scope", "period", "title",
                "description", "formula", "calculated", "disclosed", "difference",
                "conclusion", "severity", "confidence", "evidence", "coverage",
                "currency", "unit", "candidates", "resolution_status", "metadata",
            )
        })
    return _canonical_hash(sorted(normalized, key=lambda item: json.dumps(
        item, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )))


def compare_reconciliation_results(
    baseline: ReconciliationRunResult,
    candidate: ReconciliationRunResult,
) -> ReconciliationComparison:
    """Compare stable result objects without reading source documents."""
    baseline_files = {_file_identity(item): item for item in baseline.files}
    candidate_files = {_file_identity(item): item for item in candidate.files}
    added = [
        {
            "identity": key,
            "sha256": candidate_files[key].sha256,
            "relative_path": candidate_files[key].relative_path,
            "status": candidate_files[key].status,
        }
        for key in sorted(set(candidate_files) - set(baseline_files))
    ]
    removed = [
        {
            "identity": key,
            "sha256": baseline_files[key].sha256,
            "relative_path": baseline_files[key].relative_path,
            "status": baseline_files[key].status,
        }
        for key in sorted(set(baseline_files) - set(candidate_files))
    ]
    changed: list[FileComparison] = []
    regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []
    new_failures: list[dict[str, Any]] = []
    resolved_failures: list[dict[str, Any]] = []
    for identity in sorted(set(baseline_files) & set(candidate_files)):
        old = baseline_files[identity]
        new = candidate_files[identity]
        old_metrics = {name: metric.value for name, metric in old.metrics.items()}
        new_metrics = {name: metric.value for name, metric in new.metrics.items()}
        deltas: dict[str, float | int | None] = {}
        file_regressions: list[dict[str, Any]] = []
        file_improvements: list[dict[str, Any]] = []
        for name in sorted(set(old_metrics) & set(new_metrics)):
            left, right = old_metrics[name], new_metrics[name]
            if isinstance(left, (int, float)) and not isinstance(left, bool) and \
                    isinstance(right, (int, float)) and not isinstance(right, bool):
                delta = right - left
                deltas[name] = delta
                if delta == 0:
                    continue
                item = {
                    "identity": identity,
                    "relative_path": new.relative_path,
                    "metric": name,
                    "baseline": left,
                    "candidate": right,
                    "delta": delta,
                }
                if name in LOWER_IS_BETTER and delta > 0:
                    file_regressions.append(item)
                elif name in HIGHER_IS_BETTER and delta < 0:
                    file_regressions.append(item)
                elif name in LOWER_IS_BETTER and delta < 0:
                    file_improvements.append(item)
                elif name in HIGHER_IS_BETTER and delta > 0:
                    file_improvements.append(item)
            elif left != right:
                deltas[name] = None
        old_facts = _facts_fingerprint(old.envelope)
        new_facts = _facts_fingerprint(new.envelope)
        old_checks = _checks_fingerprint(old.envelope)
        new_checks = _checks_fingerprint(new.envelope)
        facts_diff: list[str] = []
        checks_diff: list[str] = []
        if old_facts != new_facts:
            first = _first_fact_difference(old.envelope, new.envelope)
            if first:
                facts_diff.append(first)
            facts_diff.append(
                f"facts_fingerprint: baseline={old_facts or 'missing'} candidate={new_facts or 'missing'}"
            )
        if old_checks != new_checks:
            first = _first_check_difference(old.envelope, new.envelope)
            if first:
                checks_diff.append(first)
            checks_diff.append(
                f"checks_fingerprint: baseline={old_checks or 'missing'} candidate={new_checks or 'missing'}"
            )
        old_failure_keys = _acceptance_failure_keys(old)
        new_failure_keys = _acceptance_failure_keys(new)
        for key in sorted(new_failure_keys - old_failure_keys):
            new_failures.append({
                "identity": identity, "relative_path": new.relative_path,
                "failure": key, "baseline_status": old.status,
                "candidate_status": new.status,
            })
        for key in sorted(old_failure_keys - new_failure_keys):
            resolved_failures.append({
                "identity": identity, "relative_path": new.relative_path,
                "failure": key, "baseline_status": old.status,
                "candidate_status": new.status,
            })
        status = "changed" if (
            old.status != new.status or old_facts != new_facts or old_checks != new_checks
            or any(value not in (0, None) for value in deltas.values())
        ) else "unchanged"
        if status == "changed":
            change = FileComparison(
                identity=identity,
                sha256=new.sha256 or old.sha256,
                baseline_relative_path=old.relative_path,
                candidate_relative_path=new.relative_path,
                status=status,
                baseline_status=old.status,
                candidate_status=new.status,
                fingerprint_match=old_metrics.get("result_fingerprint") == new_metrics.get("result_fingerprint"),
                metric_deltas=deltas,
                regressions=file_regressions,
                improvements=file_improvements,
                facts_diff=facts_diff,
                checks_diff=checks_diff,
            )
            changed.append(change)
            regressions.extend(file_regressions)
            improvements.extend(file_improvements)

    metric_delta: dict[str, float | int | None] = {}
    metric_delta_pct: dict[str, float | None] = {}
    for name in sorted(set(baseline.metrics) & set(candidate.metrics)):
        old = baseline.metrics[name].value
        new = candidate.metrics[name].value
        if isinstance(old, (int, float)) and not isinstance(old, bool) and \
                isinstance(new, (int, float)) and not isinstance(new, bool):
            delta = new - old
            metric_delta[name] = delta
            metric_delta_pct[name] = round(delta / old * 100, 6) if old else None
            if delta:
                entry = {
                    "metric": name, "baseline": old, "candidate": new, "delta": delta,
                }
                if name in LOWER_IS_BETTER and delta > 0:
                    regressions.append(entry)
                elif name in HIGHER_IS_BETTER and delta < 0:
                    regressions.append(entry)
                elif name in LOWER_IS_BETTER and delta < 0:
                    improvements.append(entry)
                elif name in HIGHER_IS_BETTER and delta > 0:
                    improvements.append(entry)
        elif old != new:
            metric_delta[name] = None
            metric_delta_pct[name] = None
    return ReconciliationComparison(
        schema_version=1,
        baseline_run_id=baseline.run_id,
        candidate_run_id=candidate.run_id,
        added_files=added,
        removed_files=removed,
        changed_files=changed,
        metrics_delta=metric_delta,
        metrics_delta_pct=metric_delta_pct,
        regressions=regressions,
        improvements=improvements,
        new_failures=new_failures,
        resolved_failures=resolved_failures,
    )


def _fact_key(item: dict[str, Any]) -> tuple[Any, ...]:
    period = item.get("period") if isinstance(item.get("period"), dict) else {}
    return (
        item.get("concept_id"), item.get("scope"), period.get("as_of"),
        period.get("start_date"), period.get("end_date"), item.get("currency"),
        item.get("unit"), str(item.get("value")),
    )


def _check_key(item: dict[str, Any]) -> tuple[Any, ...]:
    return (item.get("display_id") or item.get("key"), item.get("kind"), item.get("conclusion"))


def _precision_recall(expected: Iterable[Any], actual: Iterable[Any]) -> tuple[float | None, float | None]:
    expected = list(expected)
    actual = list(actual)
    if not expected and not actual:
        return 1.0, 1.0
    overlap = len(set(expected) & set(actual))
    precision = overlap / len(actual) if actual else None
    recall = overlap / len(expected) if expected else None
    return precision, recall


def evaluate_golden(
    files: Iterable[ReconciliationFileResult],
    golden_dir: str | Path,
) -> dict[str, Any]:
    """Evaluate optional per-hash golden files without issuer-specific logic."""
    root = Path(golden_dir)
    if not root.is_dir():
        return {
            "accuracy_evaluated": False,
            "reason": f"golden 目录不存在: {root}",
            "missing_golden_files": [],
            "metrics": {},
        }
    by_hash: dict[str, ReconciliationFileResult] = {}
    missing: list[str] = []
    fact_expected: list[tuple[Any, ...]] = []
    fact_actual: list[tuple[Any, ...]] = []
    check_expected: list[tuple[Any, ...]] = []
    check_actual: list[tuple[Any, ...]] = []
    amount_match: list[bool] = []
    evidence_hits = 0
    evidence_total = 0
    wrong_auto = 0
    for item in files:
        if not item.sha256:
            missing.append(item.relative_path)
            continue
        by_hash[item.sha256] = item
        path = root / "by-sha256" / f"{item.sha256}.json"
        if not path.is_file():
            missing.append(item.sha256)
            continue
        try:
            golden = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            missing.append(item.sha256)
            continue
        actual_facts = [dict(fact) for fact in (item.envelope.facts if item.envelope else [])]
        actual_checks = [check.to_dict() for check in (item.envelope.checks if item.envelope else [])]
        expected_facts = [dict(fact) for fact in golden.get("facts", []) if isinstance(fact, dict)]
        expected_checks = [dict(check) for check in golden.get("checks", []) if isinstance(check, dict)]
        for expected in expected_facts:
            fact_expected.append(_fact_key(expected))
            matching = [actual for actual in actual_facts
                        if _fact_key(actual) == _fact_key(expected)]
            if matching:
                amount_match.append(
                    str(matching[0].get("value")) == str(expected.get("value"))
                )
            expected_page = expected.get("page")
            if expected_page is not None:
                evidence_total += 1
                if any(actual.get("page") == expected_page for actual in matching):
                    evidence_hits += 1
        for actual in actual_facts:
            fact_actual.append(_fact_key(actual))
        for expected in expected_checks:
            check_expected.append(_check_key(expected))
            if any(_check_key(actual) == _check_key(expected) for actual in actual_checks):
                expected_conclusion = str(expected.get("conclusion") or "")
                matching = [actual for actual in actual_checks
                            if _check_key(actual) == _check_key(expected)]
                if expected_conclusion and matching[0].get("conclusion") != expected_conclusion:
                    wrong_auto += 1
        for actual in actual_checks:
            check_actual.append(_check_key(actual))
    fact_precision, fact_recall = _precision_recall(fact_expected, fact_actual)
    check_precision, check_recall = _precision_recall(check_expected, check_actual)
    return {
        "accuracy_evaluated": True,
        "missing_golden_files": missing,
        "files_with_golden": len(by_hash) - len(missing),
        "metrics": {
            "fact_precision": fact_precision,
            "fact_recall": fact_recall,
            "check_precision": check_precision,
            "check_recall": check_recall,
            "amount_exact_match_rate": (
                sum(amount_match) / len(amount_match) if amount_match else None
            ),
            "evidence_page_coverage": evidence_hits / evidence_total if evidence_total else None,
            "wrong_auto_conclusion_count": wrong_auto,
        },
    }


__all__ = [
    "AcceptanceConfig",
    "AcceptanceEvaluator",
    "AcceptanceRule",
    "LOWER_IS_BETTER",
    "HIGHER_IS_BETTER",
    "PROFILE_REGRESSION",
    "PROFILE_REPORT",
    "PROFILE_SMOKE",
    "PROFILE_STRICT",
    "SUPPORTED_OPERATORS",
    "SUPPORTED_PROFILES",
    "compare_reconciliation_results",
    "evaluate_acceptance",
    "evaluate_golden",
    "load_acceptance_rules",
]
