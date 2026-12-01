"""Optional document provider protocols and deterministic defaults.

The default audit path never imports a model SDK.  Optional providers are
constructed by the application runtime and their availability is reported only
through internal diagnostics.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from audit_core.contracts.document import DocumentPage, TableRegion
from audit_core.extraction.coverage import load_extraction_policy
from audit_core.extraction.regions import DeterministicRegionProvider


@runtime_checkable
class LayoutProvider(Protocol):
    name: str

    def detect(self, page: DocumentPage) -> list[TableRegion]:
        ...


@runtime_checkable
class TableStructureProvider(Protocol):
    name: str

    def infer(self, region: TableRegion, page: DocumentPage) -> Any | None:
        ...


@runtime_checkable
class LabelResolverProvider(Protocol):
    name: str

    def resolve(self, label: str, *, statement: str = "", industry: str = "") -> list[dict[str, Any]]:
        ...


class DeterministicLayoutProvider:
    name = "deterministic"
    method = "deterministic-word-geometry"

    def __init__(self) -> None:
        self._regions = DeterministicRegionProvider()

    def detect(self, page: DocumentPage) -> list[TableRegion]:
        return self._regions.detect(page)


class DeterministicTableStructureProvider:
    name = "deterministic"

    def infer(self, region: TableRegion, page: DocumentPage, grammar=None):
        from audit_core.extractor.grid import grid_from_region, load_grammar
        grammar = grammar or load_grammar()[0]
        table, reason = grid_from_region(page, region, grammar)
        if table is None:
            return None
        table.evidence[0]["provider_reason"] = reason
        return table


class TerminologyLabelResolver:
    name = "deterministic"

    def __init__(self, terminology: Any = None) -> None:
        self.terminology = terminology

    def resolve(self, label: str, *, statement: str = "", industry: str = "") -> list[dict[str, Any]]:
        if self.terminology is None:
            return []
        try:
            return list(self.terminology.match(label, statement or None, industry or None))
        except (AttributeError, TypeError, ValueError):
            return []


@dataclass
class ProviderRegistry:
    layout: LayoutProvider
    table_structure: TableStructureProvider
    label_resolver: LabelResolverProvider
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_diagnostics(self) -> dict[str, Any]:
        return {
            **dict(self.diagnostics),
            "layout": getattr(self.layout, "name", type(self.layout).__name__),
            "table_structure": getattr(
                self.table_structure, "name", type(self.table_structure).__name__,
            ),
            "label_resolver": getattr(
                self.label_resolver, "name", type(self.label_resolver).__name__,
            ),
            "model_sdk_imported": False,
            "optional_provider_degraded": bool(self.diagnostics.get("degraded")),
        }


def build_provider_registry(
    *,
    terminology: Any = None,
    policy: dict[str, Any] | None = None,
    optional_adapters: dict[str, Any] | None = None,
) -> ProviderRegistry:
    """Build providers without importing optional SDKs.

    Optional adapter objects are injected by the application runtime.  If an
    adapter is configured but unavailable, the deterministic implementation is
    retained and the fallback is recorded in diagnostics.
    """
    policy = policy or load_extraction_policy()
    configuration = policy.get("providers") or {}
    optional_adapters = dict(optional_adapters or {})
    diagnostics: dict[str, Any] = {"configured": dict(configuration)}
    degraded = []
    layout = optional_adapters.get("layout")
    if configuration.get("layout") not in (None, "", "deterministic") and layout is None:
        degraded.append("layout")
    table_structure = optional_adapters.get("table_structure")
    if configuration.get("table_structure") not in (None, "", "deterministic") and table_structure is None:
        degraded.append("table_structure")
    label_adapter = optional_adapters.get("label_resolver")
    if configuration.get("label_resolver") not in (None, "", "deterministic") and label_adapter is None:
        degraded.append("label_resolver")
    if degraded:
        diagnostics["degraded"] = degraded
        diagnostics["fallback"] = "deterministic"
    return ProviderRegistry(
        layout=layout or DeterministicLayoutProvider(),
        table_structure=table_structure or DeterministicTableStructureProvider(),
        label_resolver=label_adapter or TerminologyLabelResolver(terminology),
        diagnostics=diagnostics,
    )


__all__ = [
    "DeterministicLayoutProvider",
    "DeterministicTableStructureProvider",
    "LabelResolverProvider",
    "LayoutProvider",
    "ProviderRegistry",
    "TableStructureProvider",
    "TerminologyLabelResolver",
    "build_provider_registry",
]
