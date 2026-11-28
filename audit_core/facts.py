"""Amount facts and value-independent decisions for note reconciliation."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any, Iterable

from .contracts.document import PendingAmount

from .units import units_convertible


SCHEMA_VERSION = 2
MATCH = "MATCH"
UNKNOWN = "UNKNOWN"
CONFLICT = "CONFLICT"

MAIN_STATEMENTS = {"资产负债表", "利润表", "现金流量表", "收入表", "全面收入表", "股东权益变动表"}
FACT_EVIDENCE_KEYS = (
    "raw_label", "standard_label", "statement_type", "table_id", "table_title",
    "row_index", "column_index", "column_headers", "restatement", "note_reference",
    "bbox", "source_text", "page_method",
)


@dataclass(frozen=True)
class Period:
    kind: str  # as_of, flow, or unknown
    as_of: str = ""
    start_date: str = ""
    end_date: str = ""
    restatement: str = "unknown"

    def compatible(self, other: "Period") -> str:
        if self.kind == "unknown" or other.kind == "unknown":
            return UNKNOWN
        if self.kind != other.kind:
            return CONFLICT
        fields = ("as_of",) if self.kind == "as_of" else ("start_date", "end_date")
        if any(getattr(self, name) and getattr(other, name) and getattr(self, name) != getattr(other, name)
               for name in fields):
            return CONFLICT
        if self.restatement != "unknown" and other.restatement != "unknown" and self.restatement != other.restatement:
            return CONFLICT
        return MATCH if (self.restatement != "unknown" and other.restatement != "unknown"
                         and all(getattr(self, name) and getattr(other, name) for name in fields)) else UNKNOWN


@dataclass(frozen=True)
class ReferenceTarget:
    document_sha256: str
    entity: str
    scope: str
    statement: str
    concept_id: str
    period: Period
    reference_path: tuple[str, ...]
    measure_role: str
    currency: str
    unit: str
    requested_source: str = "CITED_NOTE"


@dataclass(frozen=True)
class AmountFact:
    id: str
    document_sha256: str
    raw_amount: str
    value: Decimal
    page: int | None
    location: str
    entity: str
    scope: str
    concept_id: str
    period: Period
    measure_role: str
    currency: str
    unit: str
    source_type: str
    source_path: tuple[str, ...] = ()
    method: str = ""
    confidence: float = 0.0
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["value"] = str(self.value)
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AmountFact":
        period_data = data.get("period") or {"kind": "unknown"}
        return cls(
            id=str(data.get("id") or ""),
            document_sha256=str(data.get("document_sha256") or ""),
            raw_amount=str(data.get("raw_amount") or ""),
            value=Decimal(str(data.get("value") or "0")),
            page=data.get("page"),
            location=str(data.get("location") or ""),
            entity=str(data.get("entity") or "unknown"),
            scope=str(data.get("scope") or "unknown"),
            concept_id=str(data.get("concept_id") or "unknown"),
            period=Period(**period_data),
            measure_role=str(data.get("measure_role") or "unknown"),
            currency=str(data.get("currency") or ""),
            unit=str(data.get("unit") or ""),
            source_type=str(data.get("source_type") or "unknown"),
            source_path=tuple(data.get("source_path") or ()),
            method=str(data.get("method") or ""),
            confidence=float(data.get("confidence") or 0),
            evidence=dict(data.get("evidence") or {}),
        )


@dataclass
class FactCollection:
    """The only fact input accepted by the DataOrganizer.

    Bound physical cells become ``AmountFact`` objects.  Values that cannot be
    tied to a complete semantic cell binding remain ``PendingAmount`` evidence
    and are never promoted by later business logic.
    """

    facts: list[AmountFact] = field(default_factory=list)
    pending: list[PendingAmount] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.facts = [item if isinstance(item, AmountFact) else AmountFact.from_dict(item)
                      for item in self.facts]
        self.pending = [item if isinstance(item, PendingAmount) else PendingAmount.from_dict(item)
                        for item in self.pending]
        self.diagnostics = dict(self.diagnostics)

    @classmethod
    def from_generic_result(cls, result: Any) -> "FactCollection":
        return cls(
            facts=list(getattr(result, "facts", []) or []),
            pending=list(getattr(result, "pending_items", []) or []),
            diagnostics=dict(getattr(result, "diagnostics", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "facts": [fact.to_dict() for fact in self.facts],
            "pending": [item.to_dict() for item in self.pending],
            "diagnostics": dict(self.diagnostics),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FactCollection":
        return cls(
            facts=list(data.get("facts") or []),
            pending=list(data.get("pending") or []),
            diagnostics=dict(data.get("diagnostics") or {}),
        )


@dataclass(frozen=True)
class CandidateDecision:
    fact_id: str
    constraints: dict[str, str]
    reasons: tuple[str, ...]
    selected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CandidateDecision":
        return cls(str(data.get("fact_id") or ""), dict(data.get("constraints") or {}),
                   tuple(data.get("reasons") or ()), bool(data.get("selected")))


def _constraint(target: str, actual: str) -> str:
    if not target or not actual or target == "unknown" or actual == "unknown":
        return UNKNOWN
    return MATCH if target == actual else CONFLICT


def assess_candidate(target: ReferenceTarget, fact: AmountFact) -> CandidateDecision:
    checks = {
        "document": _constraint(target.document_sha256, fact.document_sha256),
        "entity": _constraint(target.entity, fact.entity),
        "scope": _constraint(target.scope, fact.scope),
        "concept": _constraint(target.concept_id, fact.concept_id),
        "period": target.period.compatible(fact.period),
        "measure_role": _constraint(target.measure_role, fact.measure_role),
        "currency": _constraint(target.currency, fact.currency),
        "unit": (MATCH if units_convertible(target.unit, fact.unit) else
                 _constraint(target.unit, fact.unit)),
        "reference": MATCH if target.reference_path == fact.source_path else CONFLICT,
    }
    return CandidateDecision(fact.id, checks,
                             tuple(f"{name}:{state}" for name, state in checks.items() if state != MATCH))


def resolve_target(target: ReferenceTarget, facts: list[AmountFact]):
    """Select by provenance and semantics. The target's main-statement value is unavailable here."""
    decisions = [assess_candidate(target, fact) for fact in facts]
    viable = [(fact, decision) for fact, decision in zip(facts, decisions)
              if CONFLICT not in decision.constraints.values()]
    complete = [(fact, decision) for fact, decision in viable
                if all(state == MATCH for state in decision.constraints.values())]
    if len(complete) == 1 and len(viable) == 1:
        selected = complete[0][0]
        decisions = [CandidateDecision(item.fact_id, item.constraints, item.reasons, item.fact_id == selected.id)
                     for item in decisions]
        return "CONFIRMED", selected, decisions
    if len(viable) > 1:
        return "MULTIPLE_AMOUNT_CANDIDATES", None, decisions
    if viable:
        return "EVIDENCE_INCOMPLETE", None, decisions
    return "NOT_FOUND_AMOUNT", None, decisions

