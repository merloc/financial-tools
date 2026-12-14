"""Canonical analysis through the existing producer."""
from __future__ import annotations

from typing import Any, Callable
from collections import Counter

from audit_core.contracts.results import ProcessingContext, UnifiedResultEnvelope
from audit_core.extraction.methods import OCR_METHODS, UNREADABLE
from audit_core.organizer.verification.projection import legacy_check_counters
from observability.contracts import LogEmitter, emit_safely


class AnalysisStage:
    def __init__(self, producer_factory: Callable) -> None:
        self.producer_factory = producer_factory

    def run(self, *, task: dict[str, Any], source: dict[str, Any], collection: Any,
            generic: Any, terminology: Any, extraction_mode: bool,
            application_version: str, previous_reviews: list[Any],
            emitter: LogEmitter | None = None,
            progress: Callable | None = None) -> UnifiedResultEnvelope:
        if progress is not None:
            progress(
                90, "analysis", "执行数据核对",
                substage="analysis_start",
            )
        producer = self.producer_factory(terminology)
        if progress is not None and hasattr(producer, "set_progress"):
            def verification_progress(event):
                level = str(event.get("level") or "")
                phase = str(event.get("phase") or "")
                start = {"L1": 90, "L2": 93, "L3": 96}.get(level, 90)
                end = {"L1": 92, "L2": 95, "L3": 98}.get(level, 98)
                progress(
                    start if phase == "start" else end,
                    "analysis", f"{level} 数据核对",
                    substage=f"{level.lower()}_{phase}",
                )
            producer.set_progress(verification_progress)
        envelope = producer.produce(ProcessingContext(
            task_id=task["id"], source=source,
            stage="extraction" if extraction_mode else "reconciliation",
            fact_collection=collection, diagnostics=dict(generic.diagnostics),
            metadata={"application_version": application_version},
            previous_reviews=previous_reviews,
        ), emitter=emitter)
        if progress is not None:
            progress(
                98, "analysis", "数据核对完成",
                substage="analysis_complete", force=True,
            )
        if emitter is not None:
            try:
                self.emit_summary(source, generic, collection, envelope, emitter)
            except Exception:
                pass
        return envelope

    @staticmethod
    def emit_summary(source: dict[str, Any], generic: Any, collection: Any,
                     envelope: UnifiedResultEnvelope, emitter: LogEmitter | None) -> None:
        methods = Counter(str(page.method or "unknown") for page in generic.pages)
        conclusions = Counter(check.effective_conclusion for check in envelope.checks)
        diagnostics = envelope.diagnostics.get("organizer") or {}
        counters = legacy_check_counters(envelope.checks)
        profile = str(
            envelope.metadata.get("execution_profile")
            or diagnostics.get("execution_profile")
            or ""
        )
        verification = dict(envelope.coverage.get("verification") or {})
        readiness = dict(envelope.coverage.get("fact_readiness") or {})
        levels = dict(verification.get("levels") or {})

        def level_count(level: str, key: str) -> int:
            return int(dict(levels.get(level) or {}).get(key) or 0)

        table_relations = dict(diagnostics.get("table_relations") or {})
        table_summary = dict(table_relations.get("summary") or {})
        main_tables = list(table_relations.get("main_statement_tables") or [])
        note_tables = [
            row for row in table_relations.get("table_verification_summary") or []
            if str(row.get("table_role") or "") == "note"
        ]
        resolved_usage = [
            row for row in table_relations.get("main_note_usage_ledger") or []
            if str(row.get("resolution_status") or "") == "resolved"
        ]
        known_main_tables = [
            row for row in main_tables
            if str(row.get("identity_status") or "") == "verified"
        ]

        def page_range_label(row: dict[str, Any]) -> str:
            ranges = row.get("page_ranges") or []
            pages = ",".join(
                f"{item[0]}-{item[1]}" if len(item) > 1 and item[0] != item[1] else str(item[0])
                for item in ranges
                if isinstance(item, (list, tuple)) and item
            )
            statement = str(row.get("statement_type") or "未知表格")
            scope = str(row.get("scope") or "unknown")
            return f"{statement}:{scope}:p.{pages or '-'}"

        note_by_family = {
            str(row.get("table_family_id") or ""): row for row in note_tables
        }
        linked_note_families = {
            str(family_id)
            for row in resolved_usage
            for family_id in (
                row.get("note_family_ids")
                or [row.get("note_family_id")]
            )
            if family_id
        }
        linked_note_tables = [
            note_by_family[family_id]
            for family_id in sorted(linked_note_families)
            if family_id in note_by_family
        ]
        cells = list(generic.amount_cells)
        bound = sum(cell.status == "bound" for cell in cells)
        def unresolved(field: str) -> int:
            return sum(cell.status != "bound" and not getattr(cell, field, None) for cell in cells)
        main_note_reference_count = int(
            table_summary.get("main_note_reference_count") or 0
        )
        main_note_resolved_count = int(
            table_summary.get("main_note_resolved_count") or 0
        )
        main_note_ambiguous_count = int(
            table_summary.get("main_note_ambiguous_count") or 0
        )
        main_note_missing_count = int(
            table_summary.get("main_note_missing_count") or 0
        )
        unique_note_need_unresolved_count = int(
            diagnostics.get("unique_note_need_unresolved_count")
            if diagnostics.get("unique_note_need_unresolved_count") is not None
            else main_note_ambiguous_count + main_note_missing_count
        )
        main_fact_note_link_gap_count = int(
            diagnostics.get("main_fact_note_link_gap_count")
            if diagnostics.get("main_fact_note_link_gap_count") is not None
            else diagnostics.get("note_link_gap_count") or 0
        )
        emit_safely(emitter, "analysis.summary", data={
            "page_count": len(generic.pages),
            "readable_pages": len(generic.pages) - methods.get(UNREADABLE, 0),
            "ocr_pages": sum(methods.get(method, 0) for method in OCR_METHODS),
            "unreadable_pages": methods.get(UNREADABLE, 0),
            "table_count": len(generic.tables),
            "amount_cell_count": len(cells), "bound_cell_count": bound,
            "pending_count": len(collection.pending),
            "pending_cell_count": len(generic.pending_items),
            "note_pending_count": len(collection.pending) - len(generic.pending_items),
            "main_fact_count": int(collection.diagnostics.get("main_fact_count") or 0),
            "note_fact_count": len(collection.facts) - int(collection.diagnostics.get("main_fact_count") or 0),
            "fact_count": len(envelope.facts), "check_count": len(envelope.checks),
            "observed_fact_count": int(
                readiness.get("observed_fact_count") or len(envelope.facts)
            ),
            "structure_ready_fact_count": int(
                readiness.get("structure_ready_fact_count") or 0
            ),
            "semantic_ready_fact_count": int(
                readiness.get("semantic_ready_fact_count") or 0
            ),
            "rule_ready_fact_count": int(
                readiness.get("rule_ready_fact_count") or 0
            ),
            "execution_profile": profile,
            "numeric_check_count": counters["numeric_check_count"],
            "note_check_count": counters["note_check_count"],
            "note_internal_check_count": counters["note_internal_check_count"],
            "movement_check_count": counters["movement_check_count"],
            "l1_check_count": level_count("L1", "generated"),
            "l1_passed_count": level_count("L1", "passed"),
            "l1_failed_count": level_count("L1", "failed"),
            "l1_not_verifiable_count": level_count("L1", "not_verifiable"),
            "l1_candidate_not_found_count": level_count("L1", "candidate_not_found"),
            "l1_structure_incomplete_count": level_count("L1", "structure_incomplete"),
            "l1_candidate_ambiguous_count": level_count("L1", "candidate_ambiguous"),
            "l2_reference_need_count": level_count("L2", "reference_needs"),
            "l2_matched_count": level_count("L2", "matched"),
            "l2_check_count": level_count("L2", "generated"),
            "l2_passed_count": level_count("L2", "passed"),
            "l2_failed_count": level_count("L2", "failed"),
            "l2_not_verifiable_count": level_count("L2", "not_verifiable"),
            "l3_check_count": level_count("L3", "generated"),
            "l3_passed_count": level_count("L3", "passed"),
            "l3_failed_count": level_count("L3", "failed"),
            "l3_not_verifiable_count": level_count("L3", "not_verifiable"),
            "l3_candidate_not_found_count": level_count("L3", "candidate_not_found"),
            "l3_structure_incomplete_count": level_count("L3", "structure_incomplete"),
            "l3_candidate_ambiguous_count": level_count("L3", "candidate_ambiguous"),
            "single_component_not_applicable_count": level_count(
                "L3", "single_component_not_applicable"
            ),
            "verification_unresolved_total": int(
                verification.get("unresolved_total") or 0
            ),
            "consistent_count": conclusions.get("一致", 0),
            "inconsistent_count": conclusions.get("不一致", 0),
            "review_count": conclusions.get("待人工复核", 0),
            "unexecutable_count": conclusions.get("无法执行", 0),
            "bound_rate": round(bound / len(cells), 6) if cells else 0.0,
            "coverage_status": str(envelope.coverage.get("status") or ""),
            "relation_gap_count": int(diagnostics.get("relation_gap_count") or 0),
            "unique_note_need_unresolved_count": unique_note_need_unresolved_count,
            "main_fact_note_link_gap_count": main_fact_note_link_gap_count,
            "note_link_gap_count": main_fact_note_link_gap_count,
            "period_unbound_count": unresolved("period"),
            "scope_unbound_count": unresolved("scope"),
            "unit_unbound_count": unresolved("unit"),
            "source_conflict_count": int((generic.diagnostics.get("grid") or {}).get("source_conflict_count") or 0),
            "extracted_main_table_count": len(main_tables),
            "known_main_table_count": len(known_main_tables),
            "extracted_note_table_count": len(note_tables),
            "linked_note_table_count": len(linked_note_tables),
            "main_note_reference_count": main_note_reference_count,
            "main_note_resolved_count": main_note_resolved_count,
            "main_note_fact_need_count": int(
                table_summary.get("main_note_fact_need_count") or 0
            ),
            "main_note_fact_need_unresolved_count": int(
                table_summary.get("main_note_fact_need_unresolved_count") or 0
            ),
            "main_note_ambiguous_count": main_note_ambiguous_count,
            "main_note_missing_count": main_note_missing_count,
            "main_table_locations": [page_range_label(row) for row in main_tables],
            "known_main_table_locations": [
                page_range_label(row) for row in known_main_tables
            ],
            "note_table_locations": [page_range_label(row) for row in note_tables],
            "linked_note_table_locations": [
                page_range_label(row) for row in linked_note_tables
            ],
        })
