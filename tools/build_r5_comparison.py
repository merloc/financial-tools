#!/usr/bin/env python3
"""Build a deterministic before/after comparison for R5 batch outputs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Iterable


METRICS = (
    "fact_count",
    "check_count",
    "main_note_reference_count",
    "main_note_resolved_count",
    "main_note_ambiguous_count",
    "main_note_missing_count",
    "unique_note_need_unresolved_count",
    "main_note_fact_need_count",
    "main_note_fact_need_unresolved_count",
    "main_fact_note_link_gap_count",
    "main_note_checked_count",
    "main_note_passed_count",
    "main_note_failed_count",
)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _report_files(path: Path) -> dict[str, dict[str, Any]]:
    payload = _load_json(path)
    report = dict(payload.get("report") or payload)
    rows = {}
    for row in report.get("files") or []:
        name = str(row.get("relative_path") or "")
        if name:
            rows[name] = dict(row)
    if rows:
        return rows
    rows = {}
    for row in payload.get("comparisons") or []:
        name = str(row.get("file") or "")
        if name:
            rows[name] = dict(row)
    return rows


def _merge(paths: Iterable[str]) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for value in paths:
        path = Path(value)
        if path.is_dir():
            path = path / "reports" / "batch_summary.json"
            if not path.is_file():
                path = Path(value) / "batch_summary.json"
        for name, row in _report_files(path).items():
            merged[name] = row
    return merged


def _metric(row: dict[str, Any], name: str) -> int | float | None:
    metric = (row.get("metrics") or {}).get(name)
    if isinstance(metric, dict):
        value = metric.get("value")
    elif name in row:
        value = row.get(name)
    elif name == "check_count":
        value = row.get("checks_after")
    elif name == "main_note_ambiguous_count":
        reference = _metric(row, "main_note_reference_count")
        resolved = _metric(row, "main_note_resolved_count")
        missing = _metric(row, "main_note_missing_count")
        value = (
            max(0, float(reference) - float(resolved) - float(missing))
            if None not in (reference, resolved, missing) else None
        )
    elif name == "unique_note_need_unresolved_count":
        value = row.get("unique_note_need_unresolved_after")
        if value is None:
            ambiguous = _metric(row, "main_note_ambiguous_count")
            missing = _metric(row, "main_note_missing_count")
            value = (
                float(ambiguous) + float(missing)
                if None not in (ambiguous, missing) else None
            )
    elif name == "main_fact_note_link_gap_count":
        value = row.get("main_fact_note_link_gap_after")
        if value is None:
            value = _metric(row, "note_link_gap_count")
    elif name == "main_note_fact_need_unresolved_count":
        value = row.get("main_note_fact_need_unresolved_after")
    else:
        value = None
    return value if isinstance(value, (int, float)) else None


def _delta(before: int | float | None, after: int | float | None) -> int | float | None:
    if before is None or after is None:
        return None
    return round(float(after) - float(before), 6)


def build_comparison(
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    rows = []
    for name in sorted(set(before) | set(after)):
        before_row = before.get(name, {})
        after_row = after.get(name, {})
        metrics = {}
        for metric in METRICS:
            before_value = _metric(before_row, metric)
            after_value = _metric(after_row, metric)
            metrics[metric] = {
                "before": before_value,
                "after": after_value,
                "delta": _delta(before_value, after_value),
            }
        check_delta = metrics["check_count"]["delta"]
        resolved_delta = metrics["main_note_resolved_count"]["delta"]
        unresolved_delta = metrics["unique_note_need_unresolved_count"]["delta"]
        gap_delta = metrics["main_fact_note_link_gap_count"]["delta"]
        if check_delta is not None and check_delta < 0:
            conclusion = "regressed_checks"
        elif resolved_delta is not None and resolved_delta < 0:
            conclusion = "regressed_resolved"
        elif unresolved_delta is not None and unresolved_delta > 0:
            conclusion = "regressed_unresolved"
        elif gap_delta is not None and gap_delta > 0:
            conclusion = "regressed_fact_gap"
        elif any(
            value is not None and value > 0
            for value in (check_delta, resolved_delta)
        ) or any(
            value is not None and value < 0
            for value in (unresolved_delta, gap_delta)
        ):
            conclusion = "improved"
        else:
            conclusion = "unchanged"
        rows.append({
            "relative_path": name,
            "before_status": before_row.get("status", ""),
            "after_status": after_row.get("status", ""),
            "metrics": metrics,
            "conclusion": conclusion,
        })
    totals = {
        metric: {
            side: sum(
                float(row["metrics"][metric][side] or 0)
                for row in rows
            )
            for side in ("before", "after")
        }
        for metric in METRICS
    }
    for metric, values in totals.items():
        values["delta"] = round(values["after"] - values["before"], 6)
    return {
        "schema_version": 1,
        "file_count": len(rows),
        "before_file_count": len(before),
        "after_file_count": len(after),
        "totals": totals,
        "files": rows,
    }


def _markdown(payload: dict[str, Any]) -> str:
    totals = payload["totals"]
    lines = [
        "# R5.2 19份年报修改前后效果对比",
        "",
        f"- 修改前文件数：{payload['before_file_count']}",
        f"- 修改后文件数：{payload['after_file_count']}",
        "",
        "## 全量合计",
        "",
        "| 指标 | 修改前 | 修改后 | 变化 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for metric in METRICS:
        row = totals[metric]
        lines.append(
            f"| `{metric}` | {row['before']:.0f} | {row['after']:.0f} | "
            f"{row['delta']:+.0f} |"
        )
    lines.extend([
        "",
        "## 逐文件",
        "",
        "| 文件 | facts 前/后 | checks 前/后 | resolved 前/后 | 唯一未解决 前/后 | 事实需求未解决 前/后 | 主表事实缺口 前/后 | 金额核对 前/后 | 结论 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ])
    for row in payload["files"]:
        metrics = row["metrics"]

        def pair(name: str) -> str:
            item = metrics[name]
            return f"{item['before']} / {item['after']}"

        lines.append(
            f"| {row['relative_path']} | "
            f"{pair('fact_count')} | {pair('check_count')} | "
            f"{pair('main_note_resolved_count')} | "
            f"{pair('unique_note_need_unresolved_count')} | "
            f"{pair('main_note_fact_need_unresolved_count')} | "
            f"{pair('main_fact_note_link_gap_count')} | "
            f"{pair('main_note_checked_count')} | {row['conclusion']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 R5 19 文件前后对比")
    parser.add_argument("--before", action="append", required=True)
    parser.add_argument("--after", action="append", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--markdown")
    args = parser.parse_args(argv)
    payload = build_comparison(_merge(args.before), _merge(args.after))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if args.markdown:
        markdown = Path(args.markdown)
        markdown.parent.mkdir(parents=True, exist_ok=True)
        markdown.write_text(_markdown(payload), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
