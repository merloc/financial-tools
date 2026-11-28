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
    infer_kind,
    section_for_kind,
)

__all__ = [
    "AmountCell", "CheckResult", "CHECK_KINDS", "COVERAGE", "DocumentPage",
    "GenericExtractionResult", "GridLine", "NOTE_RECONCILIATION",
    "NUMERIC_RECONCILIATION", "PendingAmount", "ProcessingContext",
    "REASONABLENESS", "RESULT_SCHEMA_VERSION", "ResultProducer", "ReviewDecision",
    "StatementSection", "TableGrid", "TableGridCell", "TableGridColumn",
    "TableGridRow", "UnifiedResultEnvelope", "infer_kind", "section_for_kind",
]
