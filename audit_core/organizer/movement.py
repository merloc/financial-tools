"""Year-over-year reasonableness checks over unique AmountFacts only."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from audit_core.contracts.results import CheckResult, REASONABLENESS
from audit_core.facts import MAIN_STATEMENTS, AmountFact, fact_is_rule_ready

from .fact_book import FactBook, FactKey, period_label, period_sort_value
from .relations import _decimal, _fact_evidence, _result_key

MOVEMENT_THRESHOLD = Decimal("1")


def _movement_check(current: AmountFact, prior: AmountFact, *,
                    source_id: str, source_name: str, threshold: Decimal) -> CheckResult | None:
    current_value = current.value
    prior_value = prior.value
    difference = current_value - prior_value
    if prior_value == 0:
        if current_value == 0:
            rate = Decimal(0)
        else:
            rate = None
    else:
        rate = difference / abs(prior_value)
    if rate is not None and abs(rate) <= threshold:
        return None
    statement = str(current.evidence.get("statement_type") or "")
    label = str(current.evidence.get("raw_label") or current.concept_id)
    current_period = period_label(current.period)
    prior_period = period_label(prior.period)
    display_id = (f"GEN-MOVE-{current.concept_id}-{current.scope}-"
                 f"{current_period}-{current.currency}-{current.unit}")
    key = _result_key(source_id, display_id)
    confidence = min(current.confidence, prior.confidence)
    return CheckResult(
        key=key,
        kind=REASONABLENESS,
        source_id=source_id,
        source_name=source_name,
        category=statement,
        scope=f"{current.scope or 'unknown'} {current_period}",
        period=current_period,
        title=label,
        description=f"{label}同比变动超过 100%",
        formula="(本期 - 上期) / |上期|",
        calculated=_decimal(rate) if rate is not None else "上期为零",
        disclosed=_decimal(current_value),
        difference=_decimal(difference),
        conclusion="待人工复核",
        severity="—",
        confidence=confidence,
        evidence=[
            _fact_evidence(current, role="current", statement=statement),
            _fact_evidence(prior, role="prior", statement=statement),
        ],
        section="reasonableness",
        currency=current.currency,
        unit=current.unit,
        resolution_status="CONFIRMED",
        display_id=display_id,
        metadata={
            "threshold": _decimal(threshold),
            "current_fact_id": current.id,
            "prior_fact_id": prior.id,
            "current_period": current_period,
            "prior_period": prior_period,
            "evidence_fact_ids": [current.id, prior.id],
        },
    )


def evaluate_movements(book: FactBook, *, source_id: str, source_name: str,
                       threshold: Decimal = MOVEMENT_THRESHOLD
                       ) -> tuple[list[CheckResult], list[Any]]:
    checks: list[CheckResult] = []
    candidate_decisions = []
    groups: dict[tuple[str, str, str, str, str], dict[str, FactKey]] = defaultdict(dict)
    sort_values: dict[str, str] = {}
    for fact in book.facts:
        if not fact_is_rule_ready(fact):
            continue
        statement = str(fact.evidence.get("statement_type") or "")
        if statement not in MAIN_STATEMENTS:
            continue
        period_value = period_sort_value(fact.period)
        if not period_value:
            continue
        key = book.key_for(fact)
        group_key = (statement, str(fact.scope or "unknown"), str(fact.concept_id or "unknown"),
                     str(fact.currency or ""), str(fact.unit or ""))
        groups[group_key][key.period] = key
        sort_values[key.period] = period_value
    for (statement, scope, concept, currency, unit), periods in sorted(groups.items()):
        ordered = sorted(periods.values(),
                         key=lambda key: (sort_values.get(key.period, ""), key.period))
        for prior_key, current_key in zip(ordered, ordered[1:]):
            prior = book.unique(prior_key, rule_ready_only=True)
            current = book.unique(current_key, rule_ready_only=True)
            candidate_decisions.extend(list(prior.decisions) + list(current.decisions))
            if prior.fact is None or current.fact is None:
                continue
            check = _movement_check(current.fact, prior.fact,
                                    source_id=source_id, source_name=source_name,
                                    threshold=threshold)
            if check is not None:
                checks.append(check)
    return checks, candidate_decisions

