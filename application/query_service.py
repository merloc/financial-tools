"""Filtering, numbering and ViewModel generation from result envelopes."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Iterable

from audit_core.contracts.results import ReviewDecision, UnifiedResultEnvelope
from presentation.view_models import (
    CoverageView,
    DetailView,
    ResultItemView,
    ResultListView,
    SourceView,
    TaskView,
)


def _query_value(query: dict[str, Any], key: str, default: str = "") -> str:
    values = query.get(key, default)
    if isinstance(values, (list, tuple)):
        return str(values[0]) if values else default
    return str(values or default)


def _safe_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _source_progress(source: dict[str, Any], status: str) -> dict[str, Any]:
    progress = dict(source.get("progress") or {})
    if progress:
        try:
            progress["percent"] = max(0, min(100, int(progress.get("percent") or 0)))
        except (TypeError, ValueError):
            progress["percent"] = 0
        return progress
    terminal = status in ("done", "failed", "unsupported")
    labels = {
        "done": "解析完成", "failed": "解析失败", "unsupported": "暂不支持",
        "processing": "准备解析", "queued": "等待解析",
    }
    return {
        "percent": 100 if terminal else 0,
        "stage": status or "queued",
        "label": labels.get(status, "等待解析"),
        "updated": "",
    }


class QueryService:
    """Build stable task/list/detail views without reading producer results."""

    def __init__(self, *, current_version: str = "") -> None:
        self.current_version = current_version

    def envelope_for_source(self, source: dict[str, Any]) -> UnifiedResultEnvelope:
        payload = source.get("result_envelope")
        if not payload:
            return self._pending_envelope(source)
        envelope = UnifiedResultEnvelope.from_dict(payload)
        decisions = [
            ReviewDecision.from_dict(item)
            for item in source.get("review_decisions") or []
            if isinstance(item, dict)
        ]
        for decision in decisions:
            try:
                envelope.with_review(decision)
            except KeyError:
                continue
        return envelope

    @staticmethod
    def _pending_envelope(source: dict[str, Any]) -> UnifiedResultEnvelope:
        """Represent a source whose processing result is not available yet."""
        status = str(source.get("status") or "queued")
        warning = str(source.get("analysis_warning") or "")
        if not warning:
            if status in {"queued", "processing"}:
                warning = "处理结果尚未生成，请等待任务完成。"
            else:
                warning = "任务结果文件不完整，无法显示核对结果。"
        return UnifiedResultEnvelope(
            source={
                "id": str(source.get("id") or ""),
                "name": str(source.get("name") or ""),
                "company": str(source.get("company") or ""),
                "year": str(source.get("year") or ""),
                "status": status,
                "pages": source.get("pages"),
                "stored": source.get("stored"),
                "error": str(source.get("error") or ""),
                "analysis_warning": warning,
            },
            diagnostics={"result_state": "pending" if status in {"queued", "processing"} else "missing"},
            metadata={"producer": "view_placeholder"},
        )

    def envelopes_for_task(self, task: dict[str, Any]) -> list[UnifiedResultEnvelope]:
        return [self.envelope_for_source(source) for source in task.get("files", [])]

    def _numbered_items(self, task: dict[str, Any], *,
                        envelopes: list[UnifiedResultEnvelope] | None = None
                        ) -> tuple[list[ResultItemView], dict[str, int]]:
        items: list[ResultItemView] = []
        numbers: dict[str, int] = {}
        grouped: dict[str, list[Any]] = defaultdict(list)
        for envelope in envelopes if envelopes is not None else self.envelopes_for_task(task):
            for check in envelope.checks:
                grouped[check.check_level or "__legacy__"].append(check)
        for checks in grouped.values():
            for number, check in enumerate(checks, 1):
                item = ResultItemView.from_check(check, number)
                items.append(item)
                numbers[check.key] = number
        return items, numbers

    @staticmethod
    def _matches(item: ResultItemView, query: dict[str, Any]) -> bool:
        section = _query_value(query, "section")
        if section and item.section != section:
            return False
        level = _query_value(query, "level")
        if level and item.level != level:
            return False
        status = _query_value(query, "status")
        if status and status not in {item.conclusion, item.reviewStatus, item.effective_conclusion}:
            return False
        review_status = _query_value(query, "review_status")
        if review_status and item.reviewStatus != review_status:
            return False
        for query_key, attr in (("category", "category"), ("severity", "severity"),
                                ("source_id", "source")):
            selected = _query_value(query, query_key)
            if selected:
                actual = item.source.get("id", "") if attr == "source" else getattr(item, attr)
                if str(actual) != selected:
                    return False
        scope = _query_value(query, "scope")
        if scope and item.scopePeriod != scope:
            return False
        search = _query_value(query, "q").strip().lower()
        if search:
            haystack = " ".join(str(value or "") for value in (
                item.key, item.title, item.description, item.scopePeriod, item.period,
                item.category, item.source.get("name"), item.conclusion, item.reviewStatus,
                item.values.get("calculated"), item.values.get("disclosed"), item.values.get("difference"),
            )).lower()
            if search not in haystack:
                return False
        return True

    @staticmethod
    def _sort(items: list[ResultItemView], sort: str, order: str) -> list[ResultItemView]:
        if not sort:
            return items
        accessors = {
            "number": lambda item: item.number,
            "key": lambda item: item.key,
            "source": lambda item: (item.source.get("name") or "", item.number),
            "category": lambda item: (item.category, item.number),
            "scopePeriod": lambda item: (item.scopePeriod, item.number),
            "title": lambda item: (item.title, item.number),
            "conclusion": lambda item: (item.conclusion, item.number),
            "reviewStatus": lambda item: (item.reviewStatus, item.number),
            "severity": lambda item: (item.severity, item.number),
            "confidence": lambda item: (item.confidence, item.number),
        }
        accessor = accessors.get(sort)
        if not accessor:
            return items
        return sorted(items, key=accessor, reverse=(order or "asc").lower() == "desc")

    def task_view(self, task: dict[str, Any]) -> TaskView:
        envelopes = self.envelopes_for_task(task)
        items, numbers = self._numbered_items(task, envelopes=envelopes)
        sources: list[SourceView] = []
        coverage: list[CoverageView] = []
        runtime_sources = list(task.get("files") or [])
        for index, envelope in enumerate(envelopes):
            envelope_source = envelope.source
            source = runtime_sources[index] if index < len(runtime_sources) else envelope_source
            status = str(source.get("status") or envelope_source.get("status") or "")
            sources.append(SourceView(
                id=envelope.source_id,
                name=str(source.get("name") or envelope_source.get("name") or ""),
                status=status,
                company=str(source.get("company") or envelope_source.get("company") or ""),
                year=str(source.get("year") or envelope_source.get("year") or ""),
                pages=_safe_int(source.get("pages") or envelope_source.get("pages")),
                error=str(source.get("error") or envelope_source.get("error") or ""),
                sha256=str(source.get("sha256") or envelope_source.get("sha256") or ""),
                analysisWarning=str(source.get("analysis_warning") or envelope_source.get("analysis_warning") or ""),
                catalog=list(envelope.catalog),
                coverage=dict(envelope.coverage),
                diagnostics=dict(source.get("diagnostics") or envelope.diagnostics),
                progress=_source_progress(source, status),
            ))
            coverage.append(CoverageView.from_envelope(envelope))
        by_section: dict[str, int] = {}
        by_review: dict[str, int] = {}
        by_level: dict[str, int] = {}
        for item in items:
            by_section[item.section] = by_section.get(item.section, 0) + 1
            by_review[item.reviewStatus] = by_review.get(item.reviewStatus, 0) + 1
            level = item.level or "legacy"
            by_level[level] = by_level.get(level, 0) + 1
        execution_profile = next(
            (
                str(envelope.metadata.get("execution_profile") or "")
                for envelope in envelopes
                if envelope.metadata.get("execution_profile")
            ),
            "",
        )
        available_sections = (
            [{
                "id": "reconciliation",
                "label": "数据核对",
                "levels": ["L1", "L2", "L3"],
            }]
            if execution_profile == "achieve"
            else [
                {"id": "reconciliation", "label": "数字核对", "levels": []},
                {"id": "reasonableness", "label": "合理性分析", "levels": []},
            ]
        )
        summary = {
            "sourceCount": len(sources),
            "resultCount": len(items),
            "bySection": by_section,
            "byLevel": by_level,
            "byReviewStatus": by_review,
            "pendingReview": by_review.get("待复核", 0) + by_review.get("待人工复核", 0),
        }
        return TaskView(
            taskId=str(task.get("id") or ""),
            status=str(task.get("status") or ""),
            stage=str(task.get("stage") or "reconciliation"),
            created=str(task.get("created") or ""),
            updated=str(task.get("updated") or ""),
            generatedVersion=str(task.get("generated_version") or "未知"),
            currentVersion=str(task.get("current_version") or self.current_version or "未知"),
            historical=bool(task.get("historical")),
            parentTaskId=task.get("parent_task_id"),
            closed=bool(task.get("closed")),
            warnings=list(task.get("warnings") or []),
            terminologyVersion=str(task.get("terminology_version") or ""),
            terminologySchemaVersion=str(task.get("terminology_schema_version") or ""),
            vocabularyVersion=str(task.get("vocabulary_version") or ""),
            terminologyDigest=str(task.get("terminology_digest") or ""),
            terminologyPath=str(task.get("terminology_path") or ""),
            hasReviews=any(envelope.reviews for envelope in envelopes),
            sources=sources,
            results=items,
            coverage=coverage,
            summary=summary,
            executionProfile=execution_profile,
            availableSections=available_sections,
            queue=dict(task.get("queue") or {}),
        )

    def result_list(self, task: dict[str, Any], query: dict[str, Any] | None = None) -> ResultListView:
        query = query or {}
        envelopes = self.envelopes_for_task(task)
        all_items, numbers = self._numbered_items(task, envelopes=envelopes)
        section = _query_value(query, "section", "all")
        items = [item for item in all_items if self._matches(item, query)]
        items = self._sort(items, _query_value(query, "sort"), _query_value(query, "order", "asc"))
        page = max(1, _safe_int(_query_value(query, "page", "1")) or 1)
        page_size = _safe_int(_query_value(query, "page_size"))
        if page_size is not None and page_size <= 0:
            page_size = None
        filtered_count = len(items)
        if page_size:
            start = (page - 1) * page_size
            items = items[start:start + page_size]
        levels = Counter(item.level or "legacy" for item in all_items)
        level_numbers: dict[str, list[int]] = defaultdict(list)
        for item in all_items:
            level_numbers[item.level or "legacy"].append(item.number)
        return ResultListView(
            taskId=str(task.get("id") or ""),
            section=section,
            total=len(all_items),
            filtered=filtered_count,
            number=numbers,
            items=items,
            page=page,
            pageSize=page_size,
            levels=dict(levels),
            levelNumbers=dict(level_numbers),
        )

    def details(self, task: dict[str, Any]) -> list[DetailView]:
        details: list[DetailView] = []
        envelopes = self.envelopes_for_task(task)
        _, numbers = self._numbered_items(task, envelopes=envelopes)
        for envelope in envelopes:
            for check in envelope.checks:
                details.append(DetailView.from_check(check, numbers[check.key]))
        return details

    def detail(self, task: dict[str, Any], key: str) -> DetailView:
        envelopes = self.envelopes_for_task(task)
        _, numbers = self._numbered_items(task, envelopes=envelopes)
        for envelope in envelopes:
            for check in envelope.checks:
                if check.key == key:
                    return DetailView.from_check(check, numbers[key])
        raise KeyError(key)

    def coverage(self, task: dict[str, Any]) -> list[CoverageView]:
        return [CoverageView.from_envelope(envelope) for envelope in self.envelopes_for_task(task)]

    def reviews(self, task: dict[str, Any]) -> list[dict[str, Any]]:
        decisions = []
        for envelope in self.envelopes_for_task(task):
            for review in envelope.reviews:
                decisions.append(review.to_dict())
        return decisions
