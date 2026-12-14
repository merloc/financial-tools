"""Single execution gateway for all reconciliation rule families."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable

from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.movement import evaluate_movements
from audit_core.organizer.notes import evaluate_note_internal, evaluate_notes
from audit_core.organizer.relations import evaluate_relations
from audit_core.organizer.verification.policy import (
    VerificationPolicy,
    load_verification_policy,
)

from .models import RuleOutcome


@dataclass
class RuleRunResult:
    outcomes: list[RuleOutcome] = field(default_factory=list)
    candidate_decisions: list[Any] = field(default_factory=list)

    @property
    def checks(self) -> list[Any]:
        return [outcome.check for outcome in self.outcomes if outcome.check is not None]

    @property
    def gaps(self) -> list[dict[str, Any]]:
        return [dict(outcome.gap) for outcome in self.outcomes if outcome.gap is not None]

    @property
    def tracked_outcomes(self) -> list[RuleOutcome]:
        return [outcome for outcome in self.outcomes if outcome.tracked]


class RuleExecutor:
    def __init__(
        self,
        relation_rules: Iterable[dict[str, Any]],
        *,
        movement_threshold: Decimal = Decimal("1"),
        verification_policy: VerificationPolicy | None = None,
    ):
        self.relation_rules = list(relation_rules)
        self.movement_threshold = movement_threshold
        self.verification_policy = verification_policy or load_verification_policy()

    def execute(self, book: FactBook, *, source_id: str, source_name: str) -> RuleRunResult:
        outcomes: list[RuleOutcome] = []
        relation_checks, relation_decisions, relation_gaps = evaluate_relations(
            book, self.relation_rules, source_id=source_id, source_name=source_name,
        )
        for check in relation_checks:
            reference_id = str(check.metadata.get("reference_id") or "")
            outcomes.append(RuleOutcome(
                reference_id=reference_id,
                rule_id=str(check.metadata.get("rule_id") or ""),
                family="main_statement",
                applicability_status="applicable",
                execution_status="executed",
                evidence_status="complete",
                roles=[{
                    "role": str(item.get("role") or ""),
                    "status": "bound",
                    "fact_id": str(item.get("fact_id") or ""),
                } for item in check.evidence if item.get("fact_id")],
                check=check,
                tracked=bool(reference_id),
            ))
        for gap in relation_gaps:
            reference_id = str(gap.get("reference_id") or "")
            outcomes.append(RuleOutcome(
                reference_id=reference_id,
                rule_id=str(gap.get("rule_id") or ""),
                family="main_statement",
                applicability_status="applicable",
                execution_status="data_missing",
                evidence_status="missing",
                gap=gap,
                missing_reasons=list(gap.get("reasons") or ()),
                tracked=bool(reference_id),
            ))

        note_checks, note_decisions, note_gaps = evaluate_notes(
            book,
            source_id=source_id,
            source_name=source_name,
            include_unresolved=self.verification_policy.emit_unresolved_checks,
            retain_unresolved_gaps=self.verification_policy.retain_unresolved_gaps,
            allow_inline_note_markers=(
                self.verification_policy.allow_inline_note_markers
            ),
        )
        outcomes.extend(self._dynamic_checks(note_checks, "note_crosscheck"))
        for gap in note_gaps:
            outcomes.append(RuleOutcome(
                reference_id="",
                rule_id=str(gap.get("kind") or "note_link"),
                family="note_crosscheck",
                applicability_status="applicable",
                execution_status="data_missing",
                evidence_status="missing",
                gap=gap,
                missing_reasons=[str(gap.get("reason") or gap.get("kind") or "note_gap")],
                tracked=False,
            ))

        note_internal_checks, note_internal_decisions = evaluate_note_internal(
            book, source_id=source_id, source_name=source_name,
        )
        outcomes.extend(self._dynamic_checks(note_internal_checks, "note_internal"))

        movement_checks, movement_decisions = evaluate_movements(
            book, source_id=source_id, source_name=source_name,
            threshold=self.movement_threshold,
        )
        outcomes.extend(self._dynamic_checks(movement_checks, "movement"))

        decisions = [
            *relation_decisions,
            *note_decisions, *note_internal_decisions, *movement_decisions,
        ]
        return RuleRunResult(outcomes, decisions)

    @staticmethod
    def _dynamic_checks(checks: Iterable[Any], family: str) -> list[RuleOutcome]:
        return [RuleOutcome(
            reference_id=str(getattr(check, "metadata", {}).get("reference_id") or ""),
            rule_id=str(getattr(check, "display_id", "") or getattr(check, "key", "")),
            family=family,
            applicability_status="applicable",
            execution_status="executed",
            evidence_status="complete",
            roles=[{
                "role": str(item.get("role") or ""),
                "status": "bound",
                "fact_id": str(item.get("fact_id") or ""),
            } for item in getattr(check, "evidence", []) if item.get("fact_id")],
            check=check,
            tracked=bool(getattr(check, "metadata", {}).get("reference_id")),
        ) for check in checks]


__all__ = ["RuleExecutor", "RuleRunResult"]
