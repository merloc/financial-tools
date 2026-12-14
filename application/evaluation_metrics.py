"""Compute stable batch metrics from canonical task results only.

This module never reads source documents, runs OCR or calls the extraction
pipeline.  Inputs are the persisted task source projection and the canonical
UnifiedResultEnvelope.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from typing import Any, Iterable

from audit_core.contracts.audit_api import (
    FILE_METRIC_NAMES,
    METRIC_NAMES,
    MetricValue,
    ReconciliationFileResult,
)
from audit_core.contracts.results import UnifiedResultEnvelope


MAIN_STATEMENTS = (
    "资产负债表", "利润表", "现金流量表", "收入表", "全面收入表",
    "股东权益变动表", "所有者权益变动表",
)
REVIEW_CONCLUSIONS = {"待人工复核", "待复核", "无法核对"}
METRIC_DEFINITION_VERSION = 1


def _metric(
    name: str,
    value: int | float | bool | str | None,
    *,
    unit: str = "",
    numerator: int | float | None = None,
    denominator: int | float | None = None,
    status: str = "ok",
) -> MetricValue:
    return MetricValue(
        name=name,
        value=value,
        unit=unit,
        numerator=numerator,
        denominator=denominator,
        status=status,
        definition_version=METRIC_DEFINITION_VERSION,
    )


def _rate(
    name: str,
    numerator: int | float,
    denominator: int | float,
    *,
    unit: str = "",
) -> MetricValue:
    if denominator == 0:
        return _metric(
            name, None, unit=unit, numerator=numerator, denominator=denominator,
            status="not_applicable",
        )
    return _metric(
        name, round(float(numerator) / float(denominator), 6),
        unit=unit, numerator=numerator, denominator=denominator,
    )


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return list(value or []) if isinstance(value, (list, tuple, set)) else []


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _page_count(source: dict[str, Any], envelope: UnifiedResultEnvelope | None) -> int | None:
    diagnostics = _dict(source.get("diagnostics"))
    input_info = _dict(diagnostics.get("input"))
    quality = _dict(source.get("quality_report"))
    value = (
        source.get("pages")
        or input_info.get("page_count")
        or quality.get("pages_read")
        or (_dict(envelope.source).get("pages") if envelope else None)
    )
    return _int(value, 0) if value not in (None, "") else None


def _duration(source: dict[str, Any]) -> float:
    diagnostics = _dict(source.get("diagnostics"))
    timings = _dict(diagnostics.get("timings"))
    return round(_float(timings.get("source_total_seconds")), 6)


def _quality(source: dict[str, Any]) -> dict[str, Any]:
    return _dict(source.get("quality_report"))


def _page_details(source: dict[str, Any]) -> list[dict[str, Any]]:
    return [_dict(item) for item in _list(_quality(source).get("page_details"))]


def _generic_diagnostics(source: dict[str, Any]) -> dict[str, Any]:
    diagnostics = _dict(source.get("diagnostics"))
    return _dict(diagnostics.get("generic_extraction"))


def _generic_counts(source: dict[str, Any]) -> dict[str, Any]:
    return _dict(_dict(source.get("generic_extraction")).get("counts"))


def _cells(source: dict[str, Any]) -> list[dict[str, Any]]:
    return [_dict(item) for item in _list(source.get("generic_amount_cells"))]


def _has_reason(cell: dict[str, Any], reason: str) -> bool:
    return reason in {str(item) for item in _list(cell.get("reasons"))}


def _period_bound(cell: dict[str, Any]) -> bool:
    period = _dict(cell.get("period"))
    return bool(period.get("year") or period.get("as_of") or period.get("start_date")
                or period.get("end_date"))


def _main_statement_types(source: dict[str, Any], envelope: UnifiedResultEnvelope | None) -> list[str]:
    values: list[str] = []
    for item in _list(source.get("generic_statement_sections")):
        name = str(_dict(item).get("statement_type") or "").strip()
        if name and name not in {"未知表格", "附注"}:
            values.append(name)
    for item in _list(source.get("generic_tables")):
        name = str(_dict(item).get("statement_type") or "").strip()
        if name and name not in {"未知表格", "附注"}:
            values.append(name)
    if envelope:
        for item in envelope.catalog:
            name = str(_dict(item).get("name") or "").strip()
            if name and name not in {"未知表格", "附注"}:
                values.append(name)
    return sorted({item for item in values if item in MAIN_STATEMENTS or item})


def _organizer(source: dict[str, Any], envelope: UnifiedResultEnvelope | None) -> dict[str, Any]:
    envelope_value = _dict(
        _dict(envelope.diagnostics if envelope else {}).get("organizer")
    )
    if envelope_value:
        return envelope_value
    diagnostics = _dict(source.get("diagnostics"))
    value = _dict(diagnostics.get("organizer"))
    if value:
        return value
    return {}


def _note_diagnostics(source: dict[str, Any], envelope: UnifiedResultEnvelope | None) -> dict[str, Any]:
    diagnostics = _dict(source.get("diagnostics"))
    note = _dict(diagnostics.get("note_fact_producer"))
    if note:
        return note
    return _dict(_dict(envelope.diagnostics if envelope else {}).get("note_fact_producer"))


def _source_bytes(source: dict[str, Any]) -> int | None:
    diagnostics = _dict(source.get("diagnostics"))
    value = _dict(diagnostics.get("input")).get("size_bytes")
    return _int(value) if value not in (None, "") else None


def _source_sha256(source: dict[str, Any], envelope: UnifiedResultEnvelope | None) -> str:
    diagnostics = _dict(source.get("diagnostics"))
    input_info = _dict(diagnostics.get("input"))
    return str(
        source.get("sha256")
        or input_info.get("sha256")
        or (_dict(envelope.source).get("sha256") if envelope else "")
        or ""
    )


def _normalize_for_fingerprint(value: Any) -> Any:
    """Drop volatile values while retaining canonical audit evidence."""
    if isinstance(value, list):
        return [_normalize_for_fingerprint(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _normalize_for_fingerprint(item)
            for key, item in value.items()
            if str(key) not in {
                "task_id", "created", "updated", "time", "started_at", "finished_at",
                "duration", "duration_seconds", "path", "stored",
            }
        }
    return value


def stable_result_fingerprint(envelope: UnifiedResultEnvelope | None) -> str:
    """Return a deterministic fingerprint that ignores task/run identities."""
    if envelope is None:
        return ""
    facts = []
    for item in envelope.facts:
        fact = _dict(item)
        facts.append({
            key: _normalize_for_fingerprint(fact.get(key))
            for key in (
                "id", "document_sha256", "raw_amount", "value", "page", "location",
                "entity", "scope", "concept_id", "period", "measure_role", "currency",
                "unit", "source_type", "source_path", "method", "confidence", "evidence",
            )
        })
    checks = []
    for check in envelope.checks:
        payload = check.to_dict()
        checks.append({
            key: _normalize_for_fingerprint(payload.get(key))
            for key in (
                "display_id", "kind", "category", "scope", "period", "title",
                "description", "formula", "calculated", "disclosed", "difference",
                "conclusion", "severity", "confidence", "evidence", "coverage",
                "currency", "unit", "candidates", "resolution_status", "metadata",
            )
        })
    coverage_payload = _normalize_for_fingerprint(envelope.coverage)
    for item in coverage_payload.get("reconciliation_items") or []:
        if isinstance(item, dict):
            # Check keys are already fingerprinted in the canonical checks list;
            # their source prefix would otherwise leak run identity here.
            item.pop("check_keys", None)
    payload = {
        "facts": sorted(facts, key=_json_text),
        "checks": sorted(checks, key=_json_text),
        "catalog": _normalize_for_fingerprint(envelope.catalog),
        "coverage": coverage_payload,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class MetricEvaluator:
    """Evaluate file and run metrics from canonical, already-produced data."""

    def file_metrics(
        self,
        source: dict[str, Any],
        envelope: UnifiedResultEnvelope | None = None,
        *,
        status: str | None = None,
    ) -> dict[str, MetricValue]:
        envelope = envelope or (
            UnifiedResultEnvelope.from_dict(source["result_envelope"])
            if isinstance(source.get("result_envelope"), dict) else None
        )
        pages = _page_count(source, envelope)
        quality = _quality(source)
        page_details = _page_details(source)
        generic = _generic_diagnostics(source)
        counts = _generic_counts(source)
        generic_full = _dict(source.get("generic_extraction"))
        generic_inner = _dict(generic_full.get("diagnostics"))
        binding = _dict(generic.get("fact_binding") or generic_inner.get("fact_binding"))
        ocr_decisions = _dict(_dict(generic.get("ocr_plan")).get("decisions"))
        cells = _cells(source)
        organizer = _organizer(source, envelope)
        note = _note_diagnostics(source, envelope)
        table_relations = _dict(organizer.get("table_relations"))
        table_summary = _dict(table_relations.get("summary"))
        checks = list(envelope.checks) if envelope else []
        envelope_facts = [_dict(item) for item in envelope.facts] if envelope else []
        coverage_payload = _dict(envelope.coverage) if envelope else {}
        readiness = _dict(coverage_payload.get("fact_readiness"))
        rule_summary = _dict(coverage_payload.get("reconciliation_summary"))
        rule_execution = _dict(rule_summary.get("execution_status_counts"))
        rule_implementation = _dict(rule_summary.get("implementation_status_counts"))
        conclusion_counts = Counter(
            check.effective_conclusion or check.conclusion or "未判定" for check in checks
        )

        methods = _dict(quality.get("methods"))
        if not methods and page_details:
            methods = dict(Counter(str(item.get("method") or "unknown") for item in page_details))
        ocr_methods = {"ocr", "region-ocr", "target-ocr", "pdf-text+ocr-fusion"}
        native_count = sum(
            _int(item.get("native_numeric_tokens", item.get("numeric_tokens")))
            for item in page_details
        )
        ocr_count = sum(
            _int(item.get("ocr_numeric_tokens")) for item in page_details
        )
        navigation = _dict(source.get("navigation"))
        ocr_payload = _dict(navigation.get("ocr"))
        attempts = _list(ocr_payload.get("attempts"))
        if not attempts:
            attempts = _list(_dict(_dict(quality.get("navigation")).get("ocr")).get("attempts"))
        accepted_attempts = [item for item in attempts if _dict(item).get("after") is not None]
        skipped_ocr = _list(ocr_payload.get("skipped"))
        ocr_numeric_gain = sum(
            _int(_dict(item).get("after")) - _int(_dict(item).get("before"))
            for item in attempts
        )
        plan = _dict(quality.get("ocr_plan"))
        plan_requests = [_dict(item) for item in _list(plan.get("requests"))]
        plan_executed = [_dict(item) for item in _list(plan.get("executed"))]
        plan_failed = [_dict(item) for item in _list(plan.get("failed"))]
        plan_skipped = [_dict(item) for item in _list(plan.get("skipped"))]
        ocr_numeric_gain += sum(
            _int(_dict(item.get("diagnostic")).get("accepted_numeric_tokens"))
            for item in plan_executed
        )
        attempted_pages = set()
        attempted = _list(ocr_payload.get("attempted_pages"))
        for item in attempts:
            page = _dict(item).get("page")
            if page is not None:
                attempted_pages.add(page)
        for page in attempted:
            if page is not None:
                attempted_pages.add(page)
        for item in [*plan_requests, *plan_executed, *plan_failed]:
            if item.get("page") is not None:
                attempted_pages.add(item["page"])
        if not attempted_pages:
            attempted_pages.update(_list(quality.get("ocr_attempted_pages")))

        numeric_pages = sum(_int(item.get("numeric_tokens")) > 0 for item in page_details)
        labels_without_amount = sum(
            _int(item.get("cjk_characters")) >= 30 and _int(item.get("numeric_tokens")) == 0
            for item in page_details
        )
        source_conflict_count = sum(_has_reason(cell, "source_conflict") for cell in cells)
        if source_conflict_count == 0:
            source_conflict_count = sum(
                bool(item.get("ocr_conflicts")) for item in page_details
            )
        image_dominated_pages = sum(
            bool(item.get("image_dominated")) for item in page_details
        )
        low_confidence_pages = len(_list(quality.get("low_confidence_pages")))

        amount_cells = _int(generic.get("amount_cells")) or _int(counts.get("amount_cells")) or len(cells)
        bound_cells = _int(generic.get("bound_cells"))
        if generic.get("bound_cells") is None:
            bound_cells = sum(str(cell.get("status") or "") == "bound" for cell in cells)
        pending_cells = _int(generic.get("pending_cells")) or _int(counts.get("pending_items"))
        concept_unknown = sum(
            _has_reason(cell, "concept_unknown") or not str(cell.get("concept_id") or "").strip()
            for cell in cells
        )
        low_confidence_cells = sum(_has_reason(cell, "low_confidence") for cell in cells)
        invalid_amount = sum(_has_reason(cell, "invalid_amount") for cell in cells)
        period_unbound = sum(_has_reason(cell, "period_unbound") or not _period_bound(cell)
                             for cell in cells)
        scope_unbound = sum(_has_reason(cell, "scope_unbound")
                            or str(cell.get("scope") or "unknown") == "unknown" for cell in cells)
        currency_unbound = sum(_has_reason(cell, "currency_unbound")
                               or not str(cell.get("currency") or "").strip() for cell in cells)
        unit_unbound = sum(_has_reason(cell, "unit_unbound")
                           or not str(cell.get("unit") or "").strip() for cell in cells)
        source_complete = sum(
            bool(str(cell.get("label") or "").strip())
            and cell.get("value") not in (None, "")
            and bool(str(cell.get("method") or "").strip())
            for cell in cells
        )
        canonical_bound_facts = 0
        contextual_role_facts = 0
        unresolved_facts = 0
        for raw_fact in envelope_facts:
            evidence = _dict(raw_fact.get("evidence"))
            concept_kind = str(evidence.get("concept_kind") or "")
            concept_id = str(raw_fact.get("concept_id") or "")
            if not concept_kind:
                if concept_id.startswith(("note-context-", "note_raw:")):
                    concept_kind = "contextual_role"
                elif concept_id and concept_id != "unknown":
                    concept_kind = "canonical"
                else:
                    concept_kind = "unresolved"
            if concept_kind == "canonical":
                canonical_bound_facts += 1
            elif concept_kind == "contextual_role":
                contextual_role_facts += 1
            else:
                unresolved_facts += 1
        total_fact_count = len(envelope_facts)
        if not readiness and envelope:
            readiness = {
                "observed_fact_count": total_fact_count,
                "structure_ready_fact_count": sum(
                    bool(_dict(item.get("readiness")).get("structure_ready"))
                    for item in envelope_facts
                ),
                "semantic_ready_fact_count": sum(
                    bool(_dict(item.get("readiness")).get("semantic_ready"))
                    for item in envelope_facts
                ),
                "rule_ready_fact_count": sum(
                    bool(_dict(item.get("readiness")).get("rule_ready"))
                    for item in envelope_facts
                ),
            }

        note_heads = _int(note.get("note_head_count"))
        note_tables = _int(note.get("note_table_count"))
        note_facts = _int(note.get("note_fact_count"))
        if note_facts == 0 and envelope:
            note_facts = sum(
                str(_dict(fact).get("source_type") or "") == "CITED_NOTE"
                for fact in envelope.facts
            )
        linked_main = _int(note.get("linked_main_fact_count"))
        main_fact_note_link_gap = organizer.get("main_fact_note_link_gap_count")
        if main_fact_note_link_gap is None:
            main_fact_note_link_gap = organizer.get("note_link_gap_count")
        main_fact_note_link_gap = _int(main_fact_note_link_gap)
        unique_note_need_unresolved = organizer.get(
            "unique_note_need_unresolved_count"
        )
        if unique_note_need_unresolved is None:
            unique_note_need_unresolved = (
                _int(table_summary.get("main_note_ambiguous_count"))
                + _int(table_summary.get("main_note_missing_count"))
            )
        unique_note_need_unresolved = _int(unique_note_need_unresolved)
        main_note_reference_count = _int(
            table_summary.get("main_note_reference_count")
        )
        relation_gap = _int(organizer.get("relation_gap_count"))
        note_checks = _int(organizer.get("note_check_count"))
        note_internal = _int(organizer.get("note_internal_check_count"))
        numeric_checks = _int(organizer.get("numeric_check_count"))
        movement_checks = _int(organizer.get("movement_check_count"))
        if envelope and not checks and organizer.get("check_count"):
            # Diagnostics remain authoritative when a future envelope omits a
            # check section; this does not re-run any calculation.
            check_count = _int(organizer.get("check_count"))
        else:
            check_count = len(checks)
        review_required = sum(
            (check.effective_conclusion or check.conclusion) in REVIEW_CONCLUSIONS
            for check in checks
        )
        fact_count = len(envelope.facts) if envelope else _int(counts.get("facts"))
        pending_total = _int(organizer.get("pending_count"))
        if pending_total == 0:
            pending_total = _int(counts.get("pending_items"))
        schema_valid = envelope is not None
        artifact_complete = bool(envelope is not None and _source_sha256(source, envelope))
        diagnostics_complete = bool(
            _dict(source.get("diagnostics")).get("input")
            and (organizer or envelope is not None)
        )
        fingerprint = stable_result_fingerprint(envelope)
        table_metric_status = "ok" if table_summary else "incomplete"

        def table_metric(name: str, *, numerator: int | None = None,
                         denominator: int | None = None) -> MetricValue:
            return _metric(
                name,
                table_summary.get(name),
                numerator=numerator,
                denominator=denominator,
                status=table_metric_status,
            )

        duration = _duration(source)
        result: dict[str, MetricValue] = {
            "page_count": (_metric("page_count", pages, status="ok") if pages is not None
                           else _metric("page_count", None, status="incomplete")),
            "processing_duration_seconds": _metric(
                "processing_duration_seconds", duration, unit="seconds",
            ),
            "document_sha256": _metric("document_sha256", _source_sha256(source, envelope)),
            "document_size_bytes": (_metric("document_size_bytes", _source_bytes(source), unit="bytes")
                                    if _source_bytes(source) is not None
                                    else _metric("document_size_bytes", None, status="incomplete")),
            "ocr_pages": _metric("ocr_pages", _int(quality.get("ocr_pages")
                                                  or source.get("ocr_pages"))),
            "ocr_attempted_pages": _metric("ocr_attempted_pages", len(attempted_pages)),
            "ocr_accepted_pages": _metric(
                "ocr_accepted_pages", len(accepted_attempts) + len(plan_executed),
            ),
            "unreadable_pages": _metric("unreadable_pages", len(_list(quality.get("unreadable_pages"))),
                                        status="ok" if page_details else "incomplete"),
            "replacement_character_pages": _metric(
                "replacement_character_pages",
                len(_list(quality.get("replacement_character_pages"))),
                status="ok" if page_details else "incomplete",
            ),
            "page_method_counts": _metric(
                "page_method_counts", _json_text(methods),
                status="ok" if methods else "incomplete",
            ),
            "table_count": _metric("table_count", _int(generic.get("tables")) or _int(counts.get("tables"))),
            "statement_section_count": _metric(
                "statement_section_count",
                _int(generic.get("sections")) or _int(counts.get("sections")),
            ),
            "main_statement_count": _metric(
                "main_statement_count", len(_main_statement_types(source, envelope)),
            ),
            "main_statement_types": _metric(
                "main_statement_types", ",".join(_main_statement_types(source, envelope)),
            ),
            "amount_cell_count": _metric("amount_cell_count", amount_cells),
            "bound_cell_count": _metric("bound_cell_count", bound_cells),
            "pending_cell_count": _metric("pending_cell_count", pending_cells),
            "bound_rate": _rate("bound_rate", bound_cells, amount_cells),
            "pending_rate": _rate("pending_rate", pending_cells, amount_cells),
            "fact_count": _metric("fact_count", fact_count),
            "observed_fact_count": _metric(
                "observed_fact_count",
                _int(readiness.get("observed_fact_count"), total_fact_count),
            ),
            "structure_ready_fact_count": _metric(
                "structure_ready_fact_count",
                _int(readiness.get("structure_ready_fact_count")),
            ),
            "semantic_ready_fact_count": _metric(
                "semantic_ready_fact_count",
                _int(readiness.get("semantic_ready_fact_count")),
            ),
            "rule_ready_fact_count": _metric(
                "rule_ready_fact_count",
                _int(readiness.get("rule_ready_fact_count")),
            ),
            "total_fact_count": _metric(
                "total_fact_count", total_fact_count,
                status="ok" if envelope else "incomplete",
            ),
            "bound_fact_count": _metric(
                "bound_fact_count", canonical_bound_facts,
                status="ok" if envelope else "incomplete",
            ),
            "canonical_binding_rate": _rate(
                "canonical_binding_rate", canonical_bound_facts, total_fact_count,
            ),
            "contextual_role_fact_count": _metric(
                "contextual_role_fact_count", contextual_role_facts,
                status="ok" if envelope else "incomplete",
            ),
            "contextual_role_rate": _rate(
                "contextual_role_rate", contextual_role_facts, total_fact_count,
            ),
            "unresolved_fact_count": _metric(
                "unresolved_fact_count", unresolved_facts,
                status="ok" if envelope else "incomplete",
            ),
            "facts_per_100_pages": _rate("facts_per_100_pages", fact_count * 100, pages or 0),
            "native_amount_token_count": _metric(
                "native_amount_token_count", native_count,
                status="ok" if page_details else "incomplete",
            ),
            "ocr_amount_token_count": _metric(
                "ocr_amount_token_count", ocr_count,
                status="ok" if page_details else "incomplete",
            ),
            "ocr_numeric_gain": _metric("ocr_numeric_gain", ocr_numeric_gain),
            "ocr_budget_exhausted_count": _metric(
                "ocr_budget_exhausted_count",
                sum(str(_dict(item).get("reason") or "").endswith("budget_exhausted")
                    for item in [*skipped_ocr, *plan_skipped]),
            ),
            "ocr_accept_rate": _rate("ocr_accept_rate", len(accepted_attempts),
                                     len(attempted_pages)),
            "numeric_page_rate": _rate("numeric_page_rate", numeric_pages, pages or 0),
            "labels_without_amount_pages": _metric(
                "labels_without_amount_pages", labels_without_amount,
                status="ok" if page_details else "incomplete",
            ),
            "image_dominated_pages": _metric(
                "image_dominated_pages", image_dominated_pages,
                status="ok" if page_details else "incomplete",
            ),
            "low_confidence_pages": _metric("low_confidence_pages", low_confidence_pages),
            "source_conflict_count": _metric("source_conflict_count", source_conflict_count),
            "concept_unknown_cell_count": _metric(
                "concept_unknown_cell_count", concept_unknown,
                status="ok" if cells else "incomplete",
            ),
            "concept_unknown_rate": _rate("concept_unknown_rate", concept_unknown, amount_cells),
            "low_confidence_cell_count": _metric(
                "low_confidence_cell_count", low_confidence_cells,
                status="ok" if cells else "incomplete",
            ),
            "low_confidence_rate": _rate("low_confidence_rate", low_confidence_cells, amount_cells),
            "invalid_amount_cell_count": _metric(
                "invalid_amount_cell_count", invalid_amount,
                status="ok" if cells else "incomplete",
            ),
            "period_unbound_rate": _rate("period_unbound_rate", period_unbound, amount_cells),
            "scope_unbound_rate": _rate("scope_unbound_rate", scope_unbound, amount_cells),
            "currency_unbound_rate": _rate("currency_unbound_rate", currency_unbound, amount_cells),
            "unit_unbound_rate": _rate("unit_unbound_rate", unit_unbound, amount_cells),
            "cell_source_complete_rate": _rate(
                "cell_source_complete_rate", source_complete, amount_cells,
            ),
            "binding_candidate_worklist_count": _metric(
                "binding_candidate_worklist_count",
                _int(binding.get("candidate_worklist_count")),
            ),
            "binding_top_reason": _metric(
                "binding_top_reason",
                (_list(binding.get("top_reasons"))[0] or {}).get("reason")
                if binding.get("top_reasons") else "",
            ),
            "ocr_required_target_count": _metric(
                "ocr_required_target_count",
                _int(ocr_decisions.get("required_target_count")),
            ),
            "ocr_required_execution_rate": _metric(
                "ocr_required_execution_rate",
                _float(ocr_decisions.get("required_execution_rate"), 1.0),
            ),
            "ocr_required_acceptance_rate": _metric(
                "ocr_required_acceptance_rate",
                _float(ocr_decisions.get("required_acceptance_rate"), 1.0),
            ),
            "ocr_required_failed_count": _metric(
                "ocr_required_failed_count",
                _int(ocr_decisions.get("required_failed_count")),
            ),
            "ocr_required_error_count": _metric(
                "ocr_required_error_count",
                _int(ocr_decisions.get("required_error_count")),
            ),
            "note_page_count": _metric("note_page_count", _int(note.get("note_pages_considered"))),
            "note_head_count": _metric("note_head_count", note_heads),
            "note_table_count": _metric("note_table_count", note_tables),
            "note_fact_count": _metric("note_fact_count", note_facts),
            "note_pending_count": _metric("note_pending_count", _int(note.get("pending_count"))),
            "note_detail_count": _metric("note_detail_count", _int(note.get("note_detail_count"))),
            "note_subtotal_count": _metric("note_subtotal_count", _int(note.get("note_subtotal_count"))),
            "note_total_count": _metric("note_total_count", _int(note.get("note_total_count"))),
            "linked_main_fact_count": _metric("linked_main_fact_count", linked_main),
            "main_fact_note_link_gap_count": _metric(
                "main_fact_note_link_gap_count", main_fact_note_link_gap,
            ),
            "main_fact_note_link_gap_rate": _rate(
                "main_fact_note_link_gap_rate",
                main_fact_note_link_gap,
                main_fact_note_link_gap + linked_main,
            ),
            "note_link_gap_count": _metric(
                "note_link_gap_count", main_fact_note_link_gap,
            ),
            "note_link_gap_rate": _rate(
                "note_link_gap_rate",
                main_fact_note_link_gap,
                main_fact_note_link_gap + linked_main,
            ),
            "note_table_per_note_head": _rate("note_table_per_note_head", note_tables, note_heads),
            "note_discovered": _metric("note_discovered", note_heads > 0),
            "note_facts_present": _metric("note_facts_present", note_facts > 0),
            "note_linking_present": _metric("note_linking_present", linked_main > 0),
            "check_count": _metric("check_count", check_count),
            "numeric_check_count": _metric("numeric_check_count", numeric_checks),
            "note_check_count": _metric("note_check_count", note_checks),
            "note_internal_check_count": _metric("note_internal_check_count", note_internal),
            "movement_check_count": _metric("movement_check_count", movement_checks),
            "relation_gap_count": _metric("relation_gap_count", relation_gap),
            "reconciliation_item_count": _metric(
                "reconciliation_item_count", _int(rule_summary.get("item_count")),
            ),
            "rule_implemented_count": _metric(
                "rule_implemented_count",
                _int(rule_implementation.get("implemented")),
            ),
            "rule_planned_count": _metric(
                "rule_planned_count",
                _int(rule_implementation.get("planned")),
            ),
            "rule_executed_count": _metric(
                "rule_executed_count",
                _int(rule_execution.get("executed")),
            ),
            "rule_data_missing_count": _metric(
                "rule_data_missing_count",
                _int(rule_execution.get("data_missing")),
            ),
            "rule_not_applicable_count": _metric(
                "rule_not_applicable_count",
                _int(rule_execution.get("not_applicable")),
            ),
            "rule_execution_rate": _rate(
                "rule_execution_rate",
                _int(rule_execution.get("executed")),
                _int(rule_execution.get("executed")) + _int(rule_execution.get("data_missing")),
            ),
            "review_required_count": _metric("review_required_count", review_required),
            "conclusion_counts": _metric(
                "conclusion_counts", _json_text(dict(sorted(conclusion_counts.items()))),
            ),
            "check_density": _rate("check_density", check_count, pages or 0),
            "note_check_coverage": _rate(
                "note_check_coverage",
                note_checks,
                note_checks + main_fact_note_link_gap,
            ),
            "main_table_count": table_metric("main_table_count"),
            "verified_main_table_count": table_metric("verified_main_table_count"),
            "main_table_identity_rate": table_metric(
                "main_table_identity_rate",
                numerator=_int(table_summary.get("verified_main_table_count")),
                denominator=_int(table_summary.get("main_table_count")),
            ),
            "main_note_reference_count": table_metric("main_note_reference_count"),
            "main_note_resolved_count": table_metric("main_note_resolved_count"),
            "main_note_missing_count": table_metric("main_note_missing_count"),
            "main_note_fact_need_count": table_metric("main_note_fact_need_count"),
            "main_note_fact_need_unresolved_count": table_metric(
                "main_note_fact_need_unresolved_count",
            ),
            "main_note_fact_need_resolution_rate": table_metric(
                "main_note_fact_need_resolution_rate",
                numerator=(
                    _int(table_summary.get("main_note_fact_need_count"))
                    - _int(table_summary.get("main_note_fact_need_unresolved_count"))
                ),
                denominator=_int(table_summary.get("main_note_fact_need_count")),
            ),
            "unique_note_need_unresolved_count": _metric(
                "unique_note_need_unresolved_count",
                unique_note_need_unresolved,
                status=table_metric_status,
            ),
            "unique_note_need_unresolved_rate": _rate(
                "unique_note_need_unresolved_rate",
                unique_note_need_unresolved,
                main_note_reference_count,
            ),
            "main_note_resolution_rate": table_metric(
                "main_note_resolution_rate",
                numerator=_int(table_summary.get("main_note_resolved_count")),
                denominator=_int(table_summary.get("main_note_reference_count")),
            ),
            "main_note_checked_count": table_metric("main_note_checked_count"),
            "main_note_passed_count": table_metric("main_note_passed_count"),
            "main_note_failed_count": table_metric("main_note_failed_count"),
            "main_note_pass_rate": table_metric(
                "main_note_pass_rate",
                numerator=_int(table_summary.get("main_note_passed_count")),
                denominator=_int(table_summary.get("main_note_checked_count")),
            ),
            "table_total_candidate_count": table_metric("table_total_candidate_count"),
            "table_total_checked_count": table_metric("table_total_checked_count"),
            "table_total_passed_count": table_metric("table_total_passed_count"),
            "table_total_failed_count": table_metric("table_total_failed_count"),
            "table_total_not_verifiable_count": table_metric(
                "table_total_not_verifiable_count",
            ),
            "table_total_check_coverage": table_metric(
                "table_total_check_coverage",
                numerator=_int(table_summary.get("table_total_checked_count")),
                denominator=_int(table_summary.get("table_total_candidate_count")),
            ),
            "table_total_pass_rate": table_metric(
                "table_total_pass_rate",
                numerator=_int(table_summary.get("table_total_passed_count")),
                denominator=_int(table_summary.get("table_total_checked_count")),
            ),
            "note_sum_candidate_count": table_metric("note_sum_candidate_count"),
            "note_sum_checked_count": table_metric("note_sum_checked_count"),
            "note_sum_passed_count": table_metric("note_sum_passed_count"),
            "note_sum_failed_count": table_metric("note_sum_failed_count"),
            "note_sum_not_verifiable_count": table_metric(
                "note_sum_not_verifiable_count",
            ),
            "note_sum_check_coverage": table_metric(
                "note_sum_check_coverage",
                numerator=_int(table_summary.get("note_sum_checked_count")),
                denominator=_int(table_summary.get("note_sum_candidate_count")),
            ),
            "note_sum_pass_rate": table_metric(
                "note_sum_pass_rate",
                numerator=_int(table_summary.get("note_sum_passed_count")),
                denominator=_int(table_summary.get("note_sum_checked_count")),
            ),
            "schema_valid": _metric("schema_valid", schema_valid),
            "artifact_complete": _metric("artifact_complete", artifact_complete),
            "diagnostics_complete": _metric("diagnostics_complete", diagnostics_complete),
            "result_fingerprint": _metric("result_fingerprint", fingerprint,
                                          status="ok" if fingerprint else "incomplete"),
            "same_input_result_match": _metric(
                "same_input_result_match", None, status="incomplete",
            ),
        }
        return result

    def evaluate_file(
        self,
        source: dict[str, Any],
        envelope: UnifiedResultEnvelope | None = None,
        *,
        status: str | None = None,
    ) -> dict[str, MetricValue]:
        return self.file_metrics(source, envelope, status=status)

    def evaluate_run(
        self,
        files: Iterable[ReconciliationFileResult],
        *,
        duration_seconds: float = 0.0,
        duplicate_files: int = 0,
    ) -> dict[str, MetricValue]:
        return self.run_metrics(
            files, duration_seconds=duration_seconds, duplicate_files=duplicate_files,
        )

    def run_metrics(
        self,
        files: Iterable[ReconciliationFileResult],
        *,
        duration_seconds: float = 0.0,
        duplicate_files: int = 0,
    ) -> dict[str, MetricValue]:
        files = list(files)
        total = len(files)
        completed = sum(item.status == "done" for item in files)
        failed = sum(item.status == "failed" for item in files)
        unsupported = sum(item.status == "unsupported" for item in files)
        successful_durations = [
            item.duration_seconds for item in files if item.status == "done"
        ]
        total_pages = sum(
            _int(item.metrics.get("page_count").value, 0)
            for item in files
            if item.metrics.get("page_count") is not None
            and item.metrics["page_count"].value is not None
        )
        total_facts = sum(
            _int(item.metrics.get("fact_count").value, 0)
            for item in files if item.metrics.get("fact_count") is not None
        )
        total_checks = sum(
            _int(item.metrics.get("check_count").value, 0)
            for item in files if item.metrics.get("check_count") is not None
        )
        def metric_number(item: ReconciliationFileResult, name: str) -> int:
            metric = item.metrics.get(name)
            return _int(metric.value, 0) if metric is not None else 0

        total_pending = sum(
            metric_number(item, "pending_cell_count")
            + metric_number(item, "note_pending_count")
            for item in files
        )
        mean = (sum(successful_durations) / len(successful_durations)
                if successful_durations else None)
        if successful_durations:
            ordered = sorted(successful_durations)
            rank = max(0, math.ceil(0.95 * len(ordered)) - 1)
            p95: float | None = ordered[rank]
        else:
            p95 = None
        return {
            "total_files": _metric("total_files", total),
            "duplicate_files": _metric("duplicate_files", duplicate_files),
            "completed_files": _metric("completed_files", completed),
            "failed_files": _metric("failed_files", failed),
            "unsupported_files": _metric("unsupported_files", unsupported),
            "completion_rate": _rate("completion_rate", completed, total),
            "total_pages": _metric("total_pages", total_pages),
            "total_duration_seconds": _metric(
                "total_duration_seconds", round(duration_seconds, 6), unit="seconds",
            ),
            "mean_file_seconds": (
                _metric("mean_file_seconds", round(mean, 6), unit="seconds")
                if mean is not None else _metric("mean_file_seconds", None, status="incomplete")
            ),
            "p95_file_seconds": (
                _metric("p95_file_seconds", p95, unit="seconds")
                if p95 is not None else _metric("p95_file_seconds", None, status="incomplete")
            ),
            "total_facts": _metric("total_facts", total_facts),
            "total_checks": _metric("total_checks", total_checks),
            "total_pending": _metric("total_pending", total_pending),
        }


METRIC_DEFINITIONS: dict[str, dict[str, str]] = {
    "total_files": {"formula": "输入清单中的唯一文件数", "denominator": "无", "zero_policy": "0"},
    "duplicate_files": {"formula": "被哈希去重的重复路径数", "denominator": "无", "zero_policy": "0"},
    "completed_files": {"formula": "source 状态为 done 的文件数", "denominator": "无", "zero_policy": "0"},
    "failed_files": {"formula": "source 状态为 failed 的文件数", "denominator": "无", "zero_policy": "0"},
    "unsupported_files": {"formula": "状态为 unsupported 的文件数", "denominator": "无", "zero_policy": "0"},
    "completion_rate": {"formula": "completed_files / total_files", "denominator": "total_files", "zero_policy": "N/A"},
    "total_pages": {"formula": "所有处理文件页数之和", "denominator": "无", "zero_policy": "0"},
    "total_duration_seconds": {"formula": "批次总耗时", "denominator": "无", "zero_policy": "0"},
    "mean_file_seconds": {"formula": "成功文件耗时均值", "denominator": "成功文件数", "zero_policy": "incomplete"},
    "p95_file_seconds": {"formula": "成功文件耗时 P95", "denominator": "成功文件数", "zero_policy": "incomplete"},
    "total_facts": {"formula": "所有文件 fact_count 之和", "denominator": "无", "zero_policy": "0"},
    "total_checks": {"formula": "所有文件 check_count 之和", "denominator": "无", "zero_policy": "0"},
    "total_pending": {"formula": "所有文件 pending_cell_count 与 note_pending_count 之和", "denominator": "无", "zero_policy": "0"},
    "page_count": {"formula": "文档页数", "denominator": "无", "zero_policy": "incomplete"},
    "ocr_pages": {"formula": "使用 OCR 的页数", "denominator": "无", "zero_policy": "0"},
    "ocr_attempted_pages": {"formula": "计划或实际尝试 OCR 的页数", "denominator": "无", "zero_policy": "0"},
    "ocr_accepted_pages": {"formula": "OCR 结果被接受融合的页数", "denominator": "无", "zero_policy": "0"},
    "bound_rate": {"formula": "bound_cell_count / amount_cell_count", "denominator": "amount_cell_count", "zero_policy": "N/A"},
    "pending_rate": {"formula": "pending_cell_count / amount_cell_count", "denominator": "amount_cell_count", "zero_policy": "N/A"},
    "facts_per_100_pages": {"formula": "fact_count / page_count * 100", "denominator": "page_count", "zero_policy": "N/A"},
    "observed_fact_count": {"formula": "具备可解析数值和可追溯来源的 AmountFact 数", "denominator": "无", "zero_policy": "0"},
    "structure_ready_fact_count": {"formula": "具备表、行、列和数值的 AmountFact 数", "denominator": "无", "zero_policy": "0"},
    "semantic_ready_fact_count": {"formula": "具备 canonical 概念与必要维度的 AmountFact 数", "denominator": "无", "zero_policy": "0"},
    "rule_ready_fact_count": {"formula": "可进入 legacy REL/MOV 规则执行的 AmountFact 数", "denominator": "无", "zero_policy": "0"},
    "concept_unknown_rate": {"formula": "concept_unknown_cell_count / amount_cell_count", "denominator": "amount_cell_count", "zero_policy": "N/A"},
    "low_confidence_rate": {"formula": "low_confidence_cell_count / amount_cell_count", "denominator": "amount_cell_count", "zero_policy": "N/A"},
    "note_link_gap_rate": {"formula": "note_link_gap_count / (note_link_gap_count + linked_main_fact_count)", "denominator": "缺口数与关联数之和", "zero_policy": "N/A"},
    "unique_note_need_unresolved_count": {
        "formula": "main_note_ambiguous_count + main_note_missing_count",
        "denominator": "无",
        "zero_policy": "0",
    },
    "unique_note_need_unresolved_rate": {
        "formula": "unique_note_need_unresolved_count / main_note_reference_count",
        "denominator": "main_note_reference_count",
        "zero_policy": "N/A",
    },
    "main_fact_note_link_gap_count": {
        "formula": "未找到可执行附注合计的主表事实键数",
        "denominator": "无",
        "zero_policy": "0",
    },
    "main_fact_note_link_gap_rate": {
        "formula": "main_fact_note_link_gap_count / (main_fact_note_link_gap_count + linked_main_fact_count)",
        "denominator": "main_fact_note_link_gap_count + linked_main_fact_count",
        "zero_policy": "N/A",
    },
    "main_note_fact_need_count": {
        "formula": "按路径、科目、行身份和目标角色去重的事实需求数",
        "denominator": "无",
        "zero_policy": "0",
    },
    "main_note_fact_need_unresolved_count": {
        "formula": "comparison_status=not_verifiable 的 fact need 数",
        "denominator": "无",
        "zero_policy": "0",
    },
    "main_note_fact_need_resolution_rate": {
        "formula": "(fact_need_count - unresolved) / fact_need_count",
        "denominator": "main_note_fact_need_count",
        "zero_policy": "N/A",
    },
    "note_check_coverage": {"formula": "note_check_count / (note_check_count + note_link_gap_count)", "denominator": "note_check_count + note_link_gap_count", "zero_policy": "N/A"},
    "check_density": {"formula": "check_count / page_count", "denominator": "page_count", "zero_policy": "N/A"},
    "result_fingerprint": {"formula": "canonical facts/checks/catalog/coverage 的稳定 SHA-256", "denominator": "无", "zero_policy": "incomplete"},
}

for _name in METRIC_NAMES:
    METRIC_DEFINITIONS.setdefault(_name, {
        "formula": "见 docs/批量抽取验收工具方案.md 指标模型",
        "denominator": "见指标定义",
        "zero_policy": "零分母返回 N/A；数据不足返回 incomplete",
    })


def metric_definition_catalog() -> list[dict[str, Any]]:
    return [
        {"name": name, "definition_version": METRIC_DEFINITION_VERSION,
         **METRIC_DEFINITIONS.get(name, {})}
        for name in METRIC_NAMES
    ]


def evaluate_file_metrics(
    source: dict[str, Any],
    envelope: UnifiedResultEnvelope | None = None,
) -> dict[str, MetricValue]:
    return MetricEvaluator().file_metrics(source, envelope)


def evaluate_run_metrics(
    files: Iterable[ReconciliationFileResult],
    *,
    duration_seconds: float = 0.0,
    duplicate_files: int = 0,
) -> dict[str, MetricValue]:
    return MetricEvaluator().run_metrics(
        files, duration_seconds=duration_seconds, duplicate_files=duplicate_files,
    )


__all__ = [
    "FILE_METRIC_NAMES",
    "METRIC_DEFINITIONS",
    "METRIC_DEFINITION_VERSION",
    "MetricEvaluator",
    "evaluate_file_metrics",
    "evaluate_run_metrics",
    "metric_definition_catalog",
    "stable_result_fingerprint",
]
