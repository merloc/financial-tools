"""Export factories selected once at the application boundary."""
from __future__ import annotations

import io
from collections import Counter
from datetime import datetime
from typing import Any, Callable, Protocol

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from presentation.excel_export import export_workbook
from presentation.view_models import DetailView, TaskView

LEVEL_SHEETS = {
    "L1": "L1-主表内部核对",
    "L2": "L2-主表附注核对",
    "L3": "L3-附注内部核对",
}
LEVEL_LABELS = {"L1": "L1 主表内部", "L2": "L2 主表到附注", "L3": "L3 附注内部"}


class ExportFactory(Protocol):
    def build(self, task: dict[str, Any], view: TaskView,
              details: list[DetailView], *, mode: str, query: dict[str, Any],
              rules: list[dict[str, Any]],
              defaults: dict[str, tuple[str, str]] | None = None,
              selected_keys: set[str] | None = None,
              now: Callable[[], str] | None = None) -> bytes: ...


class LegacyExportFactory:
    def build(self, task: dict[str, Any], view: TaskView,
              details: list[DetailView], *, mode: str, query: dict[str, Any],
              rules: list[dict[str, Any]],
              defaults: dict[str, tuple[str, str]] | None = None,
              selected_keys: set[str] | None = None,
              now: Callable[[], str] | None = None) -> bytes:
        return export_workbook(
            task, view, details, mode=mode, query=query, rules=rules,
            defaults=defaults, selected_keys=selected_keys, now=now,
        )


def _sheet(wb: Workbook, name: str, headers: list[str], rows: Any) -> Any:
    ws = wb.create_sheet(name)
    ws.append(headers)
    for values in rows:
        ws.append([str(value) if value is not None else "" for value in values])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.fill = PatternFill("solid", fgColor="17343B")
        cell.font = Font(color="FFFFFF", bold=True)
    for column in ws.columns:
        letter = column[0].column_letter
        ws.column_dimensions[letter].width = min(
            54, max(14, max(len(str(cell.value or "")) for cell in list(column)[:100]) + 2)
        )
    return ws


class VerificationExportFactory:
    def build(self, task: dict[str, Any], view: TaskView,
              details: list[DetailView], *, mode: str, query: dict[str, Any],
              rules: list[dict[str, Any]],
              defaults: dict[str, tuple[str, str]] | None = None,
              selected_keys: set[str] | None = None,
              now: Callable[[], str] | None = None) -> bytes:
        now = now or (lambda: datetime.now().astimezone().isoformat(timespec="seconds"))
        selected = [
            detail for detail in details
            if selected_keys is None or detail.item.key in selected_keys
        ]
        wb = Workbook()
        intro = wb.active
        intro.title = "使用说明"
        intro.append(["年报勾稽复核工作簿", view.taskId])
        intro.append(["执行档位", view.executionProfile or "achieve"])
        intro.append(["导出模式", mode])
        intro.append(["导出时间", now()])
        intro.append(["说明", "仅包含数据核对 L1/L2/L3 结构勾稽结果；REL/MOV 不参与执行。"])
        summary = Counter(
            (LEVEL_LABELS.get(detail.item.level, "未分"), detail.item.conclusion)
            for detail in selected
        )
        _sheet(wb, "检查汇总", ["层级", "结论", "数量"],
               [(*key, count) for key, count in sorted(summary.items())])
        for level, sheet_name in LEVEL_SHEETS.items():
            rows = [detail for detail in selected if detail.item.level == level]
            _sheet(wb, sheet_name, [
                "编号", "文件", "类别", "口径期间", "检查内容", "计算公式",
                "计算值", "披露值", "差异", "结论", "解析状态",
            ], [
                (
                    detail.item.number, detail.item.source.get("name", ""),
                    detail.item.category, detail.item.scopePeriod, detail.item.title,
                    detail.formula, detail.calculated, detail.disclosed, detail.difference,
                    detail.item.conclusion, detail.item.description,
                )
                for detail in rows
            ])
        _sheet(wb, "数据提取明细", [
            "层级", "编号", "文件", "表名", "科目", "期间", "原文值",
            "PDF页码", "原文", "方法", "置信度",
        ], [
            (
                detail.item.level, detail.item.number,
                detail.item.source.get("name", ""), hit.get("table"),
                hit.get("label"), hit.get("period"), hit.get("value"),
                hit.get("page"), hit.get("text"), hit.get("method"),
                hit.get("confidence"),
            )
            for detail in selected for hit in detail.evidence
        ])
        _sheet(wb, "来源定位", ["层级", "编号", "文件", "页码", "原文"], [
            (
                detail.item.level, detail.item.number,
                detail.item.source.get("name", ""), hit.get("page"), hit.get("text"),
            )
            for detail in selected for hit in detail.evidence
        ])
        _sheet(wb, "批次汇总", [
            "文件", "公司", "年度", "状态", "页数", "失败原因",
        ], [
            (source.name, source.company, source.year, source.status,
             source.pages, source.error)
            for source in view.sources
        ])
        _sheet(wb, "解析诊断", [
            "层级", "编号", "检查内容", "口径期间", "解析状态", "原因代码",
            "勾稽结论", "候选事实", "匹配依据",
        ], [
            (
                detail.item.level, detail.item.number, detail.item.title,
                detail.item.scopePeriod, detail.item.description,
                detail.item.conclusion,
                ",".join(detail.metadata.get("candidate_fact_ids") or []),
                detail.metadata.get("match_basis", ""),
            )
            for detail in selected
            if detail.item.conclusion == "无法核对"
        ])
        output = io.BytesIO()
        wb.save(output)
        return output.getvalue()


__all__ = [
    "ExportFactory",
    "LegacyExportFactory",
    "VerificationExportFactory",
]
