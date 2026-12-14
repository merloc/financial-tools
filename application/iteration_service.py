"""Application implementation for frozen-fact organizer regression."""
from __future__ import annotations

import csv
import gc
import json
from pathlib import Path
from typing import Any, Iterable

from application.evaluation_metrics import MetricEvaluator
from audit_core.contracts.iteration import FrozenIterationRequest
from audit_core.contracts.results import ProcessingContext
from audit_core.facts import FactCollection
from audit_core.organizer.producer import DataOrganizerProducer


EXTRACTION_METRICS = (
    "page_count", "ocr_pages", "ocr_attempted_pages", "ocr_accepted_pages",
    "table_count", "amount_cell_count", "bound_cell_count", "bound_rate",
    "fact_count", "observed_fact_count", "structure_ready_fact_count",
    "semantic_ready_fact_count", "rule_ready_fact_count",
    "total_fact_count", "bound_fact_count", "canonical_binding_rate",
    "contextual_role_fact_count", "contextual_role_rate", "unresolved_fact_count",
    "concept_unknown_cell_count", "concept_unknown_rate",
    "period_unbound_rate", "scope_unbound_rate", "currency_unbound_rate",
    "unit_unbound_rate", "binding_candidate_worklist_count",
    "ocr_required_target_count", "ocr_required_execution_rate",
    "ocr_required_acceptance_rate", "ocr_required_error_count",
    "main_table_count", "verified_main_table_count", "main_table_identity_rate",
    "main_note_reference_count", "main_note_resolved_count",
    "main_note_missing_count", "unique_note_need_unresolved_count",
    "main_note_fact_need_count", "main_note_fact_need_unresolved_count",
    "main_note_fact_need_resolution_rate",
    "unique_note_need_unresolved_rate", "main_fact_note_link_gap_count",
    "main_fact_note_link_gap_rate", "note_link_gap_count",
    "main_note_resolution_rate",
    "main_note_checked_count", "main_note_passed_count",
    "main_note_failed_count", "main_note_pass_rate",
    "table_total_candidate_count", "table_total_checked_count",
    "table_total_passed_count", "table_total_failed_count",
    "table_total_not_verifiable_count", "table_total_check_coverage",
    "table_total_pass_rate", "note_sum_candidate_count",
    "note_sum_checked_count", "note_sum_passed_count",
    "note_sum_failed_count", "note_sum_not_verifiable_count",
    "note_sum_check_coverage", "note_sum_pass_rate",
)


def _task_files(root: Path) -> Iterable[Path]:
    for path in sorted((root / "work" / "tasks").glob("*.json")):
        if path.name.startswith(".") or path.parent.name.startswith("."):
            continue
        yield path


def index_sources(task_roots: Iterable[Path]) -> dict[str, tuple[Path, int]]:
    sources: dict[str, tuple[Path, int]] = {}
    for root in task_roots:
        for path in _task_files(root):
            task = json.loads(path.read_text(encoding="utf-8"))
            for index, source in enumerate(task.get("files") or []):
                if source.get("result_envelope"):
                    sources[str(source.get("name") or source.get("id"))] = (path, index)
            del task
    return sources


def _metric_value(metrics: dict[str, Any], name: str) -> Any:
    metric = metrics.get(name)
    return metric.value if metric is not None else None


def _negative_rows(envelope: Any) -> list[list[Any]]:
    rows = []
    for item in envelope.coverage.get("reconciliation_items") or []:
        reasons = [str(value) for value in item.get("missing_reasons") or []]
        if any(
            marker in reason.upper()
            for reason in reasons
            for marker in ("MULTIPLE", "AMBIGUOUS", "PRESENTATION")
        ):
            rows.append([
                item.get("reference_id"), item.get("category"),
                item.get("execution_status"), ";".join(reasons),
            ])
    for check in envelope.checks:
        if check.candidates:
            rows.append([
                check.metadata.get("reference_id") or check.display_id,
                check.category, check.resolution_status, "CANDIDATE_REVIEW",
            ])
    return rows


def _iter_sources(index: dict[str, tuple[Path, int]]) -> Iterable[tuple[str, dict[str, Any]]]:
    by_path: dict[Path, list[tuple[str, int]]] = {}
    for name, (path, source_index) in index.items():
        by_path.setdefault(path, []).append((name, source_index))
    for path, entries in sorted(by_path.items()):
        task = json.loads(path.read_text(encoding="utf-8"))
        for name, source_index in entries:
            yield name, task.get("files", [])[source_index]
        del task
        gc.collect()


