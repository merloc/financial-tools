"""Privacy-preserving diagnostic log assembled from canonical result envelopes."""
from __future__ import annotations

import json
from collections import Counter
from typing import Any
from pathlib import Path

from application.query_service import QueryService
from application.task_logging import task_log_summary


def diagnostic_log(task: dict[str, Any], *, current_version: str, generated_at: str,
                   tasks_dir: Path | None = None) -> str:
    service = QueryService(current_version=current_version)
    logs = task_log_summary(tasks_dir, str(task.get("id"))) if tasks_dir else None
    files = []
    for source in task.get("files", []):
        diagnostic = source.get("diagnostics") or {}
        envelope = service.envelope_for_source(source)
        checks = envelope.checks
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
            "result_count": len(checks),
            "execution_profile": str(
                envelope.metadata.get("execution_profile") or ""
            ),
            "checks_by_level": dict(
                Counter(check.check_level or "legacy" for check in checks)
            ),
            "verification": dict(envelope.coverage.get("verification") or {}),
            "fact_readiness": dict(envelope.coverage.get("fact_readiness") or {}),
            "checks_by_kind": dict(Counter(check.kind or "unspecified" for check in checks)),
            "checks_by_category": dict(Counter(check.category or "unspecified" for check in checks)),
            "checks_by_status": dict(Counter(check.effective_conclusion or "unspecified" for check in checks)),
            "extraction_stats": source.get("stats", {}),
            "navigation": diagnostic.get("navigation") or source.get("navigation", {}),
            "quality_report": diagnostic.get("quality_report") or source.get("quality_report", {}),
            "quality_snapshot": (logs or {}).get("quality_snapshots", {}).get(str(source.get("id") or "")),
            "pending_count": len(source.get("pending_items", [])),
            "pipeline_version": source.get("pipeline_version"),
            "generated_checks": [
                {
                    "id": check.display_id,
                    "key": check.key,
                    "kind": check.kind,
                    "level": check.check_level,
                    "category": check.category,
                    "scope_period": check.scope,
                    "status": check.effective_conclusion,
                    "confidence": check.confidence,
                    "evidence_count": len(check.evidence),
                    "evidence_pages": sorted({
                        hit.get("page") for hit in check.evidence if hit.get("page") is not None
                    }),
                }
                for check in checks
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
        "task_logs": logs,
        "files": files,
        "privacy_note": "此日志不包含年报全文或提取的原文段落。文件名、文件 SHA-256、页级提取统计和检查编号用于比较两台设备的处理差异。",
    }
    return (
        "年报勾稽工作台诊断日志\n请将此文件交给技术支持进行排查。\n\n"
        + json.dumps(details, ensure_ascii=False, indent=2)
    )


__all__ = ["diagnostic_log"]
