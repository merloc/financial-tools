"""Fact-only DataOrganizer implementing the shared ResultProducer boundary."""
from __future__ import annotations

from decimal import Decimal
from collections import Counter
from typing import Any, Iterable

from audit_core.contracts.results import (
    CheckResult,
    ProcessingContext,
    ResultProducer,
    ReviewDecision,
    UnifiedResultEnvelope,
)
from audit_core.facts import AmountFact, CandidateDecision, FactCollection

from .catalog import build_catalog
from .coverage import build_coverage
from .fact_book import FactBook
from .gap_taxonomy import GapTaxonomyPolicy
from .gap_taxonomy_config import load_gap_taxonomy_policy
from .relation_ledger_builder import apply_usage_gap_fields
from .relations import load_relation_rules
from .table_relations import evaluate_table_relations
from .rules import (
    RuleExecutor,
    build_rule_ledger,
    compact_rule_ledger,
    executable_rules_from_catalog,
    load_reconciliation_items,
    summarize_rule_ledger,
    validate_executable_rules,
)


def _formal_check_metrics(checks: list[Any]) -> dict[str, Any]:
    conclusions = Counter(
        str(
            getattr(check, "effective_conclusion", "")
            or getattr(check, "conclusion", "")
            or "未判定"
        )
        for check in checks
    )
    passed = conclusions.get("一致", 0)
    failed = conclusions.get("不一致", 0)
    generated = len(checks)
    executed = passed + failed
    if generated == 0:
        status = "invalid"
    elif executed == 0:
        status = "incomplete"
    else:
        status = "ok"
    return {
        "contract_version": "R6.1.3-1",
        "generated": generated,
        "eligible": generated,
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "not_verifiable": generated - executed,
        "not_applicable": 0,
        "status": status,
        "conclusion_counts": dict(conclusions.most_common()),
    }
from observability.contracts import LogEmitter, emit_safely

ORGANIZER_VERSION = "data-organizer-phase1"


def _source_ref(source: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(source.get("id") or ""),
        "name": str(source.get("name") or ""),
        "company": str(source.get("company") or ""),
        "year": str(source.get("year") or ""),
        "status": str(source.get("status") or ""),
        "sha256": str(source.get("sha256") or (source.get("diagnostics") or {}).get("input", {}).get("sha256") or ""),
        "pages": source.get("pages"),
        "stored": source.get("stored"),
        "error": source.get("error", ""),
        "analysis_warning": source.get("analysis_warning", ""),
    }


def _dedupe_decisions(decisions: Iterable[CandidateDecision]) -> list[dict[str, Any]]:
    unique: dict[tuple[str, tuple[str, ...], bool], CandidateDecision] = {}
    for decision in decisions:
        marker = (decision.fact_id, tuple(decision.reasons), decision.selected)
        unique.setdefault(marker, decision)
    return [unique[key].to_dict() for key in sorted(unique)]


def _review_list(context: ProcessingContext, checks: list[CheckResult]) -> list[ReviewDecision]:
    reviews: dict[str, ReviewDecision] = {}
    for item in context.previous_reviews:
        review = item if isinstance(item, ReviewDecision) else ReviewDecision.from_dict(item)
        reviews[review.result_key] = review
    for item in context.source.get("review_decisions") or []:
        if isinstance(item, dict):
            review = ReviewDecision.from_dict(item)
            reviews[review.result_key] = review
    for check in checks:
        review = reviews.get(check.key)
        if review is not None:
            check.review = review
    return list(reviews.values())


