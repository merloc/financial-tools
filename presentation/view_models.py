"""Stable ViewModels consumed by GUI, API serializers and Excel export.

The ViewModel layer consumes canonical result envelopes and does not execute
extraction, reconciliation or reasonableness rules.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from audit_core.contracts.results import CheckResult, ReviewDecision


_DISPLAY_STATUS_LABELS = {
    "component_missing": "组成项缺失",
    "component_fact_missing": "组成事实缺失",
    "component_block_unconfirmed": "组成项关系未确认",
    "formula_not_declared": "公式未声明",
    "candidate_ambiguous": "候选歧义",
    "dimension_unknown": "口径未知",
    "dimension_conflict": "口径冲突",
    "MULTIPLE_TARGETS": "多个候选目标",
    "TARGET_NOT_FOUND": "未找到附注目标",
    "TITLE_MISMATCH": "标题或概念不一致",
    "NOTE_PERIOD_NOT_PROVIDED": "附注未提供该期间",
    "NOTE_PERIOD_NOT_DISCLOSED": "附注未披露该期间",
    "NOT_VERIFIABLE_AMOUNT_ONLY": "仅有金额候选",
    "NOTE_TABLE_NOT_FOUND": "未找到附注表",
    "NOTE_HEADING_MISSING": "未找到附注标题",
    "NOTE_CELL_BINDING_INCOMPLETE": "附注单元格绑定不完整",
    "NOT_RUN": "未计算",
}


def _display_status(check: CheckResult) -> str:
    if check.calculated is not None:
        return ""
    metadata = dict(check.metadata or {})
    columns = list(metadata.get("column_details") or [])
    if columns:
        computed = sum(
            str(item.get("status") or "") in {"passed", "failed"}
            for item in columns
            if isinstance(item, dict)
        )
        if 0 < computed < len(columns):
            return f"部分可算 {computed}/{len(columns)}"
    code = str(
        check.resolution_status
        or metadata.get("reason_code")
        or metadata.get("gap_code")
        or ""
    ).strip()
    if not code:
        missing = metadata.get("missing_reasons") or []
        if isinstance(missing, (list, tuple)) and missing:
            code = str(missing[0] or "")
    return _DISPLAY_STATUS_LABELS.get(code, code or "不可复算")


def _source_view(source: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(source.get("id") or ""),
        "name": str(source.get("name") or ""),
    }


@dataclass
class ReviewView:
    resultKey: str
    decision: str
    reason: str = ""
    reviewer: str = ""
    time: str = ""
    candidateId: str | None = None
    stale: bool = False

    @classmethod
    def from_decision(cls, review: ReviewDecision) -> "ReviewView":
        return cls(
            resultKey=review.result_key,
            decision=review.decision,
            reason=review.reason,
            reviewer=review.reviewer,
            time=review.time,
            candidateId=review.candidate_id,
            stale=review.stale,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "resultKey": self.resultKey,
            "decision": self.decision,
            "reason": self.reason,
            "reviewer": self.reviewer,
            "time": self.time,
            "candidateId": self.candidateId,
            "stale": self.stale,
        }


@dataclass
class ResultItemView:
    key: str
    kind: str
    section: str
    number: int
    id: str
    source: dict[str, Any]
    category: str
    scopePeriod: str
    period: str
    title: str
    description: str
    conclusion: str
    reviewStatus: str
    severity: str
    confidence: float
    currency: str
    unit: str
    values: dict[str, Any]
    evidenceCount: int
    hasCandidates: bool
    level: str = ""
    domain: str = ""
    coverage: dict[str, Any] = field(default_factory=dict)
    review: ReviewView | None = None
    displayStatus: str = ""

    @classmethod
    def from_check(cls, check: CheckResult, number: int) -> "ResultItemView":
        review_status = check.review.decision if check.review else "待复核"
        return cls(
            key=check.key,
            kind=check.kind,
            section=check.section,
            number=number,
            id=check.display_id,
            source=_source_view({"id": check.source_id, "name": check.source_name}),
            category=check.category,
            scopePeriod=check.scope,
            period=check.period,
            title=check.title,
            description=check.description,
            conclusion=check.conclusion,
            reviewStatus=review_status,
            severity=check.severity,
            confidence=check.confidence,
            currency=check.currency,
            unit=check.unit,
            values=check.values,
            evidenceCount=len(check.evidence),
            hasCandidates=bool(check.candidates),
            level=check.check_level,
            domain=check.check_domain,
            coverage=dict(check.coverage),
            review=ReviewView.from_decision(check.review) if check.review else None,
            displayStatus=_display_status(check),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "section": self.section,
            "number": self.number,
            "id": self.id,
            "source": dict(self.source),
            "category": self.category,
            "scopePeriod": self.scopePeriod,
            "period": self.period,
            "title": self.title,
            "description": self.description,
            "conclusion": self.conclusion,
            "reviewStatus": self.reviewStatus,
            "severity": self.severity,
            "confidence": self.confidence,
            "currency": self.currency,
            "unit": self.unit,
            "values": dict(self.values),
            "evidenceCount": self.evidenceCount,
            "hasCandidates": self.hasCandidates,
            "level": self.level,
            "domain": self.domain,
            "coverage": dict(self.coverage),
            "review": self.review.to_dict() if self.review else None,
            "displayStatus": self.displayStatus,
        }

    @property
    def effective_conclusion(self) -> str:
        return self.reviewStatus if self.reviewStatus != "待复核" else self.conclusion


@dataclass
class DetailView:
    item: ResultItemView
    formula: str
    calculated: Any
    disclosed: Any
    difference: Any
    evidence: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    metadata: dict[str, Any]
    coverage: dict[str, Any]

    @classmethod
    def from_check(cls, check: CheckResult, number: int) -> "DetailView":
        return cls(
            item=ResultItemView.from_check(check, number),
            formula=check.formula,
            calculated=check.calculated,
            disclosed=check.disclosed,
            difference=check.difference,
            evidence=list(check.evidence),
            candidates=list(check.candidates),
            metadata=dict(check.metadata),
            coverage=dict(check.coverage),
        )

    def to_dict(self) -> dict[str, Any]:
        result = self.item.to_dict()
        result.update({
            "formula": self.formula,
            "calculated": self.calculated,
            "disclosed": self.disclosed,
            "difference": self.difference,
            "evidence": list(self.evidence),
            "candidates": list(self.candidates),
            "coverage": dict(self.coverage),
            "metadata": dict(self.metadata),
        })
        return result


@dataclass
class SourceView:
    id: str
    name: str
    status: str
    company: str
    year: str
    pages: int | None
    error: str
    sha256: str
    analysisWarning: str
    catalog: list[dict[str, Any]]
    coverage: dict[str, Any]
    diagnostics: dict[str, Any]
    progress: dict[str, Any]
    analysisCompleteness: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status,
            "company": self.company,
            "year": self.year,
            "pages": self.pages,
            "error": self.error,
            "sha256": self.sha256,
            "analysisWarning": self.analysisWarning,
            "catalog": list(self.catalog),
            "coverage": dict(self.coverage),
            "diagnostics": dict(self.diagnostics),
            "progress": dict(self.progress),
            "analysisCompleteness": dict(self.analysisCompleteness),
        }


@dataclass
class CoverageView:
    source: dict[str, Any]
    status: str
    catalogCount: int
    checkCount: int
    checkedCount: int
    pendingCount: int
    uncovered: list[str]
    reason: str
    references: list[dict[str, Any]]
    reconciliationSummary: dict[str, Any] = field(default_factory=dict)
    ruleLedger: list[dict[str, Any]] = field(default_factory=list)
    verification: dict[str, Any] = field(default_factory=dict)
    factReadiness: dict[str, Any] = field(default_factory=dict)
    analysisCompleteness: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_envelope(
        cls,
        envelope: Any,
        *,
        analysis_completeness: dict[str, Any] | None = None,
    ) -> "CoverageView":
        coverage = dict(envelope.coverage or {})
        verification = dict(coverage.get("verification") or {})
        reconciliation_summary = dict(coverage.get("reconciliation_summary") or {})
        if not reconciliation_summary and verification:
            levels = dict(verification.get("levels") or {})
            reconciliation_summary = {
                "profile": str(verification.get("profile") or ""),
                "item_count": sum(
                    int((summary or {}).get("candidates") or 0)
                    for summary in levels.values()
                    if isinstance(summary, dict)
                ),
                "levels": {
                    level: {
                        "candidates": int((summary or {}).get("candidates") or 0),
                        "passed": int((summary or {}).get("passed") or 0),
                        "failed": int((summary or {}).get("failed") or 0),
                        "not_verifiable": int(
                            (summary or {}).get("not_verifiable") or 0
                        ),
                        "not_applicable": int(
                            (summary or {}).get("not_applicable") or 0
                        ),
                        "candidate_ambiguous": int(
                            (summary or {}).get("candidate_ambiguous") or 0
                        ),
                    }
                    for level, summary in levels.items()
                    if isinstance(summary, dict)
                },
                "gap_reasons": dict(verification.get("gap_reasons") or {}),
            }
        return cls(
            source={"id": envelope.source_id, "name": str(envelope.source.get("name") or "")},
            status=str(coverage.get("status") or envelope.source.get("status") or ""),
            catalogCount=int(coverage.get("catalog_count") or len(envelope.catalog)),
            checkCount=int(coverage.get("check_count") or len(envelope.checks)),
            checkedCount=int(coverage.get("checked_count") or 0),
            pendingCount=int(coverage.get("pending_count") or 0),
            uncovered=list(coverage.get("uncovered") or []),
            reason=str(coverage.get("reason") or envelope.source.get("error") or ""),
            references=list(coverage.get("references") or []),
            reconciliationSummary=reconciliation_summary,
            ruleLedger=list(coverage.get("reconciliation_items") or []),
            verification=verification,
            factReadiness=dict(coverage.get("fact_readiness") or {}),
            analysisCompleteness=dict(analysis_completeness or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": dict(self.source),
            "status": self.status,
            "catalogCount": self.catalogCount,
            "checkCount": self.checkCount,
            "checkedCount": self.checkedCount,
            "pendingCount": self.pendingCount,
            "uncovered": list(self.uncovered),
            "reason": self.reason,
            "references": list(self.references),
            "reconciliationSummary": dict(self.reconciliationSummary),
            "ruleLedger": list(self.ruleLedger),
            "verification": dict(self.verification),
            "factReadiness": dict(self.factReadiness),
            "analysisCompleteness": dict(self.analysisCompleteness),
        }


@dataclass
class ResultListView:
    taskId: str
    section: str
    total: int
    filtered: int
    number: dict[str, int]
    items: list[ResultItemView]
    page: int = 1
    pageSize: int | None = None
    levels: dict[str, int] = field(default_factory=dict)
    levelNumbers: dict[str, list[int]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "taskId": self.taskId,
            "section": self.section,
            "total": self.total,
            "filtered": self.filtered,
            "number": dict(self.number),
            "items": [item.to_dict() for item in self.items],
            "page": self.page,
            "pageSize": self.pageSize,
            "levels": dict(self.levels),
            "levelNumbers": {key: list(value) for key, value in self.levelNumbers.items()},
        }


@dataclass
class TaskView:
    taskId: str
    status: str
    stage: str
    created: str
    updated: str
    generatedVersion: str
    currentVersion: str
    historical: bool
    parentTaskId: str | None
    closed: bool
    warnings: list[str]
    terminologyVersion: str
    terminologySchemaVersion: str
    vocabularyVersion: str
    terminologyDigest: str
    terminologyPath: str
    hasReviews: bool
    sources: list[SourceView]
    results: list[ResultItemView]
    coverage: list[CoverageView]
    summary: dict[str, Any]
    executionProfile: str = ""
    availableSections: list[dict[str, Any]] = field(default_factory=list)
    queue: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "taskId": self.taskId,
            "status": self.status,
            "stage": self.stage,
            "created": self.created,
            "updated": self.updated,
            "generatedVersion": self.generatedVersion,
            "currentVersion": self.currentVersion,
            "historical": self.historical,
            "parentTaskId": self.parentTaskId,
            "closed": self.closed,
            "warnings": list(self.warnings),
            "terminologyVersion": self.terminologyVersion,
            "terminologySchemaVersion": self.terminologySchemaVersion,
            "vocabularyVersion": self.vocabularyVersion,
            "terminologyDigest": self.terminologyDigest,
            "terminologyPath": self.terminologyPath,
            "hasReviews": self.hasReviews,
            "sources": [source.to_dict() for source in self.sources],
            "results": [item.to_dict() for item in self.results],
            "coverage": [coverage.to_dict() for coverage in self.coverage],
            "summary": dict(self.summary),
            "executionProfile": self.executionProfile,
            "availableSections": list(self.availableSections),
            "queue": dict(self.queue),
        }
