"""Privacy-preserving diagnostic log assembled from ViewModels."""
from __future__ import annotations

import json
from collections import Counter
from typing import Any

from application.query_service import QueryService


def diagnostic_log(task: dict[str, Any], *, current_version: str, generated_at: str) -> str:
    service = QueryService(current_version=current_version)
    files = []
    for source in task.get("files", []):
        diagnostic = source.get("diagnostics") or {}
        envelope = service.envelope_for_source(source)
        results = envelope.compatibility_results()
        files.append({
            "file_name": source.get("name"),
            "processing_status": source.get("status"),
            "error": source.get("error"),
            "company": source.get("company"),
            "report_year": source.get("year"),
            "input": diagnostic.get("input"),
            "page_extraction": diagnostic.get("page_extraction"),
            "timings": diagnostic.get("timings", {}),
            "recognized_statements": diagnostic.get("recognized_statements", []),
            "analysis_warning": source.get("analysis_warning"),
            "result_count": len(results),
            "results_by_engine": dict(
                Counter(result.get("engine", "unspecified") for result in results)
            ),
            "results_by_category": dict(
                Counter(result.get("category", "unspecified") for result in results)
            ),
            "results_by_status": dict(
                Counter(result.get("status", "unspecified") for result in results)
            ),
            "extraction_stats": source.get("stats", {}),
            "navigation": diagnostic.get("navigation") or source.get("navigation", {}),
            "quality_report": diagnostic.get("quality_report") or source.get("quality_report", {}),
            "pending_count": len(source.get("pending_items", [])),
            "pipeline_version": source.get("pipeline_version"),
            "generated_checks": [
                {
                    "id": result.get("id"),
                    "engine": result.get("engine"),
                    "category": result.get("category"),
                    "scope_period": result.get("scope"),
                    "status": result.get("status"),
                    "confidence": result.get("confidence"),
                    "evidence_count": result.get("evidence_count"),
                    "evidence_pages": sorted({
                        hit.get("page")
                        for hit in result.get("evidence", [])
                        if hit.get("page") is not None
                    }),
                }
                for result in results
            ],
        })
    details = {
        "task_id": task.get("id"),
        "created": task.get("created"),
        "status": task.get("status"),
        "diagnostic_generated": generated_at,
        "terminology_schema_version": task.get("terminology_version"),
        "terminology_sha256": task.get("terminology_digest"),
        "task_warnings": task.get("warnings", []),
        "runtime": task.get("diagnostic_runtime"),
        "files": files,
        "privacy_note": "此日志不包含年报全文或提取的原文段落。文件名、文件 SHA-256、页级提取统计和检查编号用于比较两台设备的处理差异。",
    }
    return (
        "年报勾稽工作台诊断日志\n请将此文件交给技术支持进行排查。\n\n"
        + json.dumps(details, ensure_ascii=False, indent=2)
    )


__all__ = ["diagnostic_log"]