class DataOrganizer:
    """Organize extracted facts into reports, checks, notes and coverage."""

    version = ORGANIZER_VERSION

    def __init__(self, terminology: Any = None, *, rules_path: str | None = None,
                 movement_threshold: Decimal = Decimal("1"),
                 gap_taxonomy_policy: GapTaxonomyPolicy | None = None):
        self.terminology = terminology
        self.gap_taxonomy_policy = (
            gap_taxonomy_policy or load_gap_taxonomy_policy()
        )
        self.rule_items, self.reconciliation_catalog_meta = load_reconciliation_items()
        if rules_path:
            self.rules, self.rules_meta = load_relation_rules(rules_path)
            legacy_owners = dict(
                self.reconciliation_catalog_meta.get("legacy_rule_owners") or {}
            )
            for rule in self.rules:
                rule_id = str(rule.get("id") or "")
                if rule_id not in legacy_owners:
                    raise ValueError(f"通用关系规则缺少范表编号映射：{rule_id}")
                rule["reference_id"] = legacy_owners[rule_id]
        else:
            self.rules = executable_rules_from_catalog(self.rule_items)
            self.rules_meta = {
                "path": self.reconciliation_catalog_meta["path"],
                "sha256": self.reconciliation_catalog_meta["sha256"],
                "rules_version": self.reconciliation_catalog_meta["catalog_version"],
                "count": len(self.rules),
            }
        validate_executable_rules(self.rule_items, self.rules)
        self.movement_threshold = movement_threshold

    def run(self, collection: FactCollection, *, task_id: str, source: dict[str, Any],
            stage: str = "reconciliation", diagnostics: dict[str, Any] | None = None,
            metadata: dict[str, Any] | None = None,
            previous_reviews: Iterable[ReviewDecision | dict[str, Any]] = (),
            emitter: LogEmitter | None = None) -> UnifiedResultEnvelope:
        if not isinstance(collection, FactCollection):
            collection = FactCollection.from_dict(dict(collection or {}))
        book = FactBook(collection)
        source_id = str(source.get("id") or "")
        source_name = str(source.get("name") or "")
        checks: list[CheckResult] = []
        candidate_decisions: list[Any] = []
        rule_ledger: list[dict[str, Any]] = []
        rule_ledger_summary: dict[str, Any] = {}
        if stage != "extraction":
            execution = RuleExecutor(
                self.rules, movement_threshold=self.movement_threshold,
            ).execute(book, source_id=source_id, source_name=source_name)
            checks = execution.checks
            candidate_decisions = execution.candidate_decisions
            relation_gaps = [
                dict(outcome.gap) for outcome in execution.outcomes
                if outcome.family == "main_statement" and outcome.gap is not None
            ]
            note_gaps = [
                dict(outcome.gap) for outcome in execution.outcomes
                if outcome.family == "note_crosscheck" and outcome.gap is not None
            ]
            rule_ledger = build_rule_ledger(
                self.rule_items, execution.outcomes,
            )
            rule_ledger_summary = summarize_rule_ledger(rule_ledger)
        else:
            relation_gaps = []
            note_gaps = []
        catalog = build_catalog(collection.facts, checks=checks)
        coverage = build_coverage(collection, catalog, checks)
        table_relations = evaluate_table_relations(
            book, source_id=source_id, source_name=source_name,
            relation_checks=checks,
            gap_taxonomy_policy=self.gap_taxonomy_policy,
        )
        table_relation_summary = dict(table_relations.summary)
        formal_check_metrics = _formal_check_metrics(checks)
        fact_need_metrics = dict(
            table_relation_summary.get("main_note_fact_need_state_counts") or {}
        )
        usage_by_main_fact = {
            str(row.get("main_fact_id") or ""): dict(row)
            for row in table_relations.main_note_usage_ledger
        }
        for gap in note_gaps:
            usage = usage_by_main_fact.get(str(gap.get("main_fact_id") or ""))
            apply_usage_gap_fields(gap, usage)
        coverage["table_relations"] = dict(table_relation_summary)
        coverage["formal_check_metrics"] = dict(formal_check_metrics)
        coverage["fact_need_metrics"] = dict(fact_need_metrics)
        unique_note_need_unresolved_count = (
            int(table_relation_summary.get("main_note_ambiguous_count") or 0)
            + int(table_relation_summary.get("main_note_missing_count") or 0)
        )
        main_fact_note_link_gap_count = (
            len(note_gaps) if stage != "extraction" else 0
        )
        coverage["unique_note_need_unresolved_count"] = (
            unique_note_need_unresolved_count
        )
        coverage["main_fact_note_link_gap_count"] = main_fact_note_link_gap_count
        coverage["note_link_gap_count"] = main_fact_note_link_gap_count
        compact_ledger = compact_rule_ledger(rule_ledger)
        coverage["reconciliation_items"] = compact_ledger
        coverage["reconciliation_summary"] = rule_ledger_summary
        for group, count in Counter(check.kind or "unknown" for check in checks).items():
            emit_safely(emitter, "analysis.check_group_completed",
                        data={"group": group, "count": count})
        emit_safely(emitter, "analysis.coverage_computed", data={
            "coverage_status": str(coverage.get("status") or ""),
            "fact_count": len(collection.facts), "check_count": len(checks)})
        coverage["relation_gap_count"] = len(relation_gaps) if stage != "extraction" else 0
        coverage["relation_gaps"] = relation_gaps[:20] if stage != "extraction" else []
        reviews = _review_list(ProcessingContext(
            task_id=task_id,
            source=source,
            previous_reviews=previous_reviews,
        ), checks)
        organizer_diagnostics = {
            "producer": "data_organizer",
            "version": self.version,
            "stage": stage,
            "fact_count": len(collection.facts),
            "pending_count": len(collection.pending),
            "check_count": len(checks),
            "numeric_check_count": sum(check.kind == "numeric_reconciliation" for check in checks),
            "note_check_count": sum(check.kind == "note_reconciliation" for check in checks),
            "note_link_check_count": sum(
                check.kind == "note_reconciliation" and check.category == "附注主表核对"
                for check in checks
            ),
            "note_internal_check_count": sum(
                check.category == "附注内部勾稽" for check in checks
            ),
            "movement_check_count": sum(check.kind == "reasonableness" for check in checks),
            "candidate_decision_count": len(candidate_decisions),
            "relation_gap_count": len(relation_gaps) if stage != "extraction" else 0,
            "relation_gaps": relation_gaps[:20] if stage != "extraction" else [],
            "main_note_ambiguous_count": int(
                table_relation_summary.get("main_note_ambiguous_count") or 0
            ),
            "unique_note_need_unresolved_count": unique_note_need_unresolved_count,
            "main_fact_note_link_gap_count": main_fact_note_link_gap_count,
            "main_fact_note_link_gaps": (
                note_gaps[:20] if stage != "extraction" else []
            ),
            "note_link_gap_count": main_fact_note_link_gap_count,
            "note_link_gaps": note_gaps[:20] if stage != "extraction" else [],
            "rules": self.rules_meta,
            "reconciliation_catalog": self.reconciliation_catalog_meta,
            "rule_ledger_summary": rule_ledger_summary,
            "rule_ledger": [
                item for item in compact_ledger
                if item.get("execution_status") != "executed"
            ],
            "formal_check_metrics": formal_check_metrics,
            "fact_need_metrics": fact_need_metrics,
            "table_relations": table_relations.to_dict(),
            "boundary": "FACT_ONLY; no PDF, OCR or extraction record was read",
        }
        final_diagnostics = dict(diagnostics if diagnostics is not None else collection.diagnostics)
        final_diagnostics["organizer"] = organizer_diagnostics
        final_metadata = {
            "stage": stage,
            "producer": "data_organizer",
            "organizer_version": self.version,
            "rules_version": self.rules_meta.get("rules_version", ""),
            "reconciliation_catalog_version": self.reconciliation_catalog_meta.get(
                "catalog_version", ""
            ),
            **dict(metadata or {}),
        }
        envelope = UnifiedResultEnvelope(
            source=_source_ref(source),
            catalog=catalog,
            facts=[fact.to_dict() for fact in collection.facts],
            checks=checks,
            coverage=coverage,
            diagnostics=final_diagnostics,
            reviews=reviews,
            candidate_decisions=_dedupe_decisions(candidate_decisions),
            metadata=final_metadata,
        )
        envelope._full_rule_ledger = rule_ledger
        return envelope

    def produce(self, context: ProcessingContext, emitter: LogEmitter | None = None) -> UnifiedResultEnvelope:
        collection = context.fact_collection
        if collection is None:
            collection = FactCollection(facts=context.facts,
                                        diagnostics=context.diagnostics)
        return self.run(
            collection,
            task_id=context.task_id,
            source=context.source,
            stage=context.stage,
            diagnostics=context.diagnostics,
            metadata=context.metadata,
            previous_reviews=context.previous_reviews,
            emitter=emitter,
        )


__all__ = ["DataOrganizer", "ORGANIZER_VERSION", "ResultProducer"]

