"""Explicit extraction workbench queries and confirmation decisions."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from presentation.extraction_view import (
    ExtractionRecordView,
    ExtractionSourceView,
    ExtractionTaskView,
)

from .query_service import QueryService


def _first(query: dict[str, Any], key: str, default: str = "") -> str:
    value = query.get(key, default)
    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else default
    return str(value or default)


class ExtractionService:
    """Build explicit extraction views from canonical extraction task data."""

    def __init__(self, *, current_version: str = "", timestamp: str | None = None) -> None:
        self.current_version = current_version
        self.timestamp = timestamp
        self.query_service = QueryService(current_version=current_version)

    @staticmethod
    def _table_statements(source: dict[str, Any]) -> dict[str, str]:
        return {
            str(table.get("id") or ""): str(table.get("statement_type") or "")
            for table in source.get("generic_tables") or []
        }

    @staticmethod
    def _raw_records(
        source: dict[str, Any], key: str, statuses: tuple[str, ...]
    ) -> list[dict[str, Any]]:
        return [
            dict(item)
            for item in source.get(key) or []
            if isinstance(item, dict) and str(item.get("status") or "") in statuses
        ]

    def _records_for_source(self, source: dict[str, Any]) -> list[ExtractionRecordView]:
        reviews = {
            str(item.get("id") or ""): dict(item)
            for item in source.get("extraction_reviews") or []
            if isinstance(item, dict)
        }
        record_reviews = {
            str(item.get("id") or ""): dict(item["review"])
            for item in (
                list(source.get("extractions") or []) + list(source.get("pending_items") or [])
            )
            if isinstance(item, dict) and isinstance(item.get("review"), dict)
        }
        records: list[ExtractionRecordView] = []
        statements = self._table_statements(source)
        cells = [
            item for item in source.get("generic_amount_cells") or []
            if isinstance(item, dict)
        ]
        if cells:
            for cell in cells:
                record_id = f"{cell.get('table_id')}-{cell.get('row')}-{cell.get('column')}"
                review = reviews.get(record_id) or record_reviews.get(record_id)
                period = dict(cell.get("period") or {})
                records.append(ExtractionRecordView(
                    id=record_id,
                    sourceId=str(source.get("id") or ""),
                    sourceName=str(source.get("name") or ""),
                    source={"id": str(source.get("id") or ""), "name": str(source.get("name") or "")},
                    rawSubject=str(cell.get("label") or ""),
                    standardConcept=str(cell.get("concept_name") or cell.get("concept_id") or ""),
                    rawAmount=str(cell.get("raw_amount") or ""),
                    normalizedValue=cell.get("value"),
                    statement=statements.get(str(cell.get("table_id") or ""), ""),
                    period=str(period.get("year") or ""),
                    scope=str(cell.get("scope") or "unknown"),
                    currency=str(cell.get("currency") or ""),
                    unit=str(cell.get("unit") or ""),
                    noteReference="",
                    page=cell.get("page"),
                    location=f"generic-table:{cell.get('table_id')}:row:{cell.get('row')}:column:{cell.get('column')}",
                    method=str(cell.get("method") or ""),
                    confidence=float(cell.get("confidence") or 0),
                    status=(
                        str(review.get("decision") or "")
                        if isinstance(review, dict) and review.get("decision")
                        else ("extracted" if cell.get("status") == "bound" else "review_required")
                    ),
                    matchBasis="通用表格语义绑定",
                    conceptCandidates=[],
                    pendingReasons=list(cell.get("reasons") or []),
                    evidence={
                        "text": f"{cell.get('label') or ''} {cell.get('raw_amount') or ''}".strip(),
                        "confidence": cell.get("confidence"),
                        "bbox": cell.get("bbox"),
                        "period": period,
                    },
                    review=review,
                ))
            return records
        raw_records = [
            *self._raw_records(source, "extractions", ("confirmed", "extracted", "rejected")),
            *self._raw_records(source, "pending_items", ("review_required", "待确认")),
        ]
        for item in raw_records:
            record_id = str(item.get("id") or "")
            review = reviews.get(record_id) or item.get("review")
            if isinstance(review, dict) and review.get("decision"):
                item["status"] = review["decision"]
            records.append(ExtractionRecordView(
                id=record_id,
                sourceId=str(item.get("source_id") or source.get("id") or ""),
                sourceName=str(item.get("source_name") or source.get("name") or ""),
                source={"id": str(source.get("id") or ""), "name": str(source.get("name") or "")},
                rawSubject=str(item.get("raw_subject") or ""),
                standardConcept=str(item.get("standard_concept") or ""),
                rawAmount=str(item.get("raw_amount") or ""),
                normalizedValue=item.get("normalized_value"),
                statement=str(item.get("statement") or ""),
                period=str(item.get("period") or ""),
                scope=str(item.get("scope") or ""),
                currency=str(item.get("currency") or ""),
                unit=str(item.get("unit") or ""),
                noteReference=str(item.get("note_reference") or ""),
                page=item.get("page"),
                location=str(item.get("location") or ""),
                method=str(item.get("method") or ""),
                confidence=float(item.get("confidence") or 0),
                status=str(item.get("status") or ""),
                matchBasis=str(item.get("match_basis") or ""),
                conceptCandidates=list(item.get("concept_candidates") or []),
                pendingReasons=list(item.get("pending_reasons") or []),
                evidence=dict(item.get("evidence") or {}),
                review=dict(review) if isinstance(review, dict) else None,
            ))
        return records

    def task_view(self, task: dict[str, Any]) -> ExtractionTaskView:
        sources: list[ExtractionSourceView] = []
        records: list[ExtractionRecordView] = []
        for source in task.get("files") or []:
            envelope = self.query_service.envelope_for_source(source)
            sources.append(ExtractionSourceView(
                id=str(source.get("id") or ""),
                name=str(source.get("name") or ""),
                company=str(source.get("company") or ""),
                year=str(source.get("year") or ""),
                status=str(source.get("status") or ""),
                pages=source.get("pages"),
                error=str(source.get("error") or ""),
                qualityReport=dict(source.get("quality_report") or {}),
                candidateRegions=list(source.get("candidate_regions") or []),
                navigation=dict(source.get("navigation") or {}),
                catalog=list(envelope.catalog),
            ))
            records.extend(self._records_for_source(source))
        statuses: dict[str, int] = {}
        for record in records:
            statuses[record.status] = statuses.get(record.status, 0) + 1
        return ExtractionTaskView(
            taskId=str(task.get("id") or ""),
            status=str(task.get("status") or ""),
            created=str(task.get("created") or ""),
            updated=str(task.get("updated") or ""),
            generatedVersion=str(task.get("generated_version") or "未知"),
            currentVersion=str(task.get("current_version") or self.current_version or "未知"),
            parentTaskId=task.get("parent_task_id"),
            sources=sources,
            records=records,
            summary={"recordCount": len(records), "byStatus": statuses},
        )

    def records(
        self,
        task: dict[str, Any],
        query: dict[str, Any] | None = None,
        *,
        pending: bool = False,
    ) -> list[dict[str, Any]]:
        query = query or {}
        records = [record.to_dict() for record in self.task_view(task).records]
        if pending:
            records = [
                record for record in records
                if record["status"] in ("review_required", "待确认")
            ]
        for field, attr in (
            ("status", "status"),
            ("statement", "statement"),
            ("period", "period"),
            ("scope", "scope"),
            ("method", "method"),
            ("source_id", "sourceId"),
        ):
            selected = _first(query, field)
            if selected:
                records = [
                    record for record in records
                    if str(record.get(attr) or "") == selected
                ]
        search = _first(query, "q").strip().lower()
        if search:
            records = [
                record for record in records
                if search in " ".join(str(record.get(key) or "") for key in (
                    "id", "rawSubject", "standardConcept", "rawAmount", "statement",
                    "sourceName", "location",
                )).lower()
            ]
        return records

    def detail(self, task: dict[str, Any], key: str) -> dict[str, Any]:
        for record in self.task_view(task).records:
            if record.key == key or record.id == key:
                return record.to_dict()
        raise KeyError(key)

    def save_confirmation(
        self,
        source: dict[str, Any],
        *,
        record_id: str,
        decision: str,
        reviewer: str,
        reason: str,
        changes: dict[str, Any],
    ) -> dict[str, Any]:
        if decision not in ("confirmed", "rejected"):
            raise ValueError("确认决定必须为 confirmed 或 rejected")
        reviewer = str(reviewer or "").strip()
        reason = str(reason or "").strip()
        if not reviewer or not reason:
            raise ValueError("复核人和原因不能为空")
        record = next(
            (
                item for item in self.task_view({"id": "", "files": [source]}).records
                if item.id == record_id
            ),
            None,
        )
        if record is None:
            raise FileNotFoundError("提取记录不存在")
        before = {key: getattr(record, key, None) for key in changes}
        review = {
            "decision": decision,
            "before": before,
            "after": dict(changes),
            "reason": reason,
            "reviewer": reviewer,
            "time": self.timestamp or datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        stored = [
            item for item in source.get("extraction_reviews") or []
            if isinstance(item, dict) and str(item.get("id") or "") != record_id
        ]
        stored.append({"id": record_id, **review})
        source["extraction_reviews"] = stored
        result = record.to_dict()
        result["review"] = review
        result["status"] = decision
        return result


__all__ = ["ExtractionService"]
