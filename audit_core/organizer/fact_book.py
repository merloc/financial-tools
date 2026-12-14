"""Index and resolve AmountFacts without consulting their numeric values."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from audit_core.facts import (
    AmountFact,
    CandidateDecision,
    FactCollection,
    Period,
    UNKNOWN,
    fact_is_rule_ready,
    fact_readiness,
)
from audit_core.note_refs import parse_reference


def fact_statement(fact: AmountFact) -> str:
    return str(fact.evidence.get("statement_type") or "").strip() or "未识别表格"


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


def normalize_raw_label(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"\s+", "", text)
    return text.strip(":：-—_")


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

    def __init__(self, collection: FactCollection):
        self.collection = collection
        self._facts = tuple(collection.facts)
        self._by_statement: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_scope: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_period: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_concept: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_note_reference: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_table_id: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_structure: dict[tuple[str, int, int], list[AmountFact]] = defaultdict(list)
        self._by_raw_label: dict[str, list[AmountFact]] = defaultdict(list)
        self._by_table_and_column: dict[tuple[str, int], list[AmountFact]] = defaultdict(list)
        self._by_table_and_row: dict[tuple[str, int], list[AmountFact]] = defaultdict(list)
        self._by_key: dict[FactKey, list[AmountFact]] = defaultdict(list)
        self._by_id: dict[str, AmountFact] = {}
        for fact in self._facts:
            statement = fact_statement(fact)
            key = self.key_for(fact)
            evidence = dict(fact.evidence or {})
            table_id = str(evidence.get("table_id") or "").strip()
            row_index = self._int_or_none(evidence.get("row_index"))
            column_index = self._int_or_none(evidence.get("column_index"))
            raw_label = normalize_raw_label(evidence.get("raw_label"))
            self._by_statement[statement].append(fact)
            self._by_scope[str(fact.scope or "unknown")].append(fact)
            self._by_period[period_key(fact.period)].append(fact)
            self._by_concept[str(fact.concept_id or "unknown")].append(fact)
            note_reference = str(evidence.get("note_reference") or "").strip()
            if note_reference:
                self._by_note_reference[note_reference].append(fact)
            if table_id:
                self._by_table_id[table_id].append(fact)
                if column_index is not None:
                    self._by_table_and_column[(table_id, column_index)].append(fact)
                if row_index is not None:
                    self._by_table_and_row[(table_id, row_index)].append(fact)
            if table_id and row_index is not None and column_index is not None:
                self._by_structure[(table_id, column_index, row_index)].append(fact)
            if raw_label:
                self._by_raw_label[raw_label].append(fact)
            self._by_key[key].append(fact)
            self._by_id[fact.id] = fact

    @staticmethod
    def _int_or_none(value: object) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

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

    @property
    def by_table_id(self) -> dict[str, tuple[AmountFact, ...]]:
        return {key: tuple(value) for key, value in self._by_table_id.items()}

    @property
    def by_structure(self) -> dict[tuple[str, int, int], tuple[AmountFact, ...]]:
        return {key: tuple(value) for key, value in self._by_structure.items()}

    @property
    def by_raw_label(self) -> dict[str, tuple[AmountFact, ...]]:
        return {key: tuple(value) for key, value in self._by_raw_label.items()}

    @property
    def by_table_and_column(self) -> dict[tuple[str, int], tuple[AmountFact, ...]]:
        return {
            key: tuple(value) for key, value in self._by_table_and_column.items()
        }

    @property
    def by_table_and_row(self) -> dict[tuple[str, int], tuple[AmountFact, ...]]:
        return {
            key: tuple(value) for key, value in self._by_table_and_row.items()
        }

    def keys(self) -> tuple[FactKey, ...]:
        return tuple(self._by_key)

    def get(self, fact_id: str) -> AmountFact | None:
        return self._by_id.get(fact_id)

    def candidates(self, key: FactKey) -> tuple[AmountFact, ...]:
        return tuple(self._by_key.get(key, ()))

    def facts_in_table(self, table_id: str) -> tuple[AmountFact, ...]:
        return tuple(self._by_table_id.get(str(table_id or ""), ()))

    def facts_in_column(
        self, table_id: str, column_index: int,
    ) -> tuple[AmountFact, ...]:
        facts = self._by_table_and_column.get(
            (str(table_id or ""), int(column_index)), (),
        )
        return tuple(sorted(facts, key=self._structure_sort_key))

    def facts_in_row(
        self, table_id: str, row_index: int,
    ) -> tuple[AmountFact, ...]:
        facts = self._by_table_and_row.get(
            (str(table_id or ""), int(row_index)), (),
        )
        return tuple(sorted(facts, key=self._structure_sort_key))

    def facts_at_structure(
        self, table_id: str, column_index: int, row_index: int,
    ) -> tuple[AmountFact, ...]:
        return tuple(self._by_structure.get(
            (str(table_id or ""), int(column_index), int(row_index)), (),
        ))

    def structure_ready_facts(self) -> tuple[AmountFact, ...]:
        return tuple(
            fact for fact in self._facts
            if fact_readiness(fact).structure_ready
        )

    def semantic_ready_facts(self) -> tuple[AmountFact, ...]:
        return tuple(
            fact for fact in self._facts
            if fact_readiness(fact).semantic_ready
        )

    def rule_ready_facts(self) -> tuple[AmountFact, ...]:
        return tuple(fact for fact in self._facts if fact_is_rule_ready(fact))

    @staticmethod
    def _structure_sort_key(fact: AmountFact) -> tuple[int, int, str]:
        evidence = dict(fact.evidence or {})
        row = FactBook._int_or_none(evidence.get("row_index"))
        column = FactBook._int_or_none(evidence.get("column_index"))
        return (
            row if row is not None else 10**9,
            column if column is not None else -1,
            fact.id,
        )

    def unique(self, key: FactKey, *, source_table_id: str | None = None,
               note_reference: str | None = None,
               note_child_reference: str | None = None,
               page: int | None = None,
               min_confidence: float | None = None,
               measure_role: str | None = None,
               rule_ready_only: bool = False,
               structure_ready_only: bool = False) -> FactSelection:
        candidates = list(self._by_key.get(key, ()))
        if rule_ready_only:
            candidates = [fact for fact in candidates if fact_is_rule_ready(fact)]
        if structure_ready_only:
            candidates = [
                fact for fact in candidates
                if fact_readiness(fact).structure_ready
            ]
        filters = {
            "source_table_id": source_table_id,
            "note_reference": note_reference,
            "note_child_reference": note_child_reference,
            "page": page,
            "min_confidence": min_confidence,
            "measure_role": measure_role,
            "rule_ready_only": rule_ready_only,
            "structure_ready_only": structure_ready_only,
        }
        if source_table_id is not None:
            candidates = [fact for fact in candidates
                          if str(fact.evidence.get("table_id") or "") == source_table_id]
        if note_reference is not None or note_child_reference is not None:
            requested_parent, requested_child = self._reference_parts(
                note_reference, note_child_reference
            )
            candidates = [
                fact for fact in candidates
                if self._reference_parts(
                    str(fact.evidence.get("note_reference") or ""),
                    str(fact.evidence.get("note_child_reference") or ""),
                ) == (requested_parent, requested_child)
            ]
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
    def _reference_parts(
        note_reference: str | None,
        note_child_reference: str | None = None,
    ) -> tuple[str, str]:
        parent, child = parse_reference(note_reference)
        if not parent:
            parent = str(note_reference or "").strip()
        requested_child = parse_reference(note_child_reference)[0]
        return parent, requested_child or child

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
        if (filters.get("note_reference") is not None
                or filters.get("note_child_reference") is not None):
            requested_reference = FactBook._reference_parts(
                str(filters.get("note_reference") or ""),
                str(filters.get("note_child_reference") or ""),
            )
            fact_reference = FactBook._reference_parts(
                str(fact.evidence.get("note_reference") or ""),
                str(fact.evidence.get("note_child_reference") or ""),
            )
            constraints["note_reference"] = (
                "MATCH" if fact_reference == requested_reference else "CONFLICT"
            )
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

