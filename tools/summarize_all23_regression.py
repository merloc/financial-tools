"""Generate a per-file L1/L2/L3 regression statistics document."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


LEVELS = (
    ("L1", "main_table_total_checks", "主表内部"),
    ("L2", "main_note_relation_rows", "主表到附注"),
    ("L3", "note_internal_checks", "附注内部"),
)


def _integer(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _rate(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "—"
    return f"{numerator / denominator:.1%}"


def _empty_levels() -> dict[str, dict[str, int]]:
    return {
        level: {
            "candidate": 0,
            "executed": 0,
            "passed": 0,
            "failed": 0,
            "not_verifiable": 0,
            "ambiguous": 0,
            "not_applicable": 0,
            "reference_not_applicable": 0,
            "source_not_disclosed": 0,
            "deterministic": 0,
            "conserved": 0,
        }
        for level, _domain, _label in LEVELS
    }


def _level_metrics(summary: dict[str, Any], domain: str) -> dict[str, int]:
    raw = dict((summary.get("state_domains") or {}).get(domain) or {})
    candidate = _integer(raw.get("candidate"))
    passed = _integer(raw.get("passed"))
    failed = _integer(raw.get("failed"))
    executed = _integer(raw.get("executed"))
    if not executed:
        executed = passed + failed
    not_verifiable = _integer(raw.get("not_verifiable"))
    ambiguous = _integer(raw.get("candidate_ambiguous"))
    not_applicable = _integer(raw.get("not_applicable"))
    reference_not_applicable = _integer(raw.get("reference_not_applicable"))
    source_not_disclosed = _integer(raw.get("source_not_disclosed"))
    return {
        "candidate": candidate,
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "not_verifiable": not_verifiable,
        "ambiguous": ambiguous,
        "not_applicable": not_applicable,
        "reference_not_applicable": reference_not_applicable,
        "source_not_disclosed": source_not_disclosed,
        "deterministic": (
            executed + reference_not_applicable + source_not_disclosed
        ),
        "conserved": int(
            candidate
            == passed + failed + not_verifiable + ambiguous
            + reference_not_applicable + source_not_disclosed
        ),
    }


def _verification_metrics(raw: dict[str, Any]) -> dict[str, int]:
    candidate = _integer(raw.get("candidates"))
    passed = _integer(raw.get("passed"))
    failed = _integer(raw.get("failed"))
    executed = _integer(raw.get("checked"))
    if not executed:
        executed = passed + failed
    not_verifiable = _integer(raw.get("not_verifiable"))
    ambiguous = _integer(raw.get("candidate_ambiguous"))
    not_applicable = _integer(raw.get("not_applicable"))
    reference_not_applicable = _integer(raw.get("reference_not_applicable"))
    source_not_disclosed = _integer(raw.get("source_not_disclosed"))
    return {
        "candidate": candidate,
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "not_verifiable": not_verifiable,
        "ambiguous": ambiguous,
        "not_applicable": not_applicable,
        "reference_not_applicable": reference_not_applicable,
        "source_not_disclosed": source_not_disclosed,
        "deterministic": (
            executed + reference_not_applicable + source_not_disclosed
        ),
        "conserved": int(
            candidate
            == passed + failed + not_verifiable + ambiguous
            + reference_not_applicable + source_not_disclosed
        ),
    }


def _verification_levels(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    diagnostics = json.loads(path.read_text(encoding="utf-8"))

    def find(value: Any) -> dict[str, Any] | None:
        if isinstance(value, dict):
            verification = value.get("verification")
            if (
                isinstance(verification, dict)
                and isinstance(verification.get("levels"), dict)
            ):
                return verification["levels"]
            for nested in value.values():
                found = find(nested)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for nested in value:
                found = find(nested)
                if found is not None:
                    return found
        return None

    return find(diagnostics) or {}


def _record(run_dir: Path) -> list[dict[str, Any]]:
    by_path: dict[str, dict[str, Any]] = {}
    for summary_path in sorted((run_dir / "artifacts").glob("*/r2_summary.json")):
        data = json.loads(summary_path.read_text(encoding="utf-8"))
        verification_levels = _verification_levels(summary_path.parent / "diagnostics.json")
        metrics: dict[str, dict[str, int]] = {}
        for level, domain, _label in LEVELS:
            raw = verification_levels.get(level)
            if isinstance(raw, dict):
                metrics[level] = _verification_metrics(raw)
            else:
                metrics[level] = _level_metrics(data, domain)
        name = str(data.get("source_name") or "")
        by_path[name] = {
            "file": name,
            "main_table_count": _integer(data.get("main_table_count")),
            "verified_main_table_count": _integer(
                data.get("verified_main_table_count")
            ),
            "fact_count": _integer(data.get("total_fact_count")),
            "levels": metrics,
        }
    file_results = json.loads(
        (run_dir / "reports" / "file_results.json").read_text(encoding="utf-8")
    )
    for item in file_results:
        name = str(item.get("relative_path") or "")
        record = by_path.get(name)
        if record is None and name:
            matches = [
                key for key in by_path
                if key == name
                or key.endswith("/" + name)
                or name.endswith("/" + key)
            ]
            if len(matches) == 1:
                record = by_path.pop(matches[0])
                record["file"] = name
                by_path[name] = record
        if record is None:
            record = {
                "file": name,
                "main_table_count": 0,
                "verified_main_table_count": 0,
                "fact_count": 0,
                "levels": _empty_levels(),
            }
            by_path[name] = record
        metrics = dict(item.get("metrics") or {})
        record["pages"] = _integer(item.get("page_count"))
        record["status"] = str(item.get("status") or "")
        record["duration_seconds"] = float(item.get("duration_seconds") or 0.0)
        record["check_count"] = _integer(metrics.get("check_count"))
        record["ocr_pages"] = _integer(metrics.get("ocr_pages"))
        record["ocr_attempted_pages"] = _integer(metrics.get("ocr_attempted_pages"))
        record["ocr_accepted_pages"] = _integer(metrics.get("ocr_accepted_pages"))
        record["ocr_numeric_gain"] = _integer(metrics.get("ocr_numeric_gain"))
        record["unreadable_pages"] = _integer(metrics.get("unreadable_pages"))
    return sorted(by_path.values(), key=lambda item: item["file"])


def _overview_table(records: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 年报 | 页数 | 主表族（已验证） | 事实 | 检查项 | L1 完成率 | L2 完成率 | L2 执行完成率 | L3 完成率 | L1 一致率 | L2 一致率 | L3 一致率 | 失败合计 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in records:
        levels = item["levels"]
        failures = sum(levels[level]["failed"] for level, _domain, _label in LEVELS)
        lines.append(
            "| "
            + " | ".join((
                item["file"],
                str(item.get("pages", 0)),
                f"{item['verified_main_table_count']}/{item['main_table_count']}",
                str(item["fact_count"]),
                str(item.get("check_count", 0)),
                _rate(
                    levels["L1"]["executed"],
                    levels["L1"]["candidate"],
                ),
                _rate(
                    levels["L2"]["executed"],
                    levels["L2"]["candidate"],
                ),
                _rate(
                    levels["L2"]["deterministic"],
                    levels["L2"]["candidate"],
                ),
                _rate(
                    levels["L3"]["executed"],
                    levels["L3"]["candidate"],
                ),
                _rate(
                    levels["L1"]["passed"],
                    levels["L1"]["executed"],
                ),
                _rate(
                    levels["L2"]["passed"],
                    levels["L2"]["executed"],
                ),
                _rate(
                    levels["L3"]["passed"],
                    levels["L3"]["executed"],
                ),
                str(failures),
            ))
            + " |"
        )
    return lines


def _level_table(
    records: list[dict[str, Any]],
    level: str,
) -> list[str]:
    lines = [
        "| 年报 | 候选 | 已计算 | 一致 | 失败 | 不可核对 | 候选歧义 | 注号不适用 | 源文未披露 | 执行完成率 | 完成率 | 一致率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in records:
        values = item["levels"][level]
        lines.append(
            "| "
            + " | ".join((
                item["file"],
                str(values["candidate"]),
                str(values["executed"]),
                str(values["passed"]),
                str(values["failed"]),
                str(values["not_verifiable"]),
                str(values["ambiguous"]),
                str(values["reference_not_applicable"]),
                str(values["source_not_disclosed"]),
                _rate(values["deterministic"], values["candidate"]),
                _rate(values["executed"], values["candidate"]),
                _rate(values["passed"], values["executed"]),
            ))
            + " |"
        )
    return lines


def _aggregate_table(records: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 层级 | 候选 | 已计算 | 一致 | 失败 | 不可核对 | 候选歧义 | 注号不适用 | 源文未披露 | 执行完成率 | 完成率 | 一致率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for level, _domain, label in LEVELS:
        values = [item["levels"][level] for item in records]
        candidate = sum(item["candidate"] for item in values)
        executed = sum(item["executed"] for item in values)
        passed = sum(item["passed"] for item in values)
        failed = sum(item["failed"] for item in values)
        not_verifiable = sum(item["not_verifiable"] for item in values)
        ambiguous = sum(item["ambiguous"] for item in values)
        not_applicable = sum(item["not_applicable"] for item in values)
        reference_not_applicable = sum(
            item["reference_not_applicable"] for item in values
        )
        source_not_disclosed = sum(
            item["source_not_disclosed"] for item in values
        )
        deterministic = executed + reference_not_applicable + source_not_disclosed
        lines.append(
            "| "
            + " | ".join((
                f"{level} {label}",
                str(candidate),
                str(executed),
                str(passed),
                str(failed),
                str(not_verifiable),
                str(ambiguous),
                str(reference_not_applicable),
                str(source_not_disclosed),
                _rate(deterministic, candidate),
                _rate(executed, candidate),
                _rate(passed, executed),
            ))
            + " |"
        )
    totals = {
        key: sum(
            item["levels"][level][key]
            for item in records
            for level, _domain, _label in LEVELS
        )
        for key in (
            "candidate", "executed", "passed", "failed",
            "not_verifiable", "ambiguous", "not_applicable",
            "reference_not_applicable", "source_not_disclosed",
        )
    }
    totals["deterministic"] = (
        totals["executed"]
        + totals["reference_not_applicable"]
        + totals["source_not_disclosed"]
    )
    lines.append(
        "| "
        + " | ".join((
            "全部层级",
            str(totals["candidate"]),
            str(totals["executed"]),
            str(totals["passed"]),
            str(totals["failed"]),
            str(totals["not_verifiable"]),
            str(totals["ambiguous"]),
            str(totals["reference_not_applicable"]),
            str(totals["source_not_disclosed"]),
            _rate(totals["deterministic"], totals["candidate"]),
            _rate(totals["executed"], totals["candidate"]),
            _rate(totals["passed"], totals["executed"]),
        ))
        + " |"
    )
    return lines


def _attention(records: list[dict[str, Any]]) -> list[str]:
    zero_candidates = [
        f"- `{item['file']}`："
        + "、".join(
            f"{level} 候选 0"
            for level, _domain, _label in LEVELS
            if item["levels"][level]["candidate"] == 0
        )
        for item in records
        if any(item["levels"][level]["candidate"] == 0 for level, _domain, _label in LEVELS)
    ]
    failures = [
        f"- `{item['file']}`："
        + "、".join(
            f"{level} 失败 {item['levels'][level]['failed']}"
            for level, _domain, _label in LEVELS
            if item["levels"][level]["failed"] > 0
        )
        for item in records
        if any(item["levels"][level]["failed"] > 0 for level, _domain, _label in LEVELS)
    ]
    return zero_candidates, failures


def _ocr_table(records: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 年报 | 状态 | 页数 | OCR 计划页 | 实际 OCR 页 | OCR 接受目标 | OCR 数字增量 | 不可读页 | 处理耗时（秒） |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    total = {
        "pages": 0,
        "planned": 0,
        "actual": 0,
        "accepted": 0,
        "gain": 0,
        "unreadable": 0,
        "duration": 0.0,
    }
    for item in records:
        values = (
            item.get("pages", 0),
            item.get("ocr_attempted_pages", 0),
            item.get("ocr_pages", 0),
            item.get("ocr_accepted_pages", 0),
            item.get("ocr_numeric_gain", 0),
            item.get("unreadable_pages", 0),
        )
        total["pages"] += values[0]
        total["planned"] += values[1]
        total["actual"] += values[2]
        total["accepted"] += values[3]
        total["gain"] += values[4]
        total["unreadable"] += values[5]
        total["duration"] += float(item.get("duration_seconds") or 0.0)
        lines.append(
            "| "
            + " | ".join((
                item["file"],
                str(item.get("status") or ""),
                str(values[0]),
                str(values[1]),
                str(values[2]),
                str(values[3]),
                str(values[4]),
                str(values[5]),
                f"{float(item.get('duration_seconds') or 0.0):.1f}",
            ))
            + " |"
        )
    lines.append(
        "| "
        + " | ".join((
            "合计",
            "",
            str(total["pages"]),
            str(total["planned"]),
            str(total["actual"]),
            str(total["accepted"]),
            str(total["gain"]),
            str(total["unreadable"]),
            f"{total['duration']:.1f}",
        ))
        + " |"
    )
    return lines


def _manifest(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "manifest.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def render(run_dir: Path) -> str:
    batch = json.loads(
        (run_dir / "reports" / "batch_summary.json").read_text(encoding="utf-8")
    )
    report = dict(batch.get("report") or {})
    manifest = _manifest(run_dir)
    execution = dict(
        ((manifest.get("run_parameters") or {}).get("execution") or {})
    )
    ocr_enabled = execution.get("ocr_enabled")
    execution_note = str(manifest.get("execution_note") or "").strip()
    ocr_runtime = dict(manifest.get("ocr_runtime") or {})
    ocr_version = str(ocr_runtime.get("version") or "未知")
    if ocr_version.lower() == "未知":
        ocr_version_label = "Tesseract 版本未知"
    elif ocr_version.lower().startswith("tesseract "):
        ocr_version_label = "Tesseract " + ocr_version.split(maxsplit=1)[1]
    else:
        ocr_version_label = f"Tesseract {ocr_version}"
    ocr_languages = "、".join(
        str(item) for item in (ocr_runtime.get("languages") or ())
    ) or "未检测"
    records = _record(run_dir)
    zero_lines, failure_lines = _attention(records)
    completed = sum(item.get("status") == "done" for item in records)
    incomplete = len(records) - completed
    if ocr_enabled is True:
        ocr_description = (
            f"启用 OCR（`ocr_enabled=true`；{ocr_version_label}；"
            f"语言 {ocr_languages}）"
        )
        title = "# 全 23 份年报 L1/L2/L3 OCR 回归统计"
        ocr_boundary = [
            "- 本次按当前生产配置启用 OCR，扫描版 PDF 和缺数区域按 OCR 计划执行。",
            "- “OCR 接受目标”按已接受尝试/目标计数，同一页可能产生多个目标，因此可能高于实际 OCR 页数。",
            "- OCR 未命中、低置信或超过预算的区域仍可能保留为不可核对。",
            "- 该结果代表启用 OCR 补证后的全量生产链表现。",
        ]
    elif ocr_enabled is False:
        ocr_description = "文本层回归，显式禁用 OCR（`ocr_enabled=false`）"
        title = "# 全 23 份年报 L1/L2/L3 回归统计"
        ocr_boundary = [
            "- 本次明确禁用 OCR，因此扫描版 PDF、纯图片表格或无法从文本层恢复的报表可能表现为候选为 0 或完成率偏低。",
            "- 该结果只衡量文本层生产链，不代表启用 OCR 后的业务结果。",
        ]
    else:
        ocr_description = "未在 manifest 中记录 OCR 开关"
        title = "# 全 23 份年报 L1/L2/L3 回归统计"
        ocr_boundary = [
            "- 批次清单未记录 `ocr_enabled`，无法确认本次是否启用了 OCR。",
        ]
    planned = sum(item.get("ocr_attempted_pages", 0) for item in records)
    actual = sum(item.get("ocr_pages", 0) for item in records)
    accepted = sum(item.get("ocr_accepted_pages", 0) for item in records)
    numeric_gain = sum(item.get("ocr_numeric_gain", 0) for item in records)
    unreadable = sum(item.get("unreadable_pages", 0) for item in records)
    if ocr_enabled is True:
        ocr_summary = (
            f"本次计划 OCR {planned} 页，实际 OCR {actual} 页，"
            f"接受 {accepted} 个目标，新增数字 {numeric_gain} 个，"
            f"不可读 {unreadable} 页。"
        )
    elif ocr_enabled is False:
        ocr_summary = (
            f"本次禁用 OCR；计划标记 {planned} 页，实际 OCR {actual} 页，"
            f"不可读 {unreadable} 页。"
        )
    else:
        ocr_summary = "批次清单未记录 OCR 开关，无法判断 OCR 的执行状态。"
    lines = [
        title,
        "",
        f"- 批次：`{report.get('run_id', '')}`",
        f"- 状态：{report.get('status', '')}，{completed}/{len(records)} 完成，{incomplete} 未完成",
        f"- 输入目录：`{report.get('input_root', '')}`",
        f"- 运行耗时：{report.get('duration_seconds', 0):.1f} 秒",
        f"- 产物目录：`{run_dir}`",
        *([f"- 执行说明：{execution_note}"] if execution_note else []),
        f"- 回归方式：{ocr_description}。",
        "",
        "统计口径：",
        "",
        "- 完成率 = 已计算 / 候选；已计算 = 一致 + 失败。",
        "- 执行完成率 = (已计算 + 注号不适用 + 源文未披露) / 候选。",
        "- 一致率 = 一致 / 已计算；候选为 0 或没有已计算结果时显示 `—`。",
        "- 不可核对为无法判断的检查；候选歧义单独列出，不并入不可核对。",
        "- 注号不适用与源文未披露都是确定结论，不计入一致，也不从候选删除。",
        "- 单小项不适用属于跳过域，不计入候选守恒等式。",
        "- 状态守恒：候选 = 一致 + 失败 + 注号不适用 + 源文未披露 + 不可核对 + 候选歧义。",
        "",
        "## 一、逐文件总览",
        "",
        *_overview_table(records),
        "",
        "## 二、三层汇总",
        "",
        *_aggregate_table(records),
        "",
        "## 三、OCR 执行情况",
        "",
        ocr_summary,
        "",
        *_ocr_table(records),
        "",
        "## 四、L1 主表内部明细",
        "",
        *_level_table(records, "L1"),
        "",
        "## 五、L2 主表到附注明细",
        "",
        *_level_table(records, "L2"),
        "",
        "## 六、L3 附注内部明细",
        "",
        *_level_table(records, "L3"),
        "",
        "## 七、重点说明",
        "",
        "### 无候选或部分层级无候选",
        "",
        *(zero_lines or ["- 无"]),
        "",
        "### 存在确定失败的文件",
        "",
        *(failure_lines or ["- 无"]),
        "",
        "### OCR 回归边界",
        "",
        *ocr_boundary,
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    text = render(args.run_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
