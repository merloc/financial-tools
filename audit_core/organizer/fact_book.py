"""Index and resolve AmountFacts without consulting their numeric values."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from audit_core.facts import (
    AmountFact,
    CandidateDecision,
    FactCollection,
    Period,
    UNKNOWN,
)


def fact_statement(fact: AmountFact) -> str:
    return str(fact.evidence.get("statement_type") or "").strip() or "未识别表格"


def fact_context_gate(fact: AmountFact) -> str:
    """Return an R1 gate reason while preserving legacy facts without R1 fields."""
    evidence = fact.evidence
    if not any(key in evidence for key in ("context_kind", "context_path", "document_node_id")):
        return ""
    if str(evidence.get("context_kind") or "unknown") == "unknown":
        return "context_kind_unknown"
    if not list(evidence.get("context_path") or []):
        return "context_path_empty"
    if fact_statement(fact) in {"", "未识别表格"}:
        return "statement_type_unknown"
    if fact.period.kind == "unknown":
        return "period_unknown"
    if str(fact.scope or "unknown") == "unknown":
        return "scope_unknown"
    if not str(fact.currency or "") or not str(fact.unit or ""):
        return "currency_or_unit_missing"
    return ""


def period_sort_value(period: Period) -> str:
    if period.kind == "as_of" and period.as_of:
        return period.as_of
    if period.kind == "flow" and period.end_date:
        return period.end_date
    return ""


def period_label(period: Period) -> str:
    if period.kind == "as_of" and period.as_of:
        return period.as_of
    if period.kind == "flow" and period.end_date:
        return period.end_date[:4] + "年度"
    if period.kind == "flow" and period.start_date:
        return period.start_date[:4] + "年度"
    return "期间未知"


def period_key(period: Period) -> str:
    if period.kind == "as_of" and period.as_of:
        value = period.as_of
    elif period.kind == "flow" and period.end_date:
        value = f"{period.start_date or ''}~{period.end_date}"
    else:
        return "unknown"
    restatement = period.restatement if period.restatement != "unknown" else ""
    return f"{period.kind}:{value}:{restatement}" if restatement else f"{period.kind}:{value}"


@dataclass(frozen=True)
class FactKey:
    statement_type: str
    scope: str
    period: str
    currency: str
    unit: str
    concept_id: str


@dataclass(frozen=True)
class FactSelection:
    key: FactKey
    fact: AmountFact | None
    candidates: tuple[AmountFact, ...]
    reason_code: str
    decisions: tuple[CandidateDecision, ...]


class FactBook:
    """Deterministic semantic index over a frozen fact collection.

    Candidate ambiguity is explicit.  The resolver never compares candidate
    values and never chooses the value closest to a target or disclosed amount.
    """

    def __init__(self, collection: FactCollection, *, enforce_context_gate: bool = True):
        self.collection = collection
        eligible: list[AmountFact] = []
        blocked: list[tuple[AmountFact, str]] = []
        for fact in collection.facts:
            reason = fact_context_gate(fact) if enforce_context_gate else ""
            if reason:
                blocked.append((fact, reason))
            else:
                eligible.append(fact)
        self._facts = tuple(eligible)
        self._blocked_facts = tuple(blocked)
        self._by_statement: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_scope: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_period: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_concept: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_note_reference: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_key: dict[FactKey, list[AmountFact]] = defaultdict(list)
        self._by_id: dict[str, AmountFact] = {}
        for fact in self._facts:
            statement = fact_statement(fact)
            key = self.key_for(fact)
            self._by_statement[statement].append(fact)
            self._by_scope[str(fact.scope or "unknown")].append(fact)
            self._by_period[period_key(fact.period)].append(fact)
            self._by_concept[str(fact.concept_id or "unknown")].append(fact)
            note_reference = str(fact.evidence.get("note_reference") or "").strip()
            if note_reference:
                self._by_note_reference[note_reference].append(fact)
            self._by_key[key].append(fact)
            self._by_id[fact.id] = fact

    @staticmethod
    def key_for(fact: AmountFact) -> FactKey:
        return FactKey(
            statement_type=fact_statement(fact),
            scope=str(fact.scope or "unknown"),
            period=period_key(fact.period),
            currency=str(fact.currency or ""),
            unit=str(fact.unit or ""),
            concept_id=str(fact.concept_id or "unknown"),
        )

    @property
    def facts(self) -> tuple[AmountFact, ...]:
        return self._facts

    @property
    def blocked_facts(self) -> tuple[tuple[AmountFact, str], ...]:
        return self._blocked_facts

    @property
    def by_statement(self) -> dict[str, tuple[AmountFact, ...]]:
        return {key: tuple(value) for key, value in self._by_statement.items()}

    @property
    def by_scope(self) -> dict[str, tuple[AmountFact, ...]]:
        return {key: tuple(value) for key, value in self._by_scope.items()}

    @property
    def by_period(self) -> dict[str, tuple[AmountFact, ...]]:
        return {key: tuple(value) for key, value in self._by_period.items()}

    @property
    def by_concept(self) -> dict[str, tuple[AmountFact, ...]]:
        return {key: tuple(value) for key, value in self._by_concept.items()}

    @property
    def by_note_reference(self) -> dict[str, tuple[AmountFact, ...]]:
        return {key: tuple(value) for key, value in self._by_note_reference.items()}

    def keys(self) -> tuple[FactKey, ...]:
        return tuple(self._by_key)

    def get(self, fact_id: str) -> AmountFact | None:
        return self._by_id.get(fact_id)

    def candidates(self, key: FactKey) -> tuple[AmountFact, ...]:
        return tuple(self._by_key.get(key, ()))

    def unique(self, key: FactKey, *, source_table_id: str | None = None,
               note_reference: str | None = None, page: int | None = None,
               min_confidence: float | None = None,
               measure_role: str | None = None) -> FactSelection:
        candidates = list(self._by_key.get(key, ()))
        filters = {
            "source_table_id": source_table_id,
            "note_reference": note_reference,
            "page": page,
            "min_confidence": min_confidence,
            "measure_role": measure_role,
        }
        if source_table_id is not None:
            candidates = [fact for fact in candidates
                          if str(fact.evidence.get("table_id") or "") == source_table_id]
        if note_reference is not None:
            candidates = [fact for fact in candidates
                          if str(fact.evidence.get("note_reference") or "") == note_reference]
        if page is not None:
            candidates = [fact for fact in candidates if fact.page == page]
        if min_confidence is not None:
            candidates = [fact for fact in candidates if fact.confidence >= min_confidence]
        if measure_role is not None:
            candidates = [fact for fact in candidates if fact.measure_role == measure_role]
        if not candidates:
            return FactSelection(key, None, (), "NOT_FOUND_AMOUNT", ())
        if len(candidates) > 1:
            decisions = tuple(self._ambiguous_decision(fact, key, filters) for fact in candidates)
            return FactSelection(key, None, tuple(candidates), "MULTIPLE_AMOUNT_CANDIDATES", decisions)
        fact = candidates[0]
        decision = self._selected_decision(fact, key, filters)
        return FactSelection(key, fact, (fact,), "CONFIRMED", (decision,))

    @staticmethod
    def _constraint_values(fact: AmountFact, key: FactKey,
                           filters: dict[str, object]) -> dict[str, str]:
        constraints = {
            "statement_type": "MATCH" if fact_statement(fact) == key.statement_type else "CONFLICT",
            "scope": "MATCH" if str(fact.scope or "unknown") == key.scope else "CONFLICT",
            "period": "MATCH" if period_key(fact.period) == key.period else "CONFLICT",
            "currency": "MATCH" if str(fact.currency or "") == key.currency else "CONFLICT",
            "unit": "MATCH" if str(fact.unit or "") == key.unit else "CONFLICT",
            "concept": "MATCH" if str(fact.concept_id or "unknown") == key.concept_id else "CONFLICT",
        }
        if filters.get("source_table_id") is not None:
            constraints["source_table"] = ("MATCH" if str(fact.evidence.get("table_id") or "") == filters["source_table_id"]
                                           else "CONFLICT")
        if filters.get("note_reference") is not None:
            constraints["note_reference"] = ("MATCH" if str(fact.evidence.get("note_reference") or "") == filters["note_reference"]
                                             else "CONFLICT")
        if filters.get("page") is not None:
            constraints["page"] = "MATCH" if fact.page == filters["page"] else "CONFLICT"
        if filters.get("min_confidence") is not None:
            constraints["confidence"] = ("MATCH" if fact.confidence >= float(filters["min_confidence"])
                                          else "CONFLICT")
        if filters.get("measure_role") is not None:
            constraints["measure_role"] = ("MATCH" if fact.measure_role == filters["measure_role"]
                                           else "CONFLICT")
        return constraints

    @classmethod
    def _selected_decision(cls, fact: AmountFact, key: FactKey,
                           filters: dict[str, object]) -> CandidateDecision:
        constraints = cls._constraint_values(fact, key, filters)
        reasons = tuple(f"{name}:{state}" for name, state in constraints.items() if state != "MATCH")
        return CandidateDecision(fact.id, constraints, reasons, True)

    @classmethod
    def _ambiguous_decision(cls, fact: AmountFact, key: FactKey,
                            filters: dict[str, object]) -> CandidateDecision:
        constraints = cls._constraint_values(fact, key, filters)
        reasons = ["MULTIPLE_AMOUNT_CANDIDATES"]
        if not str(fact.evidence.get("table_id") or ""):
            reasons.append("source_table_unbound")
        if filters.get("source_table_id") is None:
            reasons.append("source_table_not_constrained")
        if filters.get("note_reference") is None:
            reasons.append("note_reference_not_constrained")
        return CandidateDecision(fact.id, constraints, tuple(reasons), False)

    def years_for(self, *, statement_type: str | None = None,
                  scope: str | None = None, concept_id: str | None = None) -> list[str]:
        years: set[str] = set()
        for fact in self._facts:
            if statement_type is not None and fact_statement(fact) != statement_type:
                continue
            if scope is not None and fact.scope != scope:
                continue
            if concept_id is not None and fact.concept_id != concept_id:
                continue
            value = period_sort_value(fact.period)
            if value:
                years.add(value[:4])
        return sorted(years)


def selections_to_decisions(selections: Iterable[FactSelection]) -> list[CandidateDecision]:
    return [decision for selection in selections for decision in selection.decisions]

