"""Excel export assembled from the stable task ViewModel.

Result sheets consume ``DetailView`` objects.  Non-result evidence sheets receive
the task's extraction/diagnostic context but never read raw task fields as business input.
"""
from __future__ import annotations

import io
from collections import Counter
from datetime import datetime
from typing import Any, Callable

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from presentation.view_models import DetailView, TaskView


SECTION_NAMES = {"reconciliation": "数字核对", "reasonableness": "合理性分析"}


def _result_rule_row(detail: DetailView) -> dict[str, Any]:
    """Stable workbook columns projected from a canonical DetailView."""
    item = detail.item
    metadata = dict(detail.metadata)
    row = dict(metadata)
    row.update({
        "id": item.id,
        "key": item.key,
        "kind": item.kind,
        "section": item.section,
        "source_id": item.source.get("id", ""),
        "source_name": item.source.get("name", ""),
        "category": item.category,
        "scope": item.scopePeriod,
        "period": item.period,
        "description": item.description,
        "formula": detail.formula,
        "calculated": detail.calculated,
        "disclosed": detail.disclosed,
        "arithmetic_difference": detail.difference,
        "status": item.reviewStatus if item.reviewStatus != "待复核" else item.conclusion,
        "severity": item.severity,
        "confidence": item.confidence,
        "currency": item.currency,
        "unit": item.unit,
        "evidence": list(detail.evidence),
        "evidence_count": len(detail.evidence),
        "candidates": list(detail.candidates),
        "review": item.review.to_dict() if item.review else None,
        "resolution_status": metadata.get("resolution_status", ""),
    })
    return row


def _money_defaults(row: dict[str, Any], defaults: dict[str, tuple[str, str]]) -> tuple[str, str]:
    override = defaults.get(str(row.get("source_id")), ("", ""))
    return str(row.get("currency") or override[0]), str(row.get("unit") or override[1])


def _completeness_export_fields(coverage: Any) -> tuple[str, ...]:
    data = dict(coverage.analysisCompleteness or {})
    levels = dict(data.get("levels") or {})
    main_note = dict(data.get("main_note") or {})
    summary = dict(data.get("summary") or {})
    return (
        f"{data.get('recovered_table_count', 0)}/{data.get('source_table_count', 0)}",
        f"{data.get('heading_count', 0)}/{data.get('multi_level_heading_count', 0)}",
        f"{data.get('context_bound_table_count', 0)}/{data.get('source_table_count', 0)}",
        f"{data.get('note_table_count', 0)}/{data.get('note_fact_count', 0)}",
        "/".join(
            str(dict(levels.get(level) or {}).get("candidates", 0))
            for level in ("L1", "L2", "L3")
        ),
        "/".join((
            str(main_note.get("relation_row_count", 0)),
            str(main_note.get("resolved_count", 0)),
            str(main_note.get("checked_count", 0)),
        )),
        "守恒" if summary.get("state_conserved") else "需复核",
    )


