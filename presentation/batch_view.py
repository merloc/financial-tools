"""Presentation DTOs for batch reports.

This module only contains standard-library dataclasses.  Business values are
projected by the batch exporter; no task, PDF or application service is read.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BatchMetricView:
    name: str
    value: int | float | bool | str | None
    unit: str = ""
    numerator: int | float | None = None
    denominator: int | float | None = None
    status: str = "ok"
    definition_version: int = 1
    formula: str = ""
    zero_policy: str = ""


@dataclass
class BatchCheckView:
    sha256: str
    relative_path: str
    key: str
    display_id: str
    kind: str
    section: str
    category: str
    scope: str
    period: str
    title: str
    description: str
    formula: str
    calculated: Any = None
    disclosed: Any = None
    difference: Any = None
    conclusion: str = ""
    severity: str = ""
    confidence: float = 0.0
    currency: str = ""
    unit: str = ""
    resolution_status: str = ""
    evidence: list[dict[str, Any]] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    review: dict[str, Any] | None = None


@dataclass
class BatchFactView:
    sha256: str
    relative_path: str
    fact_id: str
    concept_id: str
    raw_amount: str
    value: str
    scope: str
    period: dict[str, Any]
    measure_role: str
    currency: str
    unit: str
    page: int | None
    location: str
    method: str
    confidence: float
    source_type: str
    source_path: list[str]
    raw_label: str
    statement_type: str
    note_reference: str


@dataclass
class BatchPendingView:
    sha256: str
    relative_path: str
    item: dict[str, Any]


@dataclass
class BatchFileView:
    sha256: str
    relative_path: str
    duplicate_paths: list[str] = field(default_factory=list)
    status: str = ""
    error: str = ""
    company: str = ""
    year: str = ""
    page_count: int | None = None
    duration_seconds: float = 0.0
    metrics: dict[str, BatchMetricView] = field(default_factory=dict)
    acceptance_status: str = "not_evaluated"
    failures: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    artifacts: dict[str, str] = field(default_factory=dict)


@dataclass
class BatchWarningView:
    scope: str
    source: str
    rule_id: str
    severity: str
    message: str
    metric: str = ""
    value: Any = None
    threshold: Any = None


@dataclass
class BatchReportView:
    schema_version: int
    run_id: str
    status: str
    app_version: str
    api_version: str
    pipeline_version: str
    started_at: str
    finished_at: str
    duration_seconds: float
    input_root: str
    output_dir: str
    run_metrics: dict[str, BatchMetricView]
    files: list[BatchFileView]
    checks: list[BatchCheckView]
    facts: list[BatchFactView]
    pending: list[BatchPendingView]
    failures: list[BatchWarningView]
    warnings: list[BatchWarningView]
    acceptance: dict[str, Any]
    comparison: dict[str, Any] | None = None
    artifacts: dict[str, str] = field(default_factory=dict)
    manifest: dict[str, Any] = field(default_factory=dict)
    detail_mode: str = "summary"
    artifact_index: dict[str, dict[str, str]] = field(default_factory=dict)


__all__ = [
    "BatchCheckView",
    "BatchFactView",
    "BatchFileView",
    "BatchMetricView",
    "BatchPendingView",
    "BatchReportView",
    "BatchWarningView",
]
