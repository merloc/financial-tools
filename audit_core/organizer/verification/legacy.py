"""Legacy execution strategy: the only place that wires REL/L2/L3/MOV."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from audit_core.facts import FactCollection, summarize_fact_readiness

from ..coverage import build_coverage
from ..fact_book import FactBook
from ..gap_taxonomy import GapTaxonomyPolicy
from ..relation_ledger_builder import apply_usage_gap_fields
from ..rules import (
    RuleExecutor,
    build_rule_ledger,
    compact_rule_ledger,
    summarize_rule_ledger,
)
from ..table_relations import evaluate_table_relations
from .models import ExecutionRunResult
from .projection import formal_check_metrics


class LegacyExecutionStrategy:
    name = "legacy"

    def __init__(self, *, rule_items: list[Any], rules: list[dict[str, Any]],
                 rules_meta: dict[str, Any], catalog_meta: dict[str, Any],
                 movement_threshold: Decimal = Decimal("1"),
                 gap_taxonomy_policy: GapTaxonomyPolicy,
                 log_reporter: Any,
                 organizer_version: str = "data-organizer-phase1"):
        self.rule_items = list(rule_items)
        self.rules = list(rules)
        self.rules_meta = dict(rules_meta)
        self.catalog_meta = dict(catalog_meta)
        self.movement_threshold = movement_threshold
        self.gap_taxonomy_policy = gap_taxonomy_policy
        self.log_reporter = log_reporter
        self.organizer_version = organizer_version

    def execute(self, book: FactBook, *, source_id: str,
                source_name: str) -> ExecutionRunResult:
        execution = RuleExecutor(
            self.rules, movement_threshold=self.movement_threshold,
        ).execute(book, source_id=source_id, source_name=source_name)
        relation_gaps = [
            dict(outcome.gap) for outcome in execution.outcomes
            if outcome.family == "main_statement" and outcome.gap is not None
        ]
        note_gaps = [
            dict(outcome.gap) for outcome in execution.outcomes
            if outcome.family == "note_crosscheck" and outcome.gap is not None
        ]
        ledger = build_rule_ledger(self.rule_items, execution.outcomes)
        return ExecutionRunResult(
            checks=list(execution.checks),
            candidate_decisions=list(execution.candidate_decisions),
            relation_gaps=relation_gaps,
            note_gaps=note_gaps,
            ledger=ledger,
            ledger_summary=summarize_rule_ledger(ledger),
            metadata={
                "rules_version": self.rules_meta.get("rules_version", ""),
                "reconciliation_catalog_version": self.catalog_meta.get(
                    "catalog_version", ""
                ),
            },
        )

    def table_relations(self, book: FactBook, *, checks: list[Any],
                        source_id: str, source_name: str,
                        evaluation: Any | None = None) -> Any:
        return evaluate_table_relations(
            book, source_id=source_id, source_name=source_name,
            relation_checks=checks,
            include_relation_totals=True,
            gap_taxonomy_policy=self.gap_taxonomy_policy,
        )

    def build_coverage(self, collection: FactCollection,
                       catalog: list[dict[str, Any]], checks: list[Any],
                       table_report: Any, run: ExecutionRunResult
                       ) -> dict[str, Any]:
        coverage = build_coverage(collection, catalog, checks)
        table_relation_summary = dict(table_report.summary)
        formal_metrics = formal_check_metrics(checks)
        fact_need_metrics = dict(
            table_relation_summary.get("main_note_fact_need_state_counts") or {}
        )
        usage_by_main_fact = {
            str(row.get("main_fact_id") or ""): dict(row)
            for row in table_report.main_note_usage_ledger
        }
        for gap in run.note_gaps:
            usage = usage_by_main_fact.get(str(gap.get("main_fact_id") or ""))
            apply_usage_gap_fields(gap, usage)
        unique_unresolved = (
            int(table_relation_summary.get("main_note_ambiguous_count") or 0)
            + int(table_relation_summary.get("main_note_missing_count") or 0)
        )
        note_link_gap_count = len(run.note_gaps)
        coverage["table_relations"] = table_relation_summary
        coverage["formal_check_metrics"] = formal_metrics
        coverage["fact_need_metrics"] = fact_need_metrics
        coverage["unique_note_need_unresolved_count"] = unique_unresolved
        coverage["main_fact_note_link_gap_count"] = note_link_gap_count
        coverage["note_link_gap_count"] = note_link_gap_count
        coverage["reconciliation_items"] = compact_rule_ledger(run.ledger)
        coverage["reconciliation_summary"] = dict(run.ledger_summary)
        coverage["relation_gap_count"] = len(run.relation_gaps)
        coverage["relation_gaps"] = run.relation_gaps[:20]
        return coverage

    def report_logs(self, run: ExecutionRunResult, coverage: dict[str, Any],
                    emitter: Any | None) -> None:
        self.log_reporter.report(run.checks, coverage, emitter)

    def build_diagnostics(self, collection: FactCollection, checks: list[Any],
                          run: ExecutionRunResult, table_report: Any,
                          stage: str) -> dict[str, Any]:
        table_relation_summary = dict(table_report.summary)
        formal_metrics = formal_check_metrics(checks)
        fact_need_metrics = dict(
            table_relation_summary.get("main_note_fact_need_state_counts") or {}
        )
        unique_unresolved = (
            int(table_relation_summary.get("main_note_ambiguous_count") or 0)
            + int(table_relation_summary.get("main_note_missing_count") or 0)
        )
        note_link_gap_count = len(run.note_gaps) if stage != "extraction" else 0
        compact_ledger = compact_rule_ledger(run.ledger)
        readiness = summarize_fact_readiness(collection.facts)
        return {
            "producer": "data_organizer",
            "version": self.organizer_version,
            "execution_profile": self.name,
            "stage": stage,
            "fact_count": len(collection.facts),
            **readiness,
            "fact_readiness": readiness,
            "pending_count": len(collection.pending),
            "check_count": len(checks),
            "numeric_check_count": sum(
                check.kind == "numeric_reconciliation" for check in checks
            ),
            "note_check_count": sum(
                check.kind == "note_reconciliation" for check in checks
            ),
            "note_link_check_count": sum(
                check.kind == "note_reconciliation"
                and check.category == "附注主表核对"
                for check in checks
            ),
            "note_internal_check_count": sum(
                check.category == "附注内部勾稽" for check in checks
            ),
            "movement_check_count": sum(
                check.kind == "reasonableness" for check in checks
            ),
            "candidate_decision_count": len(run.candidate_decisions),
            "relation_gap_count": (
                len(run.relation_gaps) if stage != "extraction" else 0
            ),
            "relation_gaps": (
                run.relation_gaps[:20] if stage != "extraction" else []
            ),
            "main_note_ambiguous_count": int(
                table_relation_summary.get("main_note_ambiguous_count") or 0
            ),
            "unique_note_need_unresolved_count": unique_unresolved,
            "main_fact_note_link_gap_count": note_link_gap_count,
            "main_fact_note_link_gaps": (
                run.note_gaps[:20] if stage != "extraction" else []
            ),
            "note_link_gap_count": note_link_gap_count,
            "note_link_gaps": (
                run.note_gaps[:20] if stage != "extraction" else []
            ),
            "rules": dict(self.rules_meta),
            "reconciliation_catalog": dict(self.catalog_meta),
            "rule_ledger_summary": dict(run.ledger_summary),
            "rule_ledger": [
                item for item in compact_ledger
                if item.get("execution_status") != "executed"
            ],
            "formal_check_metrics": formal_metrics,
            "fact_need_metrics": fact_need_metrics,
            "table_relations": table_report.to_dict(),
            "boundary": "FACT_ONLY; no PDF, OCR or extraction record was read",
        }


__all__ = ["LegacyExecutionStrategy"]