def export_workbook(task: dict[str, Any], view: TaskView, details: list[DetailView], *,
                    mode: str, query: dict[str, Any], rules: list[dict[str, Any]],
                    defaults: dict[str, tuple[str, str]] | None = None,
                    selected_keys: set[str] | None = None,
                    now: Callable[[], str] | None = None) -> bytes:
    defaults = defaults or {}
    now = now or (lambda: datetime.now().astimezone().isoformat(timespec="seconds"))
    by_key = {detail.item.key: detail for detail in details}
    rows = [_result_rule_row(by_key[key]) for key in by_key
            if selected_keys is None or key in selected_keys]
    selected_section = query.get("section", [""])[0] if mode == "filtered" else ""
    numbers = [row for row in rows
               if row.get("section") == "reconciliation" and row.get("resolution_status") != "UNRESOLVED"]
    movements = [row for row in rows if row.get("section") == "reasonableness"]
    source_by_id = {source.id: source for source in view.sources}
    wb = Workbook()
    intro = wb.active
    intro.title = "使用说明"
    intro.append(["年报勾稽复核工作簿", view.taskId])
    intro.append(["说明", "自动结论基于同一报表、同一口径和年度列的原文数值；请复核异常和低置信度项目。范表仅供规则参考。"])
    intro.append(["导出时间", now()])
    intro.append(["模式", mode])
    intro.append(["术语配置版本", task.get("terminology_version") or "未知"])
    intro.append(["术语配置 SHA-256", task.get("terminology_digest") or "未知"])
    intro.append(["附注规则 SHA-256", (task.get("note_rules") or {}).get("sha256") or "未知"])
    intro.append(["配置警告", "；".join(view.warnings)])

    def sheet(name: str, headers: list[str], data: Any) -> Any:
        ws = wb.create_sheet(name)
        ws.append(headers)
        for values in data:
            ws.append([str(x) if x is not None else "" for x in values])
            for cell in ws[ws.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]:
            cell.fill = PatternFill("solid", fgColor="17343B")
            cell.font = Font(color="FFFFFF", bold=True)
        for col in ws.columns:
            letter = col[0].column_letter
            ws.column_dimensions[letter].width = min(54, max(14, max(len(str(c.value or "")) for c in list(col)[:100]) + 2))
        return ws

    counts = Counter((SECTION_NAMES.get(row.get("section"), "其他"), row.get("status")) for row in rows)
    sheet("检查汇总", ["分析部分", "结论", "数量"], [(*key, count) for key, count in counts.items()])
    sheet("批次汇总", ["文件", "公司", "年度", "状态", "页数", "OCR页数", "失败原因"], [
        (source.name, source.company, source.year, source.status, source.pages, "", source.error)
        for source in view.sources
    ])
    catalog_rows = []
    for source in view.sources:
        profile_currency, profile_unit = defaults.get(source.id, ("", ""))
        catalog_items = (
            list((source.analysisCompleteness or {}).get("main_statements") or [])
            or list(source.catalog)
        )
        for item in catalog_items:
            catalog_rows.append((
                source.name, item.get("title") or item.get("name"), "/".join(item.get("scopes", [])),
                "/".join(item.get("years", [])), item.get("currency") or profile_currency,
                item.get("unit") or profile_unit, ",".join(str(page) for page in item.get("pages", [])),
                "是" if item.get("auto") else "否",
            ))
    sheet("扫描目录", ["文件", "类目", "口径", "期间", "币种", "金额单位", "PDF页码", "自动检查"], catalog_rows)
    sheet("覆盖边界", [
        "文件", "已检查关系", "待确认候选", "未覆盖报表", "未生成结论的说明",
        "观察事实", "结构就绪事实", "语义就绪事实", "规则就绪事实",
        "L1小计候选缺失", "L1结构不完整", "L3小计候选缺失", "L3结构不完整",
        "总表/恢复表", "标题/多级标题", "上下文绑定", "附注表/附注事实",
        "L1/L2/L3候选", "主表注号需求/已定位/已核对", "状态守恒",
    ], [
        (
            coverage.source.get("name"), coverage.checkedCount, coverage.pendingCount,
            ", ".join(coverage.uncovered), coverage.reason,
            coverage.factReadiness.get("observed_fact_count", coverage.factReadiness.get("observed", "")),
            coverage.factReadiness.get("structure_ready_fact_count", ""),
            coverage.factReadiness.get("semantic_ready_fact_count", ""),
            coverage.factReadiness.get("rule_ready_fact_count", ""),
            dict(coverage.verification.get("levels") or {}).get("L1", {}).get("candidate_not_found", 0),
            dict(coverage.verification.get("levels") or {}).get("L1", {}).get("structure_incomplete", 0),
            dict(coverage.verification.get("levels") or {}).get("L3", {}).get("candidate_not_found", 0),
            dict(coverage.verification.get("levels") or {}).get("L3", {}).get("structure_incomplete", 0),
            *_completeness_export_fields(coverage),
        )
        for coverage in view.coverage
    ])
    if mode == "batch":
        output = io.BytesIO()
        wb.save(output)
        return output.getvalue()
    if selected_section != "reasonableness":
        note_rows = [row for row in rows if row.get("resolution_status")]
        # Full workbook semantics require these sheets even when the current
        # task has no unresolved notes or candidate decisions.
        sheet("解析诊断", ["文件", "编号", "检查内容", "口径期间", "解析状态", "原因代码", "勾稽结论", "说明", "建议操作", "复核选中候选"],
              [(r["source_name"], r["id"], r["description"], r["scope"], r["resolution_status"],
                r.get("reason_code"), r.get("reconciliation_status"), r.get("template_note"),
                r.get("suggested_action"), (r.get("review") or {}).get("candidate_id")) for r in note_rows])
        sheet("候选金额", ["文件", "编号", "候选编号", "PDF页码", "表名", "原始科目", "原文金额", "规范值",
                         "期间", "口径", "币种", "单位", "金额列", "列含义", "表头", "表头页",
                         "金额坐标", "来源类型", "匹配依据", "排除原因"],
              [(r["source_name"], r["id"], c.get("id"), c.get("page"), c.get("table"), c.get("label"), c.get("raw_amount"),
                c.get("value"), c.get("period"), c.get("scope"), c.get("currency"), c.get("unit"), c.get("column"),
                c.get("column_semantics"), " / ".join(c.get("headers") or []), c.get("header_page"), c.get("bbox"),
                c.get("source_type"), c.get("match_basis"), c.get("rejection"))
               for r in note_rows for c in r.get("candidates", [])])
        sheet("数字核对", ["文件", "规则", "类别", "口径期间", "币种", "金额单位", "检查内容", "计算公式", "计算值", "披露值", "差异", "结论", "严重度", "证据数", "复核结论", "复核原因", "复核人", "复核时间"], [
            (r["source_name"], r["id"], r["category"], r["scope"], _money_defaults(r, defaults)[0], _money_defaults(r, defaults)[1],
             r["description"], r["formula"], r["calculated"], r.get("disclosed"), r["arithmetic_difference"], r["status"],
             r["severity"], r["evidence_count"], (r.get("review") or {}).get("decision"), (r.get("review") or {}).get("reason"),
             (r.get("review") or {}).get("reviewer"), (r.get("review") or {}).get("time")) for r in numbers])
        sheet("异常清单", ["文件", "规则", "结论", "描述", "复核意见"], [
            (r["source_name"], r["id"], r["status"], r["description"], (r.get("review") or {}).get("reason"))
            for r in numbers if r["status"] != "一致"
        ])
    if selected_section != "reconciliation":
        movement_rows = []
        for result in movements:
            current, prior = (result["evidence"] + [{}, {}])[:2]
            review = result["review"] or {}
            movement_rows.append((
                result["source_name"], result["id"], result["category"], current.get("label") or result["description"],
                result["scope"], result.get("currency"), result.get("unit"), current.get("period"),
                current.get("value", result.get("disclosed")), prior.get("period"), prior.get("value"),
                result["calculated"], result["formula"], current.get("page"), result["status"],
                review.get("reason"), review.get("reviewer"), review.get("time"),
            ))
        sheet("合理性分析", ["文件", "规则", "报表", "科目", "口径期间", "币种", "金额单位", "本期", "本期金额",
                         "上期", "上期金额", "同比变动率", "计算公式", "PDF页码", "结论", "复核原因", "复核人", "复核时间"], movement_rows)
    sheet("数据提取明细", ["文件", "规则", "表名", "科目", "口径期间", "原文值", "PDF页码", "原文", "方法", "置信度"], [
        (r["source_name"], r["id"], h.get("table"), h.get("label"), h.get("period", r["scope"]), h.get("value"),
         h.get("page"), h.get("text"), h.get("method"), h.get("confidence")) for r in rows for h in r["evidence"]
    ])
    applied = {(r["source_name"], r["id"].split("-")[0], r["category"], r["description"], r["formula"]) for r in rows}
    sheet("自动规则", ["文件", "编号", "类别", "检查内容", "参与项目"], sorted(applied))
    sheet("新华范表参考", ["编号", "类别", "口径期间", "检查内容", "范表公式", "预期状态", "说明"],
          [(r["id"], r["category"], r["scope"], r["description"], r["formula"], r["expected_status"], r["note"]) for r in rules])
    sheet("来源定位", ["文件", "规则", "页码", "原文"], [
        (r["source_name"], r["id"], h.get("page"), h.get("text")) for r in rows for h in r["evidence"]
    ])
    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()
