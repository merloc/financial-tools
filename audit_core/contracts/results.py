"""Stable producer and presentation contracts for audit results.

The legacy analyser dictionaries are intentionally *not* part of this public
contract.  They are converted once, at the migration boundary, into
``UnifiedResultEnvelope`` objects.  Presentation code consumes the envelope (or
the derived ViewModel), never an analyser-private result dictionary.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, runtime_checkable

RESULT_SCHEMA_VERSION = 1

NUMERIC_RECONCILIATION = "numeric_reconciliation"
REASONABLENESS = "reasonableness"
NOTE_RECONCILIATION = "note_reconciliation"
COVERAGE = "coverage"
CHECK_KINDS = {
    NUMERIC_RECONCILIATION,
    REASONABLENESS,
    NOTE_RECONCILIATION,
    COVERAGE,
}

SECTION_BY_KIND = {
    NUMERIC_RECONCILIATION: "reconciliation",
    REASONABLENESS: "reasonableness",
    NOTE_RECONCILIATION: "reconciliation",
    COVERAGE: "coverage",
}


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def infer_kind(item: dict[str, Any]) -> str:
    """Classify a legacy check without branching on an issuer name."""
    engine = _text(item.get("engine"))
    if item.get("kind") in CHECK_KINDS:
        return str(item["kind"])
    if engine == "同比变动筛查" or item.get("section") == "reasonableness":
        return REASONABLENESS
    if item.get("resolution_status") or engine.startswith("附注"):
        return NOTE_RECONCILIATION
    if item.get("coverage") and not item.get("status"):
        return COVERAGE
    return NUMERIC_RECONCILIATION


def section_for_kind(kind: str) -> str:
    return SECTION_BY_KIND.get(kind, "reconciliation")


@dataclass
class ReviewDecision:
    """An independent human decision attached to a stable result key."""

    result_key: str
    decision: str
    reason: str = ""
    reviewer: str = ""
    time: str = ""
    candidate_id: str | None = None
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    stale: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "result_key": self.result_key,
            "decision": self.decision,
            "reason": self.reason,
            "reviewer": self.reviewer,
            "time": self.time,
            "candidate_id": self.candidate_id,
            "before": dict(self.before),
            "after": dict(self.after),
            "stale": self.stale,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReviewDecision":
        return cls(
            result_key=_text(data.get("result_key") or data.get("key")),
            decision=_text(data.get("decision")),
            reason=_text(data.get("reason")),
            reviewer=_text(data.get("reviewer")),
            time=_text(data.get("time")),
            candidate_id=data.get("candidate_id") or None,
            before=dict(data.get("before") or {}),
            after=dict(data.get("after") or {}),
            stale=bool(data.get("stale")),
        )


@dataclass
class CheckResult:
    """Canonical result of one numeric, note, reasonableness or coverage check."""

    key: str
    kind: str
    source_id: str
    source_name: str
    category: str = ""
    scope: str = ""
    period: str = ""
    title: str = ""
    description: str = ""
    formula: str = ""
    calculated: Any = None
    disclosed: Any = None
    difference: Any = None
    conclusion: str = ""
    severity: str = "—"
    confidence: float = 0.0
    evidence: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    review: ReviewDecision | None = None
    section: str = "reconciliation"
    currency: str = ""
    unit: str = ""
    candidates: list[dict[str, Any]] = field(default_factory=list)
    resolution_status: str = ""
    legacy_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def values(self) -> dict[str, Any]:
        return {
            "calculated": self.calculated,
            "disclosed": self.disclosed,
            "difference": self.difference,
        }

    @property
    def effective_conclusion(self) -> str:
        return self.review.decision if self.review and self.review.decision else self.conclusion

    @classmethod
    def from_legacy(cls, item: dict[str, Any], *, source_id: str, source_name: str,
                    fallback_key: str = "") -> "CheckResult":
        legacy_id = _text(item.get("id") or fallback_key)
        key = _text(item.get("key")) or _result_key(source_id, legacy_id)
        kind = infer_kind(item)
        review_data = item.get("review")
        review = (ReviewDecision.from_dict({**review_data, "result_key": key})
                  if isinstance(review_data, dict) and review_data else None)
        metadata = dict(item)
        for name in ("key", "kind", "section", "source_name", "source_id", "title",
                     "description", "conclusion", "difference", "review", "legacy_id"):
            metadata.pop(name, None)
        return cls(
            key=key,
            kind=kind,
            source_id=_text(item.get("source_id") or source_id),
            source_name=_text(item.get("source_name") or source_name),
            category=_text(item.get("category")),
            scope=_text(item.get("scope")),
            period=_text(item.get("period")),
            title=_text(item.get("title") or item.get("description")),
            description=_text(item.get("description") or item.get("title")),
            formula=_text(item.get("formula")),
            calculated=item.get("calculated"),
            disclosed=item.get("disclosed"),
            difference=item.get("arithmetic_difference", item.get("difference")),
            conclusion=_text(item.get("conclusion") or item.get("status")),
            severity=_text(item.get("severity") or "—"),
            confidence=float(item.get("confidence") or 0),
            evidence=list(item.get("evidence") or []),
            coverage=dict(item.get("coverage") or {}),
            review=review,
            section=_text(item.get("section") or section_for_kind(kind)),
            currency=_text(item.get("currency")),
            unit=_text(item.get("unit")),
            candidates=list(item.get("candidates") or []),
            resolution_status=_text(item.get("resolution_status")),
            legacy_id=legacy_id,
            metadata=metadata,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "source_id": self.source_id,
            "source_name": self.source_name,
            "category": self.category,
            "scope": self.scope,
            "period": self.period,
            "title": self.title,
            "description": self.description,
            "formula": self.formula,
            "calculated": self.calculated,
            "disclosed": self.disclosed,
            "difference": self.difference,
            "conclusion": self.conclusion,
            "severity": self.severity,
            "confidence": self.confidence,
            "evidence": list(self.evidence),
            "coverage": dict(self.coverage),
            "review": self.review.to_dict() if self.review else None,
            "section": self.section,
            "currency": self.currency,
            "unit": self.unit,
            "candidates": list(self.candidates),
            "resolution_status": self.resolution_status,
            "legacy_id": self.legacy_id,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CheckResult":
        review_data = data.get("review")
        review = ReviewDecision.from_dict(review_data) if isinstance(review_data, dict) else None
        return cls(
            key=_text(data.get("key")),
            kind=_text(data.get("kind") or NUMERIC_RECONCILIATION),
            source_id=_text(data.get("source_id")),
            source_name=_text(data.get("source_name")),
            category=_text(data.get("category")),
            scope=_text(data.get("scope")),
            period=_text(data.get("period")),
            title=_text(data.get("title")),
            description=_text(data.get("description")),
            formula=_text(data.get("formula")),
            calculated=data.get("calculated"),
            disclosed=data.get("disclosed"),
            difference=data.get("difference"),
            conclusion=_text(data.get("conclusion")),
            severity=_text(data.get("severity") or "—"),
            confidence=float(data.get("confidence") or 0),
            evidence=list(data.get("evidence") or []),
            coverage=dict(data.get("coverage") or {}),
            review=review,
            section=_text(data.get("section") or section_for_kind(_text(data.get("kind")))),
            currency=_text(data.get("currency")),
            unit=_text(data.get("unit")),
            candidates=list(data.get("candidates") or []),
            resolution_status=_text(data.get("resolution_status")),
            legacy_id=_text(data.get("legacy_id")),
            metadata=dict(data.get("metadata") or {}),
        )

    def to_legacy_dict(self) -> dict[str, Any]:
        """Migration-only projection for old endpoints and frozen snapshots."""
        result = dict(self.metadata)
        result.update({
            "id": self.legacy_id,
            "key": self.key,
            "kind": self.kind,
            "engine": result.get("engine", ""),
            "category": self.category,
            "scope": self.scope,
            "period": self.period,
            "description": self.description,
            "formula": self.formula,
            "calculated": self.calculated,
            "disclosed": self.disclosed,
            "arithmetic_difference": self.difference,
            "status": self.effective_conclusion,
            "conclusion": self.conclusion,
            "severity": self.severity,
            "confidence": self.confidence,
            "source_id": self.source_id,
            "source_name": self.source_name,
            "currency": self.currency,
            "unit": self.unit,
            "evidence": list(self.evidence),
            "evidence_count": len(self.evidence),
            "review": self.review.to_dict() if self.review else None,
            "candidates": list(self.candidates),
            "resolution_status": self.resolution_status,
        })
        return result


def _result_key(source_id: str, legacy_id: str) -> str:
    return f"{source_id}:{legacy_id}" if source_id else legacy_id


@dataclass
class UnifiedResultEnvelope:
    """Producer-neutral result for one source document."""

    source: dict[str, Any]
    catalog: list[dict[str, Any]] = field(default_factory=list)
    facts: list[dict[str, Any]] = field(default_factory=list)
    checks: list[CheckResult] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    reviews: list[ReviewDecision] = field(default_factory=list)
    candidate_decisions: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: int = RESULT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        self.checks = [item if isinstance(item, CheckResult) else CheckResult.from_dict(item)
                       for item in self.checks]
        self.reviews = [item if isinstance(item, ReviewDecision) else ReviewDecision.from_dict(item)
                        for item in self.reviews]

    @property
    def source_id(self) -> str:
        return _text(self.source.get("id"))

    def check(self, key: str) -> CheckResult:
        for item in self.checks:
            if item.key == key or (not key.startswith(self.source_id + ":") and item.legacy_id == key):
                return item
        raise KeyError(key)

    def with_review(self, decision: ReviewDecision) -> "CheckResult":
        item = self.check(decision.result_key)
        item.review = decision
        self.reviews = [review for review in self.reviews if review.result_key != decision.result_key]
        self.reviews.append(decision)
        return item

    def compatibility_results(self) -> list[dict[str, Any]]:
        return [item.to_legacy_dict() for item in self.checks]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source": dict(self.source),
            "catalog": list(self.catalog),
            "facts": list(self.facts),
            "checks": [item.to_dict() for item in self.checks],
            "coverage": dict(self.coverage),
            "diagnostics": dict(self.diagnostics),
            "reviews": [review.to_dict() for review in self.reviews],
            "candidate_decisions": list(self.candidate_decisions),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "UnifiedResultEnvelope":
        return cls(
            schema_version=int(data.get("schema_version") or RESULT_SCHEMA_VERSION),
            source=dict(data.get("source") or {}),
            catalog=list(data.get("catalog") or []),
            facts=list(data.get("facts") or []),
            checks=list(data.get("checks") or []),
            coverage=dict(data.get("coverage") or {}),
            diagnostics=dict(data.get("diagnostics") or {}),
            reviews=list(data.get("reviews") or []),
            candidate_decisions=list(data.get("candidate_decisions") or []),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class ProcessingContext:
    """Input to a ResultProducer during one source-document processing pass."""

    task_id: str
    source: dict[str, Any]
    stage: str = "reconciliation"
    catalog: list[dict[str, Any]] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    note_catalog: list[dict[str, Any]] = field(default_factory=list)
    note_checks: list[dict[str, Any]] = field(default_factory=list)
    facts: list[dict[str, Any]] = field(default_factory=list)
    fact_collection: Any = None
    coverage: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    previous_reviews: Iterable[ReviewDecision] = field(default_factory=tuple)


@runtime_checkable
class ResultProducer(Protocol):
    """Single production boundary implemented by legacy and future organisers."""

    def produce(self, context: ProcessingContext) -> UnifiedResultEnvelope:
        ...
