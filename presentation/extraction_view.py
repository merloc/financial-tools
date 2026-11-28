"""Stable ViewModel for the explicit extraction workbench."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ExtractionRecordView:
    id: str
    sourceId: str
    sourceName: str
    source: dict[str, Any]
    rawSubject: str
    standardConcept: str
    rawAmount: str
    normalizedValue: Any
    statement: str
    period: str
    scope: str
    currency: str
    unit: str
    noteReference: str
    page: Any
    location: str
    method: str
    confidence: float
    status: str
    matchBasis: str
    conceptCandidates: list[dict[str, Any]]
    pendingReasons: list[str]
    evidence: dict[str, Any]
    review: dict[str, Any] | None = None

    @property
    def key(self) -> str:
        return f"{self.sourceId}:{self.id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "id": self.id,
            "sourceId": self.sourceId,
            "sourceName": self.sourceName,
            "source": dict(self.source),
            "rawSubject": self.rawSubject,
            "standardConcept": self.standardConcept,
            "rawAmount": self.rawAmount,
            "normalizedValue": self.normalizedValue,
            "statement": self.statement,
            "period": self.period,
            "scope": self.scope,
            "currency": self.currency,
            "unit": self.unit,
            "noteReference": self.noteReference,
            "page": self.page,
            "location": self.location,
            "method": self.method,
            "confidence": self.confidence,
            "status": self.status,
            "matchBasis": self.matchBasis,
            "conceptCandidates": list(self.conceptCandidates),
            "pendingReasons": list(self.pendingReasons),
            "evidence": dict(self.evidence),
            "review": dict(self.review) if self.review else None,
        }


@dataclass
class ExtractionSourceView:
    id: str
    name: str
    company: str
    year: str
    status: str
    pages: int | None
    error: str
    qualityReport: dict[str, Any]
    candidateRegions: list[dict[str, Any]]
    navigation: dict[str, Any]
    catalog: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "company": self.company,
            "year": self.year,
            "status": self.status,
            "pages": self.pages,
            "error": self.error,
            "qualityReport": dict(self.qualityReport),
            "candidateRegions": list(self.candidateRegions),
            "navigation": dict(self.navigation),
            "catalog": list(self.catalog),
        }


@dataclass
class ExtractionTaskView:
    taskId: str
    status: str
    created: str
    updated: str
    generatedVersion: str
    currentVersion: str
    parentTaskId: str | None
    sources: list[ExtractionSourceView]
    records: list[ExtractionRecordView]
    summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "taskId": self.taskId,
            "status": self.status,
            "stage": "extraction",
            "created": self.created,
            "updated": self.updated,
            "generatedVersion": self.generatedVersion,
            "currentVersion": self.currentVersion,
            "parentTaskId": self.parentTaskId,
            "sources": [source.to_dict() for source in self.sources],
            "records": [record.to_dict() for record in self.records],
            "summary": dict(self.summary),
        }
