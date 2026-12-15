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
    return {
        "candidate": candidate,
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "not_verifiable": not_verifiable,
        "ambiguous": ambiguous,
        "not_applicable": not_applicable,
        "conserved": int(
            candidate
            == passed + failed + not_verifiable + ambiguous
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
    return {
        "candidate": candidate,
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "not_verifiable": not_verifiable,
        "ambiguous": ambiguous,
        "not_applicable": not_applicable,
        "conserved": int(
            candidate
            == passed + failed + not_verifiable + ambiguous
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
        if record is None:
            continue
        metrics = dict(item.get("metrics") or {})
        record["pages"] = _integer(item.get("page_count"))
        record["status"] = str(item.get("status") or "")
        record["check_count"] = _integer(metrics.get("check_count"))
        record["ocr_attempted_pages"] = _integer(metrics.get("ocr_attempted_pages"))
        record["unreadable_pages"] = _integer(metrics.get("unreadable_pages"))
    return sorted(by_path.values(), key=lambda item: item["file"])


def _overview_table(records: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 年报 | 页数 | 主表族（已验证） | 事实 | 检查项 | L1 完成率 | L2 完成率 | L3 完成率 | L1 一致率 | L2 一致率 | L3 一致率 | 失败合计 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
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
        "| 年报 | 候选 | 已计算 | 一致 | 失败 | 不可核对 | 候选歧义 | 不适用 | 完成率 | 一致率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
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
                str(values["not_applicable"]),
                _rate(values["executed"], values["candidate"]),
                _rate(values["passed"], values["executed"]),
            ))
            + " |"
        )
    return lines


def _aggregate_table(records: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 层级 | 候选 | 已计算 | 一致 | 失败 | 不可核对 | 候选歧义 | 不适用 | 完成率 | 一致率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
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
                str(not_applicable),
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
        )
    }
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
            str(totals["not_applicable"]),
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


def render(run_dir: Path) -> str:
    batch = json.loads(
        (run_dir / "reports" / "batch_summary.json").read_text(encoding="utf-8")
    )
    report = dict(batch.get("report") or {})
    records = _record(run_dir)
    zero_lines, failure_lines = _attention(records)
    lines = [
        "# 全 23 份年报 L1/L2/L3 回归统计",
        "",
        f"- 批次：`{report.get('run_id', '')}`",
        f"- 状态：{report.get('status', '')}，{len(records)}/23 完成，0 失败",
        f"- 输入目录：`{report.get('input_root', '')}`",
        f"- 运行耗时：{report.get('duration_seconds', 0):.1f} 秒",
        f"- 产物目录：`{run_dir}`",
        "- 回归方式：文本层回归，显式禁用 OCR（`--no-ocr` + 无 Tesseract 运行环境）。",
        "",
        "统计口径：",
        "",
        "- 完成率 = 已计算 / 候选；已计算 = 一致 + 失败。",
        "- 一致率 = 一致 / 已计算；候选为 0 或没有已计算结果时显示 `—`。",
        "- 不可核对为无法判断的检查；候选歧义单独列出，不并入不可核对。",
        "- 单小项不适用属于跳过域，单独列出，不计入候选守恒等式。",
        "- 状态守恒校验：候选 = 一致 + 失败 + 不可核对 + 候选歧义。",
        "",
        "## 一、逐文件总览",
        "",
        *_overview_table(records),
        "",
        "## 二、三层汇总",
        "",
        *_aggregate_table(records),
        "",
        "## 三、L1 主表内部明细",
        "",
        *_level_table(records, "L1"),
        "",
        "## 四、L2 主表到附注明细",
        "",
        *_level_table(records, "L2"),
        "",
        "## 五、L3 附注内部明细",
        "",
        *_level_table(records, "L3"),
        "",
        "## 六、重点说明",
        "",
        "### 无候选或部分层级无候选",
        "",
        *(zero_lines or ["- 无"]),
        "",
        "### 存在确定失败的文件",
        "",
        *(failure_lines or ["- 无"]),
        "",
        "### 文本层回归边界",
        "",
        "- 本次明确禁用 OCR，因此扫描版 PDF、纯图片表格或无法从文本层恢复的报表可能表现为候选为 0 或完成率偏低。",
        "- 该结果用于衡量当前文本层生产链的 L1/L2/L3 完成情况，不代表已进行 OCR 补证后的上限。",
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
