"""Legacy-only migration boundaries."""
from .legacy_result_adapter import (
    LegacyIssuerResultProducer,
    LegacyResultAdapter,
    adapt_legacy_source,
)
from .legacy_source_projection import apply_envelope

__all__ = ["LegacyIssuerResultProducer", "LegacyResultAdapter", "adapt_legacy_source", "apply_envelope"]