def write_reports(index: dict[str, tuple[Path, int]], output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    producer = DataOrganizerProducer()
    evaluator = MetricEvaluator()
    extraction_rows = []
    rule_rows = []
    negative_rows = []
    comparisons = []
    r2_rows = []
    total_checks = 0
    for name, source in _iter_sources(index):
        envelope_payload = dict(source.get("result_envelope") or {})
        collection = FactCollection(
            facts=list(envelope_payload.get("facts") or []),
            pending=[],
            diagnostics=dict(source.get("diagnostics") or {}),
        )
        envelope = producer.produce(ProcessingContext(
            task_id=str(source.get("task_id") or ""),
            source=source,
            stage="reconciliation",
            fact_collection=collection,
            diagnostics=dict(source.get("diagnostics") or {}),
        ))
        metrics = evaluator.file_metrics(source, envelope)
        extraction_rows.append([
            source.get("sha256"), name,
            *[_metric_value(metrics, metric) for metric in EXTRACTION_METRICS],
        ])
        old_organizer = dict(
            (envelope_payload.get("diagnostics") or {}).get("organizer") or {}
        )
        new_organizer = dict(envelope.diagnostics.get("organizer") or {})
        table_relations = dict(new_organizer.get("table_relations") or {})
        table_summary = dict(table_relations.get("summary") or {})
        old_table_relations = dict(old_organizer.get("table_relations") or {})
        old_table_summary = dict(old_table_relations.get("summary") or {})
        old_unique_unresolved = old_organizer.get(
            "unique_note_need_unresolved_count"
        )
        if old_unique_unresolved is None:
            old_unique_unresolved = (
                int(old_table_summary.get("main_note_ambiguous_count") or 0)
                + int(old_table_summary.get("main_note_missing_count") or 0)
            )
        new_unique_unresolved = new_organizer.get(
            "unique_note_need_unresolved_count"
        )
        if new_unique_unresolved is None:
            new_unique_unresolved = (
                int(table_summary.get("main_note_ambiguous_count") or 0)
                + int(table_summary.get("main_note_missing_count") or 0)
            )
        old_main_fact_gap = old_organizer.get("main_fact_note_link_gap_count")
        if old_main_fact_gap is None:
            old_main_fact_gap = old_organizer.get("note_link_gap_count") or 0
        new_main_fact_gap = new_organizer.get("main_fact_note_link_gap_count")
        if new_main_fact_gap is None:
            new_main_fact_gap = new_organizer.get("note_link_gap_count") or 0
        old_fact_need_unresolved = int(
            old_table_summary.get("main_note_fact_need_unresolved_count") or 0
        )
        new_fact_need_unresolved = int(
            table_summary.get("main_note_fact_need_unresolved_count") or 0
        )
        ledger = list(envelope.coverage.get("reconciliation_items") or [])
        for item in ledger:
            rule_rows.append([
                name, item.get("reference_id"), item.get("category"),
                item.get("implementation_status"), item.get("applicability_status"),
                item.get("execution_status"), item.get("evidence_status"),
                ";".join(str(value) for value in item.get("missing_reasons") or []),
                ";".join(str(value) for value in item.get("check_keys") or []),
                ";".join(str(value) for value in item.get("legacy_rule_ids") or []),
            ])
        for row in _negative_rows(envelope):
            negative_rows.append([name, *row])
        total_checks += len(envelope.checks)
        comparisons.append({
            "file": name,
            "checks_before": int(old_organizer.get("check_count") or 0),
            "checks_after": len(envelope.checks),
            "note_gap_before": int(old_organizer.get("note_link_gap_count") or 0),
            "note_gap_after": int(new_organizer.get("note_link_gap_count") or 0),
            "unique_note_need_unresolved_before": int(old_unique_unresolved or 0),
            "unique_note_need_unresolved_after": int(new_unique_unresolved or 0),
            "main_fact_note_link_gap_before": int(old_main_fact_gap or 0),
            "main_fact_note_link_gap_after": int(new_main_fact_gap or 0),
            "main_note_fact_need_unresolved_before": old_fact_need_unresolved,
            "main_note_fact_need_unresolved_after": new_fact_need_unresolved,
            "relation_gap_before": int(old_organizer.get("relation_gap_count") or 0),
            "relation_gap_after": int(new_organizer.get("relation_gap_count") or 0),
            "rule_executed": int(
                ((envelope.coverage.get("reconciliation_summary") or {})
                 .get("execution_status_counts") or {}).get("executed") or 0
            ),
            "main_table_count": int(table_summary.get("main_table_count") or 0),
            "verified_main_table_count": int(
                table_summary.get("verified_main_table_count") or 0
            ),
            "main_note_reference_count": int(
                table_summary.get("main_note_reference_count") or 0
            ),
            "main_note_resolved_count": int(
                table_summary.get("main_note_resolved_count") or 0
            ),
            "table_total_checked_count": int(
                table_summary.get("table_total_checked_count") or 0
            ),
            "table_total_passed_count": int(
                table_summary.get("table_total_passed_count") or 0
            ),
            "table_total_failed_count": int(
                table_summary.get("table_total_failed_count") or 0
            ),
            "table_total_not_verifiable_count": int(
                table_summary.get("table_total_not_verifiable_count") or 0
            ),
        })
        r2_rows.append([
            name,
            table_summary.get("main_table_count", 0),
            table_summary.get("verified_main_table_count", 0),
            table_summary.get("main_note_reference_count", 0),
            table_summary.get("main_note_resolved_count", 0),
            table_summary.get("main_note_ambiguous_count", 0),
            table_summary.get("main_note_missing_count", 0),
            new_unique_unresolved,
            new_main_fact_gap,
            table_summary.get("main_note_fact_need_count", 0),
            new_fact_need_unresolved,
            table_summary.get("table_total_candidate_count", 0),
            table_summary.get("table_total_checked_count", 0),
            table_summary.get("table_total_passed_count", 0),
            table_summary.get("table_total_failed_count", 0),
            table_summary.get("table_total_not_verifiable_count", 0),
            table_summary.get("note_sum_candidate_count", 0),
            table_summary.get("note_sum_checked_count", 0),
            table_summary.get("note_sum_passed_count", 0),
            table_summary.get("note_sum_failed_count", 0),
            table_summary.get("note_sum_not_verifiable_count", 0),
        ])
        del envelope, collection, envelope_payload, source
        gc.collect()

    with (output_dir / "extraction_quality.csv").open(
        "w", encoding="utf-8-sig", newline="",
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(["sha256", "relative_path", *EXTRACTION_METRICS])
        writer.writerows(extraction_rows)
    with (output_dir / "reconciliation_quality.csv").open(
        "w", encoding="utf-8-sig", newline="",
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow([
            "relative_path", "reference_id", "category", "implementation_status",
            "applicability_status", "execution_status", "evidence_status",
            "missing_reasons", "check_keys", "legacy_rule_ids",
        ])
        writer.writerows(rule_rows)
    with (output_dir / "negative_cases.csv").open(
        "w", encoding="utf-8-sig", newline="",
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(["relative_path", "reference_id", "category", "status", "reasons"])
        writer.writerows(negative_rows)
    with (output_dir / "r2_table_relations.csv").open(
        "w", encoding="utf-8-sig", newline="",
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow([
            "relative_path", "main_table_count", "verified_main_table_count",
            "main_note_reference_count", "main_note_resolved_count",
            "main_note_ambiguous_count", "main_note_missing_count",
            "unique_note_need_unresolved_count",
            "main_fact_note_link_gap_count", "main_note_fact_need_count",
            "main_note_fact_need_unresolved_count", "table_total_candidate_count",
            "table_total_checked_count", "table_total_passed_count",
            "table_total_failed_count", "table_total_not_verifiable_count",
            "note_sum_candidate_count", "note_sum_checked_count",
            "note_sum_passed_count", "note_sum_failed_count",
            "note_sum_not_verifiable_count",
        ])
        writer.writerows(r2_rows)

    summary = {
        "schema_version": 1,
        "files": len(index),
        "total_checks": total_checks,
        "rule_rows": len(rule_rows),
        "negative_cases": len(negative_rows),
        "r2_table_relations": len(r2_rows),
        "comparisons": comparisons,
    }
    (output_dir / "batch_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# Organizer 全量回归",
        "",
        f"- 文件数：{len(index)}",
        f"- 正式检查数：{total_checks}",
        f"- 规则台账行：{len(rule_rows)}",
        f"- 负向/复核用例：{len(negative_rows)}",
        "",
        "| 文件 | 检查后 | 主表注号 | 注号已解析 | 唯一注号未解决前 | 唯一注号未解决后 | 事实需求未解决前 | 事实需求未解决后 | 主表事实缺口前 | 主表事实缺口后 | 表合计已验证 | 表合计通过 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in comparisons:
        lines.append(
            f"| {item['file']} | {item['checks_after']} | "
            f"{item['main_note_reference_count']} | {item['main_note_resolved_count']} | "
            f"{item['unique_note_need_unresolved_before']} | "
            f"{item['unique_note_need_unresolved_after']} | "
            f"{item['main_note_fact_need_unresolved_before']} | "
            f"{item['main_note_fact_need_unresolved_after']} | "
            f"{item['main_fact_note_link_gap_before']} | "
            f"{item['main_fact_note_link_gap_after']} | "
            f"{item['table_total_checked_count']} | {item['table_total_passed_count']} |"
        )
    (output_dir / "reconciliation_compare.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8",
    )
    return summary


def run_frozen_iteration(request: FrozenIterationRequest) -> dict[str, Any]:
    index = index_sources(Path(value) for value in request.task_roots)
    if request.expected_files and len(index) != request.expected_files:
        raise ValueError(
            f"expected {request.expected_files} unique files, got {len(index)}"
        )
    return write_reports(index, Path(request.output_dir))


def load_iteration_result(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    if source.is_dir():
        source = source / "batch_summary.json"
    return json.loads(source.read_text(encoding="utf-8"))


__all__ = [
    "index_sources",
    "load_iteration_result",
    "run_frozen_iteration",
    "write_reports",
]