def period_from_label(label: str, statement: str = "", restatement: str = "unknown") -> Period:
    """Parse a disclosure label into an explicit comparison period."""
    text = str(label or "")
    match = re.search(r"20\d{2}", text)
    if not match:
        return Period("unknown")
    year = match.group()
    flow = statement in {"利润表", "现金流量表", "收入表", "全面收入表"}
    if flow:
        return Period("flow", start_date=f"{year}-01-01", end_date=f"{year}-12-31",
                      restatement=restatement)
    return Period("as_of", as_of=f"{year}-12-31", restatement=restatement)


def amount_fact_from_record(record: dict[str, Any], *, entity: str, document_sha256: str,
                            concept_id: str | None = None,
                            measure_role: str = "disclosed_amount",
                            source_type: str | None = None,
                            source_path: tuple[str, ...] | None = None) -> AmountFact | None:
    """Convert a structured extraction record into a frozen AmountFact."""
    raw_value = record.get("normalized_value")
    if raw_value in (None, ""):
        return None
    try:
        value = Decimal(str(raw_value).replace(",", ""))
    except (ArithmeticError, ValueError):
        return None
    concept = concept_id or record.get("standard_concept") or record.get("raw_subject") or "unknown"
    statement = str(record.get("statement") or "")
    period = period_from_label(str(record.get("period") or ""), statement)
    reference = str(record.get("note_reference") or "").strip()
    if source_path is None:
        match = re.fullmatch(r"\d{1,2}(?:\(\d{1,2}\))?", reference)
        source_path = (tuple(re.split(r"[()]", match.group().rstrip(")"))[:2]) if match else ())
    fact_source_type = source_type or ("CITED_NOTE" if reference else "PRIMARY_STATEMENT")
    return AmountFact(
        id=str(record.get("id") or ""),
        document_sha256=document_sha256,
        raw_amount=str(record.get("raw_amount") or ""),
        value=value,
        page=record.get("page"),
        location=str(record.get("location") or ""),
        entity=entity or "unknown",
        scope=str(record.get("scope") or "unknown"),
        concept_id=str(concept),
        period=period,
        measure_role=measure_role,
        currency=str(record.get("currency") or ""),
        unit=str(record.get("unit") or ""),
        source_type=fact_source_type,
        source_path=source_path,
        method=str(record.get("method") or ""),
        confidence=float(record.get("confidence") or 0),
        evidence=dict(record.get("evidence") or {}),
    )


def facts_from_records(records: Iterable[dict[str, Any]], source: dict[str, Any], *,
                       entity: str = "") -> list[AmountFact]:
    """Produce facts from immutable extraction output, never from screen text."""
    document_sha256 = str(source.get("sha256") or source.get("diagnostics", {}).get("input", {}).get("sha256") or "")
    entity = entity or str(source.get("company") or "unknown")
    facts: list[AmountFact] = []
    for record in records:
        fact = amount_fact_from_record(record, entity=entity, document_sha256=document_sha256)
        if fact is not None:
            facts.append(fact)
    return facts


def facts_from_table(table, *, entity: str, document_sha256: str) -> list[AmountFact]:
    """Project structured note cells into AmountFact without re-parsing the PDF."""
    facts: list[AmountFact] = []
    for cell in table.cells:
        if cell.value is None:
            continue
        column = table.columns[cell.column] if cell.column < len(table.columns) else None
        year = str((column.period if column else {}).get("year") or "")
        period_kind = str((column.period if column else {}).get("type") or "")
        period = period_from_label(year, "利润表" if period_kind == "flow" else "资产负债表")
        facts.append(AmountFact(
            id=f"{table.id}-{cell.row}-{cell.column}",
            document_sha256=document_sha256,
            raw_amount=cell.raw_text,
            value=cell.value,
            page=cell.page or table.page,
            location=f"table:{table.id}:row:{cell.row}:column:{cell.column}",
            entity=entity or "unknown",
            scope=column.scope if column else "unknown",
            concept_id=cell.label or f"row-{cell.row}",
            period=period,
            measure_role=column.role if column else "unknown",
            currency=column.currency if column else "",
            unit=column.unit if column else "",
            source_type="CITED_NOTE",
            source_path=tuple(table.note_path),
            method=cell.method,
            confidence=cell.confidence,
            evidence={"table": table.title, "headers": list(column.headers) if column else []},
        ))
    return facts


