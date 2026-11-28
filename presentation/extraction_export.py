"""JSON and workbook export for the explicit extraction workbench."""
from __future__ import annotations

import io
import json
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from application.extraction_service import ExtractionService


def export_extraction_json(
    service: ExtractionService,
    task: dict[str, Any],
    mode: str,
    query: dict[str, Any],
) -> bytes:
    pending = mode in ("pending", "pending-json")
    view = service.task_view(task)
    records = service.records(task, query, pending=pending)
    return json.dumps({
        "schema_version": 2,
        "task_id": task["id"],
        "stage": "extraction",
        "pipeline_version": task.get("pipeline_version", "extraction-1"),
        "pending": pending,
        "terminology": {
            "path": task.get("terminology_path"),
            "schema_version": task.get("terminology_schema_version", task.get("terminology_version")),
            "vocabulary_version": task.get("vocabulary_version"),
            "sha256": task.get("terminology_digest"),
        },
        "sources": [source.to_dict() for source in view.sources],
        "records": records,
    }, ensure_ascii=False, indent=2).encode("utf-8")


def export_extraction_workbook(
    service: ExtractionService,
    task: dict[str, Any],
    mode: str,
    query: dict[str, Any],
) -> bytes:
    pending = mode in ("pending", "pending-json")
    view = service.task_view(task)
    records = service.records(task, query, pending=pending)
    workbook = Workbook()
    intro = workbook.active
    intro.title = "使用说明"
    intro.append(["年报结构化提取结果", task["id"]])
    intro.append(["阶段", "第一阶段：仅提取文字、表格、金额和原文证据，不生成勾稽结论"])
    intro.append(["术语 schema", task.get("terminology_schema_version", task.get("terminology_version", "未知"))])
    intro.append(["术语版本", task.get("vocabulary_version", "未知")])
    intro.append(["术语 SHA-256", task.get("terminology_digest", "未知")])
    intro.append(["流水线版本", task.get("pipeline_version", "extraction-1")])
    intro.append(["配置警告", "；".join(task.get("warnings", []))])

    def sheet(name, headers, rows):
        worksheet = workbook.create_sheet(name)
        worksheet.append(headers)
        for row in rows:
            worksheet.append(["" if value is None else str(value) for value in row])
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions
        for cell in worksheet[1]:
            cell.fill = PatternFill("solid", fgColor="17343B")
            cell.font = Font(color="FFFFFF", bold=True)

    source_rows = []
    catalog_rows = []
    navigation_rows = []
    region_rows = []
    records_by_source: dict[str, int] = {}
    for record in records:
        records_by_source[record["sourceId"]] = records_by_source.get(record["sourceId"], 0) + 1
    for source in view.sources:
        source_rows.append((
            source.name, source.company, source.year, source.status,
            source.pages, records_by_source.get(source.id, 0),
        ))
        for item in source.catalog:
            catalog_rows.append((
                source.name, item.get("name"), item.get("raw_title"),
                ",".join(str(page) for page in item.get("pages", [])),
                "/".join(item.get("periods", [])),
                "/".join(item.get("scopes", [])),
                item.get("currency"), item.get("unit"), item.get("confidence"),
                json.dumps(item.get("evidence", []), ensure_ascii=False),
            ))
        navigation = source.navigation or {}
        navigation_rows.append((
            source.name, navigation.get("status"),
            ",".join(str(page) for page in navigation.get("toc_pages", [])),
            (navigation.get("financial_entry") or {}).get("raw_title"),
            (navigation.get("financial_entry") or {}).get("printed_page"),
            navigation.get("detailed_toc_page"),
            (navigation.get("mapping") or {}).get("base_offset"),
        ))
        for region in source.candidateRegions:
            region_rows.append((
                source.name, region.get("id"), region.get("page"), region.get("location"),
                region.get("display_name") or region.get("title"),
                region.get("status"), ";".join(region.get("signals", [])),
                ";".join(region.get("issues", [])),
                (region.get("recovery") or {}).get("method"),
                (region.get("recovery") or {}).get("accepted"),
            ))
    sheet("文件概览", ["文件", "公司", "年度", "状态", "页数", "记录数"], source_rows)
    sheet(
        "报表目录",
        ["文件", "报表", "原始标题", "PDF页码/位置", "期间", "口径", "币种", "单位", "置信度", "证据"],
        catalog_rows,
    )
    sheet("目录定位", ["文件", "定位状态", "目录页", "入口", "印刷页", "详细目录页", "页差/映射"], navigation_rows)
    sheet(
        "候选区域与质量",
        ["文件", "区域ID", "页码", "位置", "表题或原文线索", "状态", "发现依据", "读取缺陷", "补救方式", "补救结果"],
        region_rows,
    )
    headers = [
        "文件", "记录ID", "原始科目", "标准概念", "原始金额", "规范化值",
        "报表", "期间", "口径", "币种", "单位", "页码", "位置", "方法",
        "置信度", "状态", "匹配依据", "待确认原因", "证据",
    ]
    sheet(
        "待确认清单" if pending else "结构化提取",
        headers,
        [(
            record["sourceName"], record["id"], record["rawSubject"],
            record["standardConcept"], record["rawAmount"], record["normalizedValue"],
            record["statement"], record["period"], record["scope"],
            record["currency"], record["unit"], record["page"], record["location"],
            record["method"], record["confidence"], record["status"], record["matchBasis"],
            ";".join(record["pendingReasons"]),
            json.dumps(record["evidence"], ensure_ascii=False),
        ) for record in records],
    )
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


__all__ = ["export_extraction_json", "export_extraction_workbook"]


def export_task_extraction(
    task: dict[str, Any],
    mode: str = "structured",
    query: dict[str, Any] | None = None,
    *,
    current_version: str = "",
) -> bytes:
    service = ExtractionService(current_version=current_version)
    query = query or {}
    if mode in ("json", "pending-json"):
        return export_extraction_json(service, task, mode, query)
    return export_extraction_workbook(service, task, mode, query)


__all__ = [
    "export_extraction_json",
    "export_extraction_workbook",
    "export_task_extraction",
]
