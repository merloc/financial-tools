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
from .verification.models import ExecutionRunResult
from .verification.strategy import build_execution_strategy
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
    reference_not_applicable = conclusions.get("不适用", 0)
    source_not_disclosed = conclusions.get("源文未披露", 0)
    generated = len(checks)
    executed = passed + failed
    not_verifiable = conclusions.get("无法核对", 0)
    if generated == 0:
        status = "invalid"
    elif executed + reference_not_applicable + source_not_disclosed == 0:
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
        "not_verifiable": not_verifiable,
        "not_applicable": 0,
        "reference_not_applicable": reference_not_applicable,
        "source_not_disclosed": source_not_disclosed,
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
                 gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
                 execution_strategy: Any | None = None):
        self.terminology = terminology
        self.gap_taxonomy_policy = gap_taxonomy_policy
        self.execution_strategy = execution_strategy or build_execution_strategy(
            "legacy",
            rules_path=rules_path,
            movement_threshold=movement_threshold,
            gap_taxonomy_policy=gap_taxonomy_policy,
            organizer_version=self.version,
        )
        self.rule_items = list(getattr(self.execution_strategy, "rule_items", []))
        self.reconciliation_catalog_meta = dict(
            getattr(self.execution_strategy, "catalog_meta", {})
        )
        self.rules = list(getattr(self.execution_strategy, "rules", []))
        self.rules_meta = dict(
            getattr(self.execution_strategy, "rules_meta", {})
        )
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
        if stage != "extraction":
            run = self.execution_strategy.execute(
                book, source_id=source_id, source_name=source_name,
            )
        else:
            run = ExecutionRunResult(
                metadata={
                    "execution_profile": self.execution_strategy.name,
                },
            )
        checks = list(run.checks)
        candidate_decisions = list(run.candidate_decisions)
        catalog = build_catalog(collection.facts, checks=checks)
        table_relations = self.execution_strategy.table_relations(
            book, checks=checks, source_id=source_id, source_name=source_name,
            evaluation=run.evaluation,
        )
        coverage = self.execution_strategy.build_coverage(
            collection, catalog, checks, table_relations, run,
        )
        self.execution_strategy.report_logs(run, coverage, emitter)
        reviews = _review_list(ProcessingContext(
            task_id=task_id,
            source=source,
            previous_reviews=previous_reviews,
        ), checks)
        organizer_diagnostics = self.execution_strategy.build_diagnostics(
            collection, checks, run, table_relations, stage,
        )
        final_diagnostics = dict(diagnostics if diagnostics is not None else collection.diagnostics)
        final_diagnostics["organizer"] = organizer_diagnostics
        final_metadata = {
            "stage": stage,
            "producer": "data_organizer",
            "organizer_version": self.version,
            **dict(run.metadata),
            **dict(metadata or {}),
            "execution_profile": self.execution_strategy.name,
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
        envelope._full_rule_ledger = list(run.ledger)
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

