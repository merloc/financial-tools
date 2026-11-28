"""Legacy-only migration boundaries."""
from .legacy_result_adapter import (
    LegacyIssuerResultProducer,
    LegacyResultAdapter,
    adapt_legacy_source,
)

__all__ = ["LegacyIssuerResultProducer", "LegacyResultAdapter", "adapt_legacy_source"]
