"""Execution strategy contract, factory and structural implementation."""
from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from audit_core.facts import FactCollection

from ..fact_book import FactBook
from ..gap_taxonomy import GapTaxonomyPolicy
from ..gap_taxonomy_config import load_gap_taxonomy_policy
from ..relations import load_relation_rules
from ..rules import (
    executable_rules_from_catalog,
    load_reconciliation_items,
    validate_executable_rules,
)
from ..table_relations import evaluate_table_relations
from .coverage import VerificationCoverageFactory
from .diagnostics import VerificationDiagnosticsFactory
from .executor import VerificationExecutor
from .legacy import LegacyExecutionStrategy
from .logging import LegacyLogReporter, VerificationLogReporter
from .models import ExecutionRunResult
from .plan import ACHIEVE_PLAN, VerificationPlan
from .structure import StructuralEvaluationBuilder

PROFILE_ENV = "AUDIT_EXECUTION_PROFILE"
PROFILE_CONFIG = Path(__file__).resolve().parents[3] / "config" / "execution_profile.json"


class ExecutionStrategy(Protocol):
    name: str

    def execute(self, book: FactBook, *, source_id: str,
                source_name: str) -> ExecutionRunResult: ...

    def table_relations(self, book: FactBook, *, checks: list[Any],
                        source_id: str, source_name: str,
                        evaluation: Any | None = None) -> Any: ...

    def build_coverage(self, collection: FactCollection,
                       catalog: list[dict[str, Any]], checks: list[Any],
                       table_report: Any, run: ExecutionRunResult
                       ) -> dict[str, Any]: ...

    def report_logs(self, run: ExecutionRunResult, coverage: dict[str, Any],
                    emitter: Any | None) -> None: ...

    def build_diagnostics(self, collection: FactCollection, checks: list[Any],
                          run: ExecutionRunResult, table_report: Any,
                          stage: str) -> dict[str, Any]: ...


class VerificationExecutionStrategy:
    name = "achieve"

    def __init__(self, *, plan: VerificationPlan,
                 builder: StructuralEvaluationBuilder,
                 coverage_factory: VerificationCoverageFactory,
                 diagnostics_factory: VerificationDiagnosticsFactory,
                 log_reporter: Any):
        self.plan = plan
        self.builder = builder
        self.coverage_factory = coverage_factory
        self.diagnostics_factory = diagnostics_factory
        self.log_reporter = log_reporter
        self.executor = VerificationExecutor(plan)
        self.progress_callback = None

    def execute(self, book: FactBook, *, source_id: str,
                source_name: str) -> ExecutionRunResult:
        evaluation = self.builder.build(
            book,
            table_catalog=book.collection.diagnostics.get("table_catalog") or [],
            source_id=source_id,
            source_name=source_name,
        )
        run = self.executor.execute(
            evaluation,
            progress=self.progress_callback,
        )
        run.metadata.update({
            "execution_profile": self.name,
            "plan_name": self.plan.name,
        })
        return run

    def set_progress(self, callback) -> None:
        self.progress_callback = callback

    def table_relations(self, book: FactBook, *, checks: list[Any],
                        source_id: str, source_name: str,
                        evaluation: Any | None = None) -> Any:
        return evaluate_table_relations(
            book, source_id=source_id, source_name=source_name,
            relation_checks=(),
            include_relation_totals=False,
            evaluation=evaluation,
        )

    def build_coverage(self, collection: FactCollection,
                       catalog: list[dict[str, Any]], checks: list[Any],
                       table_report: Any, run: ExecutionRunResult
                       ) -> dict[str, Any]:
        return self.coverage_factory.build(
            collection, catalog, checks, table_report, run,
        )

    def report_logs(self, run: ExecutionRunResult, coverage: dict[str, Any],
                    emitter: Any | None) -> None:
        self.log_reporter.report(run.checks, coverage, emitter)

    def build_diagnostics(self, collection: FactCollection, checks: list[Any],
                          run: ExecutionRunResult, table_report: Any,
                          stage: str) -> dict[str, Any]:
        return self.diagnostics_factory.build(
            collection, checks, run, table_report, stage,
        )


def resolve_execution_profile(default: str = "legacy") -> str:
    override = str(os.environ.get(PROFILE_ENV) or "").strip()
    if override:
        return override
    try:
        payload = json.loads(PROFILE_CONFIG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    return str(payload.get("profile") or default)


def build_execution_strategy(
    profile: str,
    *,
    rules_path: str | None = None,
    movement_threshold: Decimal = Decimal("1"),
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
    organizer_version: str = "data-organizer-phase1",
) -> ExecutionStrategy:
    policy = gap_taxonomy_policy or load_gap_taxonomy_policy()
    if profile == "achieve":
        return VerificationExecutionStrategy(
            plan=ACHIEVE_PLAN,
            builder=StructuralEvaluationBuilder(gap_taxonomy_policy=policy),
            coverage_factory=VerificationCoverageFactory(),
            diagnostics_factory=VerificationDiagnosticsFactory(),
            log_reporter=VerificationLogReporter(
                plan_name=ACHIEVE_PLAN.name,
                producer_count=len(ACHIEVE_PLAN.producers),
                semantic_catalog_loaded=False,
            ),
        )
    if profile == "legacy":
        rule_items, catalog_meta = load_reconciliation_items()
        if rules_path:
            rules, rules_meta = load_relation_rules(rules_path)
            legacy_owners = dict(catalog_meta.get("legacy_rule_owners") or {})
            for rule in rules:
                rule_id = str(rule.get("id") or "")
                if rule_id not in legacy_owners:
                    raise ValueError(f"通用关系规则缺少范表编号映射：{rule_id}")
                rule["reference_id"] = legacy_owners[rule_id]
        else:
            rules = executable_rules_from_catalog(rule_items)
            rules_meta = {
                "path": catalog_meta["path"],
                "sha256": catalog_meta["sha256"],
                "rules_version": catalog_meta["catalog_version"],
                "count": len(rules),
            }
        validate_executable_rules(rule_items, rules)
        return LegacyExecutionStrategy(
            rule_items=rule_items,
            rules=rules,
            rules_meta=rules_meta,
            catalog_meta=catalog_meta,
            movement_threshold=movement_threshold,
            gap_taxonomy_policy=policy,
            log_reporter=LegacyLogReporter(),
            organizer_version=organizer_version,
        )
    raise ValueError(f"unsupported execution profile: {profile}")


__all__ = [
    "ExecutionStrategy",
    "PROFILE_ENV",
    "VerificationExecutionStrategy",
    "build_execution_strategy",
    "resolve_execution_profile",
]
