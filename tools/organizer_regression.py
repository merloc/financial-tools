#!/usr/bin/env python3
"""Re-run the fact-only organizer over frozen task outputs and write quality reports."""
from __future__ import annotations

import argparse
import csv
import gc
import json
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from application.evaluation_metrics import MetricEvaluator
from audit_core.contracts.results import ProcessingContext
from audit_core.facts import FactCollection
from audit_core.organizer.producer import DataOrganizerProducer


EXTRACTION_METRICS = (
    "page_count", "ocr_pages", "ocr_attempted_pages", "ocr_accepted_pages",
    "table_count", "amount_cell_count", "bound_cell_count", "bound_rate",
    "fact_count", "concept_unknown_cell_count", "concept_unknown_rate",
    "period_unbound_rate", "scope_unbound_rate", "currency_unbound_rate",
    "unit_unbound_rate", "binding_candidate_worklist_count",
    "ocr_required_target_count", "ocr_required_execution_rate",
    "ocr_required_acceptance_rate", "ocr_required_error_count",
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
            source = task.get("files", [])[source_index]
            yield name, source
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
            "relation_gap_before": int(old_organizer.get("relation_gap_count") or 0),
            "relation_gap_after": int(new_organizer.get("relation_gap_count") or 0),
            "rule_executed": int(
                ((envelope.coverage.get("reconciliation_summary") or {})
                 .get("execution_status_counts") or {}).get("executed") or 0
            ),
        })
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

    summary = {
        "schema_version": 1,
        "files": len(index),
        "total_checks": total_checks,
        "rule_rows": len(rule_rows),
        "negative_cases": len(negative_rows),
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
        "| 文件 | 检查前 | 检查后 | 注号缺口前 | 注号缺口后 | 关系缺口前 | 关系缺口后 | 规则已执行 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in comparisons:
        lines.append(
            f"| {item['file']} | {item['checks_before']} | {item['checks_after']} | "
            f"{item['note_gap_before']} | {item['note_gap_after']} | "
            f"{item['relation_gap_before']} | {item['relation_gap_after']} | "
            f"{item['rule_executed']} |"
        )
    (output_dir / "reconciliation_compare.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8",
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="冻结事实全量组织器回归")
    parser.add_argument("--task-root", action="append", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--expected-files", type=int, default=0)
    args = parser.parse_args(argv)
    index = index_sources(Path(value) for value in args.task_root)
    if args.expected_files and len(index) != args.expected_files:
        print(
            f"expected {args.expected_files} unique files, got {len(index)}",
            file=sys.stderr,
        )
        return 2
    summary = write_reports(index, Path(args.output_dir))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
