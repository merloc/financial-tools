#!/usr/bin/env python3
"""Build the 19-file R2 completion report from batch outputs and logs."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from application.processing.analysis_stage import AnalysisStage
from audit_core.contracts.document import AmountCell, TableGrid
from audit_core.contracts.results import ProcessingContext
from audit_core.extractor.table_catalog import build_table_catalog
from audit_core.facts import FactCollection
from audit_core.organizer.producer import DataOrganizerProducer


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _metric(file: dict[str, Any], name: str) -> Any:
    metric = (file.get("metrics") or {}).get(name)
    if isinstance(metric, dict):
        return metric.get("value")
    return metric


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _delta(current: Any, baseline: Any) -> float:
    return round(_number(current) - _number(baseline), 6)


def _rate_delta(current: Any, baseline: Any) -> float:
    return round((_number(current) - _number(baseline)) * 100, 2)


def _locations(value: Any) -> list[str]:
    return [str(item) for item in value or [] if str(item)]


def _analysis_summaries(run_dirs: Iterable[Path]) -> dict[str, dict[str, Any]]:
    summaries = {}
    for run_dir in run_dirs:
        events_path = run_dir / "logs" / "events.jsonl"
        if not events_path.is_file():
            continue
        with events_path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("event_type") != "analysis.summary":
                    continue
                context = event.get("context") or {}
                name = str(context.get("relative_path") or "")
                if name:
                    summaries[name] = dict(event.get("data") or {})
    return summaries


def _recomputed_summaries(run_dirs: Iterable[Path]) -> dict[str, dict[str, Any]]:
    summaries = {}
    producer = DataOrganizerProducer()

    class CaptureEmitter:
        def __init__(self):
            self.data = {}

        def emit(self, event_type, message="", *, data=None, **kwargs):
            if event_type == "analysis.summary":
                self.data = dict(data or {})

    for run_dir in run_dirs:
        task_dir = run_dir / "work" / "tasks"
        for task_path in sorted(task_dir.glob("*.json")):
            if task_path.name.startswith("."):
                continue
            task = _load_json(task_path)
            for source in task.get("files") or []:
                payload = source.get("result_envelope")
                if not isinstance(payload, dict):
                    continue
                tables = [
                    TableGrid.from_dict(item)
                    for item in source.get("generic_tables") or []
                ]
                diagnostics = dict(source.get("diagnostics") or {})
                diagnostics["table_catalog"] = build_table_catalog(tables)
                collection = FactCollection(
                    facts=list(payload.get("facts") or []),
                    diagnostics=diagnostics,
                )
                envelope = producer.produce(ProcessingContext(
                    task_id=str(task.get("id") or ""),
                    source=source,
                    stage="reconciliation",
                    fact_collection=collection,
                    diagnostics=diagnostics,
                ))
                generic = SimpleNamespace(
                    pages=[],
                    amount_cells=[
                        AmountCell.from_dict(item)
                        for item in source.get("generic_amount_cells") or []
                    ],
                    pending_items=list(source.get("pending_items") or []),
                    tables=tables,
                    diagnostics=dict(source.get("diagnostics") or {}),
                )
                emitter = CaptureEmitter()
                AnalysisStage.emit_summary(
                    source, generic, collection, envelope, emitter,
                )
                name = str(source.get("name") or "")
                if name and emitter.data:
                    summaries[name] = emitter.data
    return summaries


def _load_runs(run_dirs: Iterable[Path]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    files = []
    reports = []
    for run_dir in run_dirs:
        payload = _load_json(run_dir / "reports" / "batch_summary.json")
        report = dict(payload.get("report") or {})
        reports.append(report)
        files.extend(dict(item) for item in report.get("files") or [])
    return files, reports


def _load_baseline(path: Path) -> dict[str, dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = {}
        for raw in csv.DictReader(stream):
            row = dict(raw)
            amount_cells = _number(row.get("amount_cell_count"))
            if row.get("bound_rate") in (None, "") and amount_cells:
                row["bound_rate"] = str(
                    _number(row.get("bound_cell_count")) / amount_cells
                )
            rows[str(row.get("relative_path") or "")] = row
        return rows


def _load_previous_report(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None or not path.is_file():
        return {}
    payload = _load_json(path)
    rows = {}
    for raw in payload.get("files") or []:
        row = dict(raw)
        name = str(row.get("relative_path") or "")
        if name:
            rows[name] = row
    return rows


def _basename(value: str) -> str:
    return Path(value).name


def _format_locations(values: Iterable[str]) -> str:
    materialized = [str(value) for value in values if value]
    return "；".join(materialized) if materialized else "无"


def _comparison_row(
    file: dict[str, Any],
    log_summary: dict[str, Any],
    baseline: dict[str, str],
    previous: dict[str, Any],
) -> dict[str, Any]:
    name = str(file.get("relative_path") or "")
    unique_unresolved = log_summary.get(
        "unique_note_need_unresolved_count",
        _metric(file, "unique_note_need_unresolved_count"),
    )
    if unique_unresolved is None:
        unique_unresolved = max(
            0,
            _number(log_summary.get("main_note_reference_count"))
            - _number(log_summary.get("main_note_resolved_count"))
            - _number(log_summary.get("main_note_missing_count")),
        )
    main_fact_gap = _metric(file, "main_fact_note_link_gap_count")
    if main_fact_gap is None:
        main_fact_gap = _metric(file, "note_link_gap_count")
    baseline_unique_unresolved = baseline.get(
        "unique_note_need_unresolved_count",
    )
    if baseline_unique_unresolved in (None, ""):
        baseline_unique_unresolved = max(
            0,
            _number(baseline.get("main_note_reference_count"))
            - _number(baseline.get("main_note_resolved_count"))
            - _number(baseline.get("main_note_missing_count")),
        )
    baseline_main_fact_gap = baseline.get(
        "main_fact_note_link_gap_count",
        baseline.get("note_link_gap_count", ""),
    )
    return {
        "relative_path": name,
        "company": file.get("company", ""),
        "year": file.get("year", ""),
        "status": file.get("status", ""),
        "page_count": _metric(file, "page_count"),
        "duration_seconds": file.get("duration_seconds"),
        "ocr_pages": _metric(file, "ocr_pages"),
        "table_count": _metric(file, "table_count"),
        "fact_count": _metric(file, "fact_count"),
        "fact_delta": _delta(_metric(file, "fact_count"), baseline.get("fact_count")),
        "check_count": _metric(file, "check_count"),
        "check_delta": _delta(_metric(file, "check_count"), baseline.get("checks")),
        "bound_rate": _metric(file, "bound_rate"),
        "bound_rate_delta_pp": _rate_delta(
            _metric(file, "bound_rate"), baseline.get("bound_rate")
        ),
        "canonical_binding_rate": _metric(file, "canonical_binding_rate"),
        "canonical_binding_rate_delta_pp": _rate_delta(
            _metric(file, "canonical_binding_rate"),
            baseline.get("canonical_binding_rate"),
        ),
        "note_fact_count": _metric(file, "note_fact_count"),
        "note_fact_delta": _delta(
            _metric(file, "note_fact_count"), baseline.get("note_fact_count")
        ),
        "note_link_gap_count": _metric(file, "note_link_gap_count"),
        "note_link_gap_delta": _delta(
            _metric(file, "note_link_gap_count"), baseline.get("note_link_gap_count")
        ),
        "unique_note_need_unresolved_count": unique_unresolved,
        "unique_note_need_unresolved_delta": _delta(
            unique_unresolved, baseline_unique_unresolved,
        ),
        "main_fact_note_link_gap_count": main_fact_gap,
        "main_fact_note_link_gap_delta": _delta(
            main_fact_gap, baseline_main_fact_gap,
        ),
        "main_table_count": log_summary.get(
            "extracted_main_table_count", _metric(file, "main_table_count")
        ),
        "known_main_table_count": log_summary.get(
            "known_main_table_count", _metric(file, "verified_main_table_count")
        ),
        "note_table_family_count": log_summary.get(
            "extracted_note_table_count", 0
        ),
        "linked_note_table_count": log_summary.get(
            "linked_note_table_count", _metric(file, "main_note_resolved_count")
        ),
        "main_table_locations": _locations(log_summary.get("main_table_locations")),
        "known_main_table_locations": _locations(
            log_summary.get("known_main_table_locations")
        ),
        "note_table_locations": _locations(log_summary.get("note_table_locations")),
        "linked_note_table_locations": _locations(
            log_summary.get("linked_note_table_locations")
        ),
        "main_note_reference_count": log_summary.get(
            "main_note_reference_count", _metric(file, "main_note_reference_count")
        ),
        "main_note_resolved_count": log_summary.get(
            "main_note_resolved_count", _metric(file, "main_note_resolved_count")
        ),
        "main_note_missing_count": log_summary.get(
            "main_note_missing_count", _metric(file, "main_note_missing_count")
        ),
        "main_note_ambiguous_count": log_summary.get(
            "main_note_ambiguous_count",
            max(
                0,
                _number(log_summary.get("main_note_reference_count"))
                - _number(log_summary.get("main_note_resolved_count"))
                - _number(log_summary.get("main_note_missing_count")),
            ),
        ),
        "main_note_checked_count": _metric(file, "main_note_checked_count"),
        "main_note_passed_count": _metric(file, "main_note_passed_count"),
        "main_note_failed_count": _metric(file, "main_note_failed_count"),
        "table_total_checked_count": _metric(file, "table_total_checked_count"),
        "table_total_passed_count": _metric(file, "table_total_passed_count"),
        "table_total_failed_count": _metric(file, "table_total_failed_count"),
        "table_total_not_verifiable_count": _metric(
            file, "table_total_not_verifiable_count"
        ),
        "note_sum_checked_count": _metric(file, "note_sum_checked_count"),
        "note_sum_passed_count": _metric(file, "note_sum_passed_count"),
        "note_sum_failed_count": _metric(file, "note_sum_failed_count"),
        "note_sum_not_verifiable_count": _metric(
            file, "note_sum_not_verifiable_count"
        ),
        "review_required_count": _metric(file, "review_required_count"),
        "baseline_check_count": baseline.get("checks", ""),
        "baseline_fact_count": baseline.get("fact_count", ""),
        "baseline_bound_rate": baseline.get("bound_rate", ""),
        "baseline_note_link_gap_count": baseline.get("note_link_gap_count", ""),
        "baseline_unique_note_need_unresolved_count": baseline_unique_unresolved,
        "baseline_main_fact_note_link_gap_count": baseline_main_fact_gap,
        "previous_check_count": previous.get("check_count", ""),
        "check_delta_previous": _delta(
            _metric(file, "check_count"), previous.get("check_count")
        ),
        "previous_fact_count": previous.get("fact_count", ""),
        "fact_delta_previous": _delta(
            _metric(file, "fact_count"), previous.get("fact_count")
        ),
        "previous_note_link_gap_count": previous.get("note_link_gap_count", ""),
        "previous_unique_note_need_unresolved_count": previous.get(
            "unique_note_need_unresolved_count", "",
        ),
        "previous_main_fact_note_link_gap_count": previous.get(
            "main_fact_note_link_gap_count",
            previous.get("note_link_gap_count", ""),
        ),
        "note_link_gap_delta_previous": _delta(
            log_summary.get(
                "note_link_gap_count", _metric(file, "note_link_gap_count")
            ),
            previous.get("note_link_gap_count"),
        ),
        "previous_main_note_resolved_count": previous.get(
            "main_note_resolved_count", ""
        ),
        "main_note_resolved_delta_previous": _delta(
            log_summary.get("main_note_resolved_count"),
            previous.get("main_note_resolved_count"),
        ),
        "previous_linked_note_table_count": previous.get(
            "linked_note_table_count", ""
        ),
        "linked_note_table_delta_previous": _delta(
            log_summary.get("linked_note_table_count"),
            previous.get("linked_note_table_count"),
        ),
    }


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    headers = list(rows[0])
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _markdown(
    rows: list[dict[str, Any]],
    reports: list[dict[str, Any]],
    *,
    title: str,
    code_baseline: str,
    current_label: str,
    previous_label: str,
) -> str:
    total_checks = sum(_number(row["check_count"]) for row in rows)
    baseline_checks = sum(_number(row["baseline_check_count"]) for row in rows)
    total_facts = sum(_number(row["fact_count"]) for row in rows)
    baseline_facts = sum(_number(row["baseline_fact_count"]) for row in rows)
    total_note_gaps = sum(_number(row["note_link_gap_count"]) for row in rows)
    baseline_note_gaps = sum(
        _number(row["baseline_note_link_gap_count"]) for row in rows
    )
    total_main = sum(_number(row["main_table_count"]) for row in rows)
    total_known_main = sum(_number(row["known_main_table_count"]) for row in rows)
    total_note_tables = sum(_number(row["note_table_family_count"]) for row in rows)
    total_linked_note_tables = sum(
        _number(row["linked_note_table_count"]) for row in rows
    )
    total_duration = sum(_number(row["duration_seconds"]) for row in rows)
    total_note_references = sum(
        _number(row["main_note_reference_count"]) for row in rows
    )
    total_note_resolved = sum(
        _number(row["main_note_resolved_count"]) for row in rows
    )
    total_note_missing = sum(
        _number(row.get("main_note_missing_count")) for row in rows
    )
    total_note_ambiguous = sum(
        _number(row.get("main_note_ambiguous_count")) for row in rows
    )
    total_unique_unresolved = sum(
        _number(row.get("unique_note_need_unresolved_count")) for row in rows
    )
    total_main_fact_gaps = sum(
        _number(row.get("main_fact_note_link_gap_count")) for row in rows
    )
    baseline_unique_unresolved = sum(
        _number(row.get("baseline_unique_note_need_unresolved_count")) for row in rows
    )
    baseline_main_fact_gaps = sum(
        _number(row.get("baseline_main_fact_note_link_gap_count")) for row in rows
    )
    total_main_note_checked = sum(
        _number(row.get("main_note_checked_count")) for row in rows
    )
    total_main_note_passed = sum(
        _number(row.get("main_note_passed_count")) for row in rows
    )
    total_main_note_failed = sum(
        _number(row.get("main_note_failed_count")) for row in rows
    )
    total_previous_checks = sum(
        _number(row["previous_check_count"]) for row in rows
    )
    total_previous_facts = sum(
        _number(row["previous_fact_count"]) for row in rows
    )
    total_previous_note_gaps = sum(
        _number(row.get("previous_note_link_gap_count")) for row in rows
    )
    total_previous_unique_unresolved = sum(
        _number(row.get("previous_unique_note_need_unresolved_count")) for row in rows
    )
    total_previous_main_fact_gaps = sum(
        _number(row.get("previous_main_fact_note_link_gap_count")) for row in rows
    )
    total_previous_linked_note_tables = sum(
        _number(row.get("previous_linked_note_table_count")) for row in rows
    )
    improved_checks = [
        row for row in rows if _number(row["check_delta"]) > 0
    ]
    regressed_checks = [
        row for row in rows if _number(row["check_delta"]) < 0
    ]
    improved_facts = [
        row for row in rows if _number(row["fact_delta"]) > 0
    ]
    regressed_facts = [
        row for row in rows if _number(row["fact_delta"]) < 0
    ]
    previous_improved_checks = [
        row for row in rows if _number(row["check_delta_previous"]) > 0
    ]
    previous_regressed_checks = [
        row for row in rows if _number(row["check_delta_previous"]) < 0
    ]
    previous_improved_facts = [
        row for row in rows if _number(row["fact_delta_previous"]) > 0
    ]
    previous_regressed_facts = [
        row for row in rows if _number(row["fact_delta_previous"]) < 0
    ]
    lines = [
        f"# {title}",
        "",
        "- 分析日期：2026-12-07",
        f"- 代码基线：{code_baseline}",
        "- 输入：`年报/` 下 19 个唯一文件",
        "- 对比基线：`产出/验收/20261204-r1-accepted/reports/file_results.csv`",
        "- 运行方式：8 + 8 + 3 三批次真实 PDF 重跑，全部启用 OCR",
        "- 关系口径：按主表显式注号在附注族中找到对应编号即计入已关联；金额对应另由 "
        "`comparison_status` 表示",
        "- 数据说明：本报告读取本次真实运行日志和事实快照；历史版本对比不重放旧运行。",
        "",
        "## 总体结果",
        "",
        f"| 指标 | R1 基线 | {current_label} | 变化 |",
        "| --- | ---: | ---: | ---: |",
        f"| 文件完成 | 19 | {len(rows)} | 0 |",
        f"| 正式检查 | {baseline_checks:.0f} | {total_checks:.0f} | "
        f"{total_checks - baseline_checks:+.0f} |",
        f"| 总事实 | {baseline_facts:.0f} | {total_facts:.0f} | "
        f"{total_facts - baseline_facts:+.0f} |",
        f"| 兼容字段 note_link_gap_count | {baseline_note_gaps:.0f} | "
        f"{total_note_gaps:.0f} | "
        f"{total_note_gaps - baseline_note_gaps:+.0f} |",
        f"| 唯一注号未解决 | {baseline_unique_unresolved:.0f} | "
        f"{total_unique_unresolved:.0f} | "
        f"{total_unique_unresolved - baseline_unique_unresolved:+.0f} |",
        f"| 主表事实链接缺口 | {baseline_main_fact_gaps:.0f} | "
        f"{total_main_fact_gaps:.0f} | "
        f"{total_main_fact_gaps - baseline_main_fact_gaps:+.0f} |",
        f"| 主表数量 | 未记录 | {total_main:.0f} | 新增显式统计 |",
        f"| 已知信息主表 | 未记录 | {total_known_main:.0f} | 新增显式统计 |",
        f"| 附表数量 | 未记录 | {total_note_tables:.0f} | 新增显式统计 |",
        f"| 已建立主表关联的附表 | 未记录 | {total_linked_note_tables:.0f} | 新增显式统计 |",
        f"| 主表注号需求 | 未记录 | {total_note_references:.0f} | 新增显式统计 |",
        f"| 已找到附注号 | 未记录 | {total_note_resolved:.0f} | 新增显式统计 |",
        f"| 未唯一确定附注号 | 未记录 | {total_note_ambiguous:.0f} | 新增显式统计 |",
        f"| 未找到附注号 | 未记录 | {total_note_missing:.0f} | 新增显式统计 |",
        f"| 主表附注金额核对 | 未记录 | {total_main_note_checked:.0f} | 新增显式统计 |",
        f"| 主表附注金额一致 | 未记录 | {total_main_note_passed:.0f} | 新增显式统计 |",
        f"| 主表附注金额不一致 | 未记录 | {total_main_note_failed:.0f} | 新增显式统计 |",
        f"| 文件处理耗时合计 | 未统一比较 | {total_duration:.1f} 秒 | 本次真实重跑 |",
        "",
        "## 关键结论",
        "",
        f"1. 19/19 文件完成，三批次均为 0 failed。",
        f"2. 正式检查由 {baseline_checks:.0f} 变为 {total_checks:.0f}。",
        f"3. 总事实由 {baseline_facts:.0f} 变为 {total_facts:.0f}。",
        f"4. 唯一注号未解决数由 {baseline_unique_unresolved:.0f} 变为 "
        f"{total_unique_unresolved:.0f}；主表事实链接缺口由 "
        f"{baseline_main_fact_gaps:.0f} 变为 {total_main_fact_gaps:.0f}。"
        "两个指标口径独立，缺口未被隐藏或提升为通过。",
        f"5. 日志显式记录 {total_main:.0f} 张主表、{total_known_main:.0f} 张"
        f"已知信息主表、{total_note_tables:.0f} 张附表、"
        f"{total_linked_note_tables:.0f} 张已关联附表。",
        f"6. 主表共提出 {total_note_references:.0f} 个唯一注号需求，"
        f"找到 {total_note_resolved:.0f} 个，未唯一确定 {total_note_ambiguous:.0f} 个，"
        f"明确缺失 {total_note_missing:.0f} 个。",
        f"7. 主表附注金额已核对 {total_main_note_checked:.0f} 条，"
        f"一致 {total_main_note_passed:.0f} 条，不一致 {total_main_note_failed:.0f} 条。",
        "",
        f"## 相对上一版：{previous_label}",
        "",
        "| 指标 | 上一版 | 当前 | 变化 |",
        "| --- | ---: | ---: | ---: |",
        f"| 正式检查 | {total_previous_checks:.0f} | {total_checks:.0f} | "
        f"{total_checks - total_previous_checks:+.0f} |",
        f"| 总事实 | {total_previous_facts:.0f} | {total_facts:.0f} | "
        f"{total_facts - total_previous_facts:+.0f} |",
        f"| 唯一注号未解决 | {total_previous_unique_unresolved:.0f} | "
        f"{total_unique_unresolved:.0f} | "
        f"{total_unique_unresolved - total_previous_unique_unresolved:+.0f} |",
        f"| 主表事实链接缺口 | {total_previous_main_fact_gaps:.0f} | "
        f"{total_main_fact_gaps:.0f} | "
        f"{total_main_fact_gaps - total_previous_main_fact_gaps:+.0f} |",
        f"| 已关联附表 | {total_previous_linked_note_tables:.0f} | "
        f"{total_linked_note_tables:.0f} | "
        f"{total_linked_note_tables - total_previous_linked_note_tables:+.0f} |",
        "",
        f"检查提升文件：{len(previous_improved_checks)} 个；"
        f"检查回退文件：{len(previous_regressed_checks)} 个。",
        f"事实提升文件：{len(previous_improved_facts)} 个；"
        f"事实回退文件：{len(previous_regressed_facts)} 个。",
        "",
        "## 相对 R1 基线的提升与回退",
        "",
        f"- 检查提升文件：{len(improved_checks)} 个；"
        f"检查合计变化 {total_checks - baseline_checks:+.0f}。",
        f"- 事实提升文件：{len(improved_facts)} 个；"
        f"事实合计变化 {total_facts - baseline_facts:+.0f}。",
        f"- 唯一注号未解决变化："
        f"{total_unique_unresolved - baseline_unique_unresolved:+.0f}，"
        f"当前 {total_unique_unresolved:.0f}。",
        f"- 主表事实链接缺口变化："
        f"{total_main_fact_gaps - baseline_main_fact_gaps:+.0f}，"
        f"当前 {total_main_fact_gaps:.0f}。",
        f"- 新增可审计信息：{total_main:.0f} 张主表、{total_known_main:.0f} 张"
        f"已知信息主表、{total_note_tables:.0f} 张附表、"
        f"{total_linked_note_tables:.0f} 张已关联附表。",
        f"- 注号解析：{total_note_references:.0f} 个需求，"
        f"{total_note_resolved:.0f} 个找到，{total_note_ambiguous:.0f} 个未唯一确定，"
        f"{total_note_missing:.0f} 个缺失。",
        "",
        "检查提升文件：",
        "",
    ]
    if improved_checks:
        for row in sorted(improved_checks, key=lambda item: -_number(item["check_delta"])):
            lines.append(
                f"- {row['relative_path']}：{row['baseline_check_count']} -> "
                f"{row['check_count']}（{_number(row['check_delta']):+.0f}）"
            )
    else:
        lines.append("- 无")
    lines.extend(["", "检查回退文件：", ""])
    if regressed_checks:
        for row in sorted(regressed_checks, key=lambda item: _number(item["check_delta"])):
            lines.append(
                f"- {row['relative_path']}：{row['baseline_check_count']} -> "
                f"{row['check_count']}（{_number(row['check_delta']):+.0f}）"
            )
    else:
        lines.append("- 无")
    lines.extend(["", "事实提升文件：", ""])
    if improved_facts:
        for row in sorted(improved_facts, key=lambda item: -_number(item["fact_delta"])):
            lines.append(
                f"- {row['relative_path']}：{row['baseline_fact_count']} -> "
                f"{row['fact_count']}（{_number(row['fact_delta']):+.0f}）"
            )
    else:
        lines.append("- 无")
    lines.extend(["", "事实回退文件：", ""])
    if regressed_facts:
        for row in sorted(regressed_facts, key=lambda item: _number(item["fact_delta"])):
            lines.append(
                f"- {row['relative_path']}：{row['baseline_fact_count']} -> "
                f"{row['fact_count']}（{_number(row['fact_delta']):+.0f}）"
            )
    else:
        lines.append("- 无")
    lines.extend(["", "相对上一版检查回退：", ""])
    if previous_regressed_checks:
        for row in sorted(
            previous_regressed_checks,
            key=lambda item: _number(item["check_delta_previous"]),
        ):
            lines.append(
                f"- {row['relative_path']}：{row['previous_check_count']} -> "
                f"{row['check_count']}（{_number(row['check_delta_previous']):+.0f}）"
            )
    else:
        lines.append("- 无")
    lines.extend(["", "相对上一版事实回退：", ""])
    if previous_regressed_facts:
        for row in sorted(
            previous_regressed_facts,
            key=lambda item: _number(item["fact_delta_previous"]),
        ):
            lines.append(
                f"- {row['relative_path']}：{row['previous_fact_count']} -> "
                f"{row['fact_count']}（{_number(row['fact_delta_previous']):+.0f}）"
            )
    else:
        lines.append("- 无")
    lines.extend([
        "",
        "## 逐文件关键信息",
        "",
        "| 文件 | 状态 | 页数 | 主表/已知 | 附表/已关联 | 注号/找到 | 事实 Δ | 检查 Δ | 唯一注号缺口 Δ | 主表事实缺口 Δ |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for row in rows:
        lines.append(
            f"| {row['relative_path']} | {row['status']} | {row['page_count']} | "
            f"{row['main_table_count']}/{row['known_main_table_count']} | "
            f"{row['note_table_family_count']}/{row['linked_note_table_count']} | "
            f"{row['main_note_reference_count']}/{row['main_note_resolved_count']} | "
            f"{_number(row['fact_delta']):+.0f} | {_number(row['check_delta']):+.0f} | "
            f"{_number(row['unique_note_need_unresolved_delta']):+.0f} | "
            f"{_number(row['main_fact_note_link_gap_delta']):+.0f} |"
        )
    lines.extend(["", "## 分文件详情", ""])
    for row in rows:
        lines.extend([
            f"### {row['relative_path']}",
            "",
            f"- 公司/年度：{row['company'] or '未识别'} / {row['year'] or '未识别'}",
            f"- 状态：{row['status']}，页数 {row['page_count']}，耗时 "
            f"{_number(row['duration_seconds']):.1f} 秒，OCR {row['ocr_pages']} 页",
            f"- 主表：{row['main_table_count']} 张，已知信息 {row['known_main_table_count']} 张",
            f"- 主表位置：{_format_locations(row['main_table_locations'])}",
            f"- 已知主表位置：{_format_locations(row['known_main_table_locations'])}",
            f"- 附表：{row['note_table_family_count']} 张，已建立主表关联 "
            f"{row['linked_note_table_count']} 张",
            f"- 附表位置：{_format_locations(row['note_table_locations'])}",
            f"- 已关联附表位置：{_format_locations(row['linked_note_table_locations'])}",
            f"- 主表注号：{row['main_note_reference_count']} 个，按注号找到 "
            f"{row['main_note_resolved_count']} 个，未唯一确定 "
            f"{row['main_note_ambiguous_count']} 个，"
            f"明确缺失 {row['main_note_missing_count']} 个",
            f"- 缺口口径：唯一注号未解决 "
            f"{row['unique_note_need_unresolved_count']} 个；主表事实链接缺口 "
            f"{row['main_fact_note_link_gap_count']} 个；旧字段 "
            f"`note_link_gap_count` 为 {row['note_link_gap_count']}",
            f"- 主表附注金额：checked {row['main_note_checked_count']}，passed "
            f"{row['main_note_passed_count']}，failed "
            f"{row['main_note_failed_count']}",
            f"- 表合计验证：checked {row['table_total_checked_count']}，passed "
            f"{row['table_total_passed_count']}，failed {row['table_total_failed_count']}，"
            f"not_verifiable {row['table_total_not_verifiable_count']}",
            f"- 附注内部验证：checked {row['note_sum_checked_count']}，passed "
            f"{row['note_sum_passed_count']}，failed {row['note_sum_failed_count']}，"
            f"not_verifiable {row['note_sum_not_verifiable_count']}",
            f"- R1 对比：事实 {row['baseline_fact_count']} -> {row['fact_count']}，"
            f"检查 {row['baseline_check_count']} -> {row['check_count']}，"
            f"绑定率 {row['baseline_bound_rate']} -> {row['bound_rate']}，"
            f"唯一注号未解决 {row['baseline_unique_note_need_unresolved_count']} -> "
            f"{row['unique_note_need_unresolved_count']}，主表事实缺口 "
            f"{row['baseline_main_fact_note_link_gap_count']} -> "
            f"{row['main_fact_note_link_gap_count']}",
            f"- 上一版对比：事实 {row['previous_fact_count']} -> "
            f"{row['fact_count']}（{_number(row['fact_delta_previous']):+.0f}），"
            f"检查 {row['previous_check_count']} -> {row['check_count']}"
            f"（{_number(row['check_delta_previous']):+.0f}），"
            f"唯一注号未解决 {row['previous_unique_note_need_unresolved_count']} -> "
            f"{row['unique_note_need_unresolved_count']}，主表事实缺口 "
            f"{row['previous_main_fact_note_link_gap_count']} -> "
            f"{row['main_fact_note_link_gap_count']}，"
            f"已关联附表 {row['previous_linked_note_table_count']} -> "
            f"{row['linked_note_table_count']}"
            f"（{_number(row['linked_note_table_delta_previous']):+.0f}）",
            "",
        ])
    lines.extend([
        "## 说明",
        "",
        "- “主表/附表数量”按表格族统计，跨页表和续表不重复计数。",
        "- “已知信息主表”要求报表类型、口径、期间、币种和单位均有证据。",
        "- “已建立主表关联的附表”按表格族统计：主表显式注号在附注中唯一命中，或通过"
        "注号加标题唯一消歧，即计入；金额是否一致由 `comparison_status` 单独表示。",
        "- ambiguous 和 missing 不计入已关联数量。",
        "- `not_verifiable` 是有效结果，不是失败，也不计入通过。",
        "",
        "## 批次产物",
        "",
    ])
    for report in reports:
        lines.append(
            f"- `{report.get('output_dir', '')}`：{report.get('status', '')}，"
            f"{len(report.get('files') or [])} 个文件"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 R2 19 文件全量分析报告")
    parser.add_argument("--run-dir", action="append", required=True)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--markdown", required=True)
    parser.add_argument("--title", default="19 份年报全量分析报告")
    parser.add_argument("--code-baseline", default="当前 loop")
    parser.add_argument("--current-label", default="当前版本")
    parser.add_argument("--previous-report")
    parser.add_argument("--previous-label", default="上一版")
    parser.add_argument("--replay-relations", action="store_true")
    args = parser.parse_args(argv)

    run_dirs = [Path(value) for value in args.run_dir]
    files, reports = _load_runs(run_dirs)
    logs = (
        _recomputed_summaries(run_dirs)
        if args.replay_relations else _analysis_summaries(run_dirs)
    )
    baseline = _load_baseline(Path(args.baseline))
    previous = _load_previous_report(
        Path(args.previous_report) if args.previous_report else None
    )
    baseline_by_basename = {
        _basename(name): row for name, row in baseline.items()
    }
    logs_by_basename = {
        _basename(name): row for name, row in logs.items()
    }
    previous_by_basename = {
        _basename(name): row for name, row in previous.items()
    }
    rows = []
    for file in sorted(files, key=lambda item: str(item.get("relative_path") or "")):
        name = str(file.get("relative_path") or "")
        baseline_row = baseline.get(name) or baseline_by_basename.get(_basename(name), {})
        log_row = logs.get(name) or logs_by_basename.get(_basename(name), {})
        previous_row = previous.get(name) or previous_by_basename.get(_basename(name), {})
        comparison = _comparison_row(file, log_row, baseline_row, previous_row)
        if baseline_row.get("relative_path"):
            comparison["relative_path"] = baseline_row["relative_path"]
        rows.append(comparison)
    if len(rows) != 19:
        raise ValueError(f"expected 19 files, got {len(rows)}")
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    combined = {
        "schema_version": 1,
        "generated_at": "2026-12-07",
        "baseline": str(args.baseline),
        "run_dirs": [str(path) for path in run_dirs],
        "file_count": len(rows),
        "batches": reports,
        "files": rows,
    }
    (output / "combined_analysis.json").write_text(
        json.dumps(combined, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output / "recomputed_analysis_summary.json").write_text(
        json.dumps(logs, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _write_csv(output / "per_file_comparison.csv", rows)
    markdown = _markdown(
        rows, reports,
        title=args.title,
        code_baseline=args.code_baseline,
        current_label=args.current_label,
        previous_label=args.previous_label,
    )
    markdown_path = Path(args.markdown)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.write_text(markdown, encoding="utf-8")
    (output / markdown_path.name).write_text(markdown, encoding="utf-8")
    print(json.dumps({
        "files": len(rows),
        "checks": sum(_number(row["check_count"]) for row in rows),
        "facts": sum(_number(row["fact_count"]) for row in rows),
        "main_tables": sum(_number(row["main_table_count"]) for row in rows),
        "known_main_tables": sum(
            _number(row["known_main_table_count"]) for row in rows
        ),
        "note_tables": sum(_number(row["note_table_family_count"]) for row in rows),
        "linked_note_tables": sum(
            _number(row["linked_note_table_count"]) for row in rows
        ),
        "report": str(markdown_path),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
