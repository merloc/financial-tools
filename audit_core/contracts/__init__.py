"""Stable document and result contracts shared across isolated stages."""

from .document import (
    AmountCell,
    DocumentPage,
    GenericExtractionResult,
    GridLine,
    PendingAmount,
    StatementSection,
    TableGrid,
    TableGridCell,
    TableGridColumn,
    TableGridRow,
    TableRegion,
)
from .audit_api import (
    AcceptanceOptions,
    AcceptanceResult,
    AuditApiError,
    AuditCapabilities,
    ExecutionOptions,
    ExportArtifact,
    ExportRequest,
    MetricValue,
    ProgressEvent,
    ReconciliationComparison,
    ReconciliationFileResult,
    ReconciliationRunRequest,
    ReconciliationRunResult,
)
from .results import (
    CHECK_KINDS,
    COVERAGE,
    NOTE_RECONCILIATION,
    NUMERIC_RECONCILIATION,
    REASONABLENESS,
    RESULT_SCHEMA_VERSION,
    CheckResult,
    ProcessingContext,
    ResultProducer,
    ReviewDecision,
    UnifiedResultEnvelope,
    section_for_kind,
)
from .table_relations import (
    TABLE_RELATION_SCHEMA_VERSION,
    TableFamily,
    TableRelationReport,
)

__all__ = [
    "AcceptanceOptions", "AcceptanceResult", "AuditApiError", "AuditCapabilities",
    "AmountCell", "CheckResult", "CHECK_KINDS", "COVERAGE", "DocumentPage",
    "ExecutionOptions", "ExportArtifact", "ExportRequest", "MetricValue",
    "GenericExtractionResult", "GridLine", "NOTE_RECONCILIATION",
    "NUMERIC_RECONCILIATION", "PendingAmount", "ProcessingContext", "ProgressEvent",
    "REASONABLENESS", "RESULT_SCHEMA_VERSION", "ResultProducer", "ReviewDecision",
    "ReconciliationComparison", "ReconciliationFileResult", "ReconciliationRunRequest",
    "ReconciliationRunResult", "StatementSection", "TableGrid", "TableGridCell", "TableGridColumn",
    "TableGridRow", "TableRegion", "UnifiedResultEnvelope", "section_for_kind",
    "TABLE_RELATION_SCHEMA_VERSION", "TableFamily", "TableRelationReport",
]
