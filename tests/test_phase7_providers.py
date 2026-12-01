import ast
import unittest
from pathlib import Path

from audit_core.contracts.document import DocumentPage, TableRegion
from audit_core.extraction.coverage import load_extraction_policy
from audit_core.extraction.providers import (
    DeterministicLayoutProvider,
    DeterministicTableStructureProvider,
    LabelResolverProvider,
    LayoutProvider,
    TableStructureProvider,
    TerminologyLabelResolver,
    build_provider_registry,
)


class FakeLayoutProvider:
    name = "fake-layout"

    def detect(self, page: DocumentPage):
        return [TableRegion("FAKE-1", page.page_number, [0, 0, 100, 100],
                            "table_region", 0.6, "fake")]


class FakeTableProvider:
    name = "fake-table"

    def infer(self, region, page):
        return None


class FakeLabelProvider:
    name = "fake-label"

    def resolve(self, label, *, statement="", industry=""):
        return [{"id": "fake", "standard_name": label, "match_score": 0.8,
                "match_basis": "fake", "requires_review": True}]


class ProviderRegistryTests(unittest.TestCase):
    def test_deterministic_registry_is_default_and_protocol_compatible(self):
        registry = build_provider_registry()
        self.assertIsInstance(registry.layout, LayoutProvider)
        self.assertIsInstance(registry.table_structure, TableStructureProvider)
        self.assertIsInstance(registry.label_resolver, LabelResolverProvider)
        diagnostics = registry.to_diagnostics()
        self.assertEqual("deterministic-word-geometry", registry.layout.method)
        self.assertFalse(diagnostics["model_sdk_imported"])
        self.assertFalse(diagnostics["optional_provider_degraded"])

    def test_missing_optional_provider_degrades_to_deterministic(self):
        policy = load_extraction_policy()
        policy = {**policy, "providers": {
            "layout": "optional-model", "table_structure": "deterministic",
            "label_resolver": "optional-model",
        }}
        registry = build_provider_registry(policy=policy)
        diagnostics = registry.to_diagnostics()
        self.assertIsInstance(registry.layout, DeterministicLayoutProvider)
        self.assertTrue(diagnostics["optional_provider_degraded"])
        self.assertEqual("deterministic", diagnostics["fallback"])
        self.assertEqual(["layout", "label_resolver"], diagnostics["degraded"])

    def test_injected_optional_adapters_are_used_without_sdk_import(self):
        policy = load_extraction_policy()
        policy = {**policy, "providers": {
            "layout": "fake", "table_structure": "fake", "label_resolver": "fake",
        }}
        layout = FakeLayoutProvider()
        table = FakeTableProvider()
        label = FakeLabelProvider()
        registry = build_provider_registry(
            policy=policy,
            optional_adapters={
                "layout": layout, "table_structure": table, "label_resolver": label,
            },
        )
        self.assertIs(registry.layout, layout)
        self.assertIs(registry.table_structure, table)
        self.assertIs(registry.label_resolver, label)
        self.assertFalse(registry.to_diagnostics()["optional_provider_degraded"])

    def test_provider_module_does_not_import_model_sdks(self):
        path = Path(__file__).resolve().parents[1] / "audit_core" / "extraction" / "providers.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".")[0])
            elif isinstance(node, ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
        forbidden = {"torch", "paddle", "paddleocr", "transformers", "openai"}
        self.assertEqual(set(), imports & forbidden)


if __name__ == "__main__":
    unittest.main()
