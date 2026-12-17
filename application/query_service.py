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


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _count(value: Any) -> int:
    number = _safe_int(value)
    return number if number is not None else 0


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)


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


def _main_statement_catalog(tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries: dict[tuple[str, str, str], dict[str, Any]] = {}
    for table in tables:
        if str(table.get("context_kind") or "") != "main_statement":
            continue
        title = re.sub(r"\s+", " ", str(table.get("title") or "")).strip()
        if not title:
            continue
        statement = str(table.get("statement_type") or "未知表格")
        scope = str(table.get("scope") or "unknown")
        key = (statement, title, scope)
        entry = entries.setdefault(key, {
            "name": statement,
            "title": title,
            "statement_type": statement,
            "scope": scope,
            "scopes": set(),
            "years": set(),
            "currency": str(table.get("currency") or ""),
            "unit": str(table.get("unit") or ""),
            "table_count": 0,
            "table_ids": [],
        })
        entry["table_count"] += 1
        table_id = str(table.get("id") or "")
        if table_id:
            entry["table_ids"].append(table_id)
        if scope not in {"", "unknown"}:
            entry["scopes"].add(scope)
        for column in table.get("columns") or []:
            column_scope = str(column.get("scope") or "")
            if column_scope not in {"", "unknown", "reference"}:
                entry["scopes"].add(column_scope)
            period = column.get("period") or {}
            if period.get("year"):
                entry["years"].add(str(period["year"]))
    result = []
    for entry in entries.values():
        entry["scopes"] = sorted(entry["scopes"])
        entry["years"] = sorted(entry["years"], reverse=True)
        result.append(entry)
    return result


def _level_completeness(
    level: str,
    raw: dict[str, Any],
    *,
    main_statement_table_count: int,
    source_note_table_count: int,
    note_fact_count: int,
    main_note_reference_count: int,
) -> dict[str, Any]:
    candidates = _count(raw.get("candidates") or raw.get("generated"))
    generated = _count(raw.get("generated"))
    passed = _count(raw.get("passed"))
    failed = _count(raw.get("failed"))
    not_verifiable = _count(raw.get("not_verifiable"))
    not_applicable = _count(raw.get("not_applicable"))
    reference_not_applicable = _count(raw.get("reference_not_applicable"))
    source_not_disclosed = _count(raw.get("source_not_disclosed"))
    candidate_ambiguous = _count(raw.get("candidate_ambiguous"))
    checked = passed + failed
    deterministically_resolved = (
        checked + reference_not_applicable + source_not_disclosed
    )
    # ``not_applicable`` is a skip-domain counter (for example a note total
    # with only one component).  It is not one of the generated check
    # candidates, so conservation is checked within the check domain.
    accounted = (
        passed + failed + not_verifiable + candidate_ambiguous
        + reference_not_applicable + source_not_disclosed
    )
    empty_reason = ""
    if candidates == 0:
        if level == "L1":
            empty_reason = (
                "未识别到主表，无法形成 L1 合计候选"
                if main_statement_table_count == 0
                else "已识别主表，但未形成可计算的主表合计/小计候选"
            )
        elif level == "L2":
            if source_note_table_count == 0:
                empty_reason = "附注表未恢复，无法形成 L2 主表附注需求"
            elif note_fact_count == 0:
                empty_reason = "附注表已恢复，但未生成可核对的附注事实"
            elif main_note_reference_count == 0:
                empty_reason = "主表未识别到附注引用"
            else:
                empty_reason = "已提取主表附注引用，但没有可定位的 L2 需求"
        else:
            if source_note_table_count == 0:
                empty_reason = "附注表未恢复，无法形成 L3 附注内部候选"
            elif note_fact_count == 0:
                empty_reason = "附注表已恢复，但未生成附注事实"
            else:
                empty_reason = "附注表已有事实，但未识别到合计/小计候选"
    return {
        "candidates": candidates,
        "generated": generated,
        "checked_count": checked,
        "passed": passed,
        "failed": failed,
        "not_verifiable": not_verifiable,
        "not_applicable": not_applicable,
        "reference_not_applicable": reference_not_applicable,
        "source_not_disclosed": source_not_disclosed,
        "candidate_ambiguous": candidate_ambiguous,
        "check_coverage": _rate(checked, candidates),
        "execution_coverage": _rate(deterministically_resolved, candidates),
        "pass_rate": _rate(passed, checked),
        "state_conserved": candidates == accounted,
        "accounted_total": accounted,
        "component_sources": dict(raw.get("component_sources") or {}),
        "gaps_by_reason": dict(raw.get("gaps_by_reason") or {}),
        "conclusions": dict(raw.get("conclusions") or {}),
        "empty_reason": empty_reason,
    }


def build_analysis_completeness(
    source: dict[str, Any],
    envelope: UnifiedResultEnvelope | dict[str, Any],
) -> dict[str, Any]:
    """Project extraction, structure and verification evidence for the GUI."""

    generic = _as_dict(source.get("generic_extraction"))
    generic_diag = _as_dict(generic.get("diagnostics"))
    generic_counts = _as_dict(generic.get("counts"))
    grid = _as_dict(generic_diag.get("grid"))
    structure = _as_dict(generic_diag.get("document_structure"))
    source_diag = _as_dict(source.get("diagnostics"))
    note_diag = _as_dict(source_diag.get("note_fact_producer"))
    coverage = _as_dict(
        envelope.get("coverage")
        if isinstance(envelope, dict)
        else getattr(envelope, "coverage", None)
    )
    table_relations = _as_dict(coverage.get("table_relations"))
    verification = _as_dict(coverage.get("verification"))
    raw_levels = _as_dict(verification.get("levels"))
    generic_tables = [
        item for item in _as_list(source.get("generic_tables"))
        if isinstance(item, dict)
    ]

    source_table_count = _count(
        grid.get("source_table_count")
        or generic_counts.get("tables")
        or len(generic_tables)
    )
    recovered_table_count = _count(
        grid.get("tables_recovered") or len(generic_tables)
    )
    rejected_table_count = max(0, source_table_count - recovered_table_count)
    context_counts = _as_dict(grid.get("table_context_counts"))
    main_statement_table_count = sum(
        str(table.get("context_kind") or "") == "main_statement"
        for table in generic_tables
    )
    note_tables = [
        table for table in generic_tables
        if str(table.get("context_kind") or "") in {"note", "note_continuation"}
        or str(table.get("statement_type") or "") == "附注"
    ]
    source_note_table_count = _count(
        note_diag.get("source_note_table_count") or len(note_tables)
    )
    recovered_note_table_count = _count(
        note_diag.get("recovered_note_table_count")
        or note_diag.get("note_table_count")
        or len(note_tables)
    )
    note_table_count = _count(
        note_diag.get("note_table_count") or len(note_tables)
    )
    note_fact_count = _count(
        note_diag.get("note_fact_count")
        or table_relations.get("note_fact_count")
    )
    context_bound_table_count = sum(
        bool(table.get("context_path")) for table in generic_tables
    )
    source_grid_table_count = sum(
        bool(table.get("source_grid")) for table in generic_tables
    )
    merged_cell_count = 0
    merged_table_ids: set[str] = set()
    empty_table_count = 0
    for table in generic_tables:
        table_id = str(table.get("id") or "")
        if not any(
            str(cell.get("text") or "").strip()
            for row in table.get("source_grid") or []
            for cell in row.get("cells") or []
        ):
            empty_table_count += 1
        for row in table.get("source_grid") or []:
            for cell in row.get("cells") or []:
                if (
                    _count(cell.get("grid_span")) > 1
                    or bool(cell.get("v_merge"))
                ):
                    merged_cell_count += 1
                    if table_id:
                        merged_table_ids.add(table_id)
    heading_count = _count(
        structure.get("heading_count")
        or note_diag.get("structure_note_heading_count")
        or _count(structure.get("note_heading_count"))
        + _count(structure.get("note_continuation_count"))
    )
    multi_level_heading_count = _count(
        structure.get("multi_level_heading_count")
    )
    numbered_heading_count = _count(
        structure.get("numbered_heading_count")
    )
    generic_amount_count = _count(
        generic_counts.get("amount_cells") or generic_diag.get("amount_cells")
    )
    generic_fact_count = _count(
        generic_counts.get("facts") or generic_diag.get("facts")
    )
    generic_pending_count = _count(
        generic_counts.get("pending_items")
        or generic_diag.get("pending_cells")
    )
    generic_projection_loss = max(
        0, generic_amount_count - generic_fact_count - generic_pending_count
    )
    note_alignment = _as_dict(note_diag.get("amount_projection_alignment"))
    note_amount_count = _count(
        note_alignment.get("amount_cell_count")
        or note_alignment.get("projected_amount_count")
    )
    note_pending_count = _count(note_diag.get("pending_count"))
    note_projection_loss = max(
        0, note_amount_count - note_fact_count - note_pending_count
    )
    main_note_reference_count = _count(
        table_relations.get("main_note_reference_count")
    )
    main_note = {
        "reference_count": main_note_reference_count,
        "relation_row_count": _count(
            table_relations.get("main_note_relation_row_count")
        ),
        "resolved_count": _count(
            table_relations.get("main_note_resolved_count")
        ),
        "resolved_relation_row_count": _count(
            table_relations.get("main_note_resolved_relation_row_count")
        ),
        "ambiguous_count": _count(
            table_relations.get("main_note_ambiguous_count")
        ),
        "ambiguous_relation_row_count": _count(
            table_relations.get("main_note_ambiguous_relation_row_count")
        ),
        "missing_count": _count(
            table_relations.get("main_note_missing_count")
        ),
        "missing_relation_row_count": _count(
            table_relations.get("main_note_missing_relation_row_count")
        ),
        "checked_count": _count(
            table_relations.get("main_note_checked_count")
        ),
        "passed_count": _count(
            table_relations.get("main_note_passed_count")
        ),
        "failed_count": _count(
            table_relations.get("main_note_failed_count")
        ),
        "not_verifiable_count": _count(
            table_relations.get("main_note_not_verifiable_count")
        ),
        "check_coverage": table_relations.get("main_note_check_coverage"),
        "pass_rate": table_relations.get("main_note_pass_rate"),
    }
    levels = {
        level: _level_completeness(
            level,
            _as_dict(raw_levels.get(level)),
            main_statement_table_count=main_statement_table_count,
            source_note_table_count=source_note_table_count,
            note_fact_count=note_fact_count,
            main_note_reference_count=main_note_reference_count,
        )
        for level in ("L1", "L2", "L3")
    }
    main_totals = {
        "candidate_count": _count(
            table_relations.get("table_total_candidate_count")
        ),
        "checked_count": _count(
            table_relations.get("table_total_checked_count")
        ),
        "passed_count": _count(
            table_relations.get("table_total_passed_count")
        ),
        "failed_count": _count(
            table_relations.get("table_total_failed_count")
        ),
        "not_verifiable_count": _count(
            table_relations.get("table_total_not_verifiable_count")
        ),
        "candidate_ambiguous_count": _count(
            table_relations.get("table_total_candidate_ambiguous_count")
        ),
        "check_coverage": table_relations.get("table_total_check_coverage"),
        "pass_rate": table_relations.get("table_total_pass_rate"),
    }
    note_totals = {
        "candidate_count": _count(
            table_relations.get("note_sum_candidate_count")
        ),
        "checked_count": _count(
            table_relations.get("note_sum_checked_count")
        ),
        "passed_count": _count(
            table_relations.get("note_sum_passed_count")
        ),
        "failed_count": _count(
            table_relations.get("note_sum_failed_count")
        ),
        "not_verifiable_count": _count(
            table_relations.get("note_sum_not_verifiable_count")
        ),
        "candidate_ambiguous_count": levels["L3"]["candidate_ambiguous"],
        "check_coverage": table_relations.get("note_sum_check_coverage"),
        "pass_rate": table_relations.get("note_sum_pass_rate"),
    }
    state_conserved = all(
        levels[level]["state_conserved"] for level in ("L1", "L2", "L3")
    )
    semantic_table_count = main_statement_table_count + note_table_count
    return {
        "source_format": str(grid.get("source_format") or ""),
        "source_table_count": source_table_count,
        "recovered_table_count": recovered_table_count,
        "rejected_table_count": rejected_table_count,
        "empty_table_count": empty_table_count,
        "table_reason_counts": _as_dict(grid.get("rejection_reasons")),
        "table_context_counts": context_counts,
        "main_statement_table_count": main_statement_table_count,
        "source_note_table_count": source_note_table_count,
        "recovered_note_table_count": recovered_note_table_count,
        "note_table_count": note_table_count,
        "unknown_table_count": _count(
            context_counts.get("unknown") or structure.get("unknown_table_count")
        ),
        "context_bound_table_count": context_bound_table_count,
        "source_grid_table_count": source_grid_table_count,
        "merged_cell_count": merged_cell_count,
        "merged_table_count": len(merged_table_ids),
        "heading_count": heading_count,
        "multi_level_heading_count": multi_level_heading_count,
        "numbered_heading_count": numbered_heading_count,
        "note_heading_count": _count(structure.get("note_heading_count")),
        "note_continuation_count": _count(
            structure.get("note_continuation_count")
        ),
        "main_statement_titles": list(
            structure.get("main_statement_titles") or []
        ),
        "note_section_titles": list(
            structure.get("note_section_titles") or []
        ),
        "main_statements": _main_statement_catalog(generic_tables),
        "source_row_count": _count(
            grid.get("source_row_count")
        ),
        "source_cell_count": _count(
            grid.get("source_cell_count")
        ),
        "amount_cell_count": generic_amount_count,
        "bound_cell_count": _count(
            generic_diag.get("bound_cells")
            or generic_counts.get("bound_cells")
        ),
        "pending_cell_count": generic_pending_count,
        "generic_fact_count": generic_fact_count,
        "final_fact_count": _count(coverage.get("fact_count")),
        "note_fact_count": note_fact_count,
        "main_fact_count": _count(table_relations.get("main_fact_count")),
        "pending_count": _count(coverage.get("pending_count")),
        "column_projection": {
            "generic_amount_cells": generic_amount_count,
            "generic_facts": generic_fact_count,
            "generic_pending": generic_pending_count,
            "generic_unaccounted": generic_projection_loss,
            "note_amount_cells": note_amount_count,
            "note_facts": note_fact_count,
            "note_pending": note_pending_count,
            "note_unaccounted": note_projection_loss,
            "consistent": (
                generic_projection_loss == 0 and note_projection_loss == 0
            ),
        },
        "main_note": main_note,
        "main_totals": main_totals,
        "note_totals": note_totals,
        "levels": levels,
        "gap_reasons": _as_dict(verification.get("gap_reasons")),
        "state_domains": _as_dict(table_relations.get("state_domains")),
        "summary": {
            "tables_complete": (
                source_table_count > 0
                and recovered_table_count == source_table_count
            ),
            "titles_complete": heading_count > 0,
            "context_bound": (
                semantic_table_count > 0
                and context_bound_table_count >= semantic_table_count
            ),
            "data_projection_complete": (
                generic_projection_loss == 0 and note_projection_loss == 0
            ),
            "main_totals_detected": main_totals["candidate_count"] > 0,
            "note_totals_detected": (
                note_table_count > 0 and note_totals["candidate_count"] > 0
            ),
            "main_note_linked": (
                main_note["relation_row_count"] > 0
                and main_note["resolved_count"] > 0
            ),
            "levels_computed": all(
                levels[level]["checked_count"] > 0
                for level in ("L1", "L2", "L3")
            ),
            "state_conserved": state_conserved,
        },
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
            completeness = dict(source.get("analysis_completeness") or {})
            if not completeness:
                completeness = build_analysis_completeness(source, envelope)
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
                analysisCompleteness=completeness,
            ))
            coverage.append(CoverageView.from_envelope(
                envelope,
                analysis_completeness=completeness,
            ))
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
