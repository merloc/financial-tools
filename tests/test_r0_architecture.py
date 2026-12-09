import ast
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    return imports


class R0ArchitectureTests(unittest.TestCase):
    def test_core_configs_load_through_central_gateway(self):
        modules = (
            ROOT / "audit_core" / "extractor" / "context_rules.py",
            ROOT / "audit_core" / "extractor" / "grammar.py",
            ROOT / "audit_core" / "extraction" / "coverage.py",
            ROOT / "audit_core" / "organizer" / "relations.py",
            ROOT / "audit_core" / "organizer" / "rules" / "registry.py",
            ROOT / "audit_core" / "organizer" / "gap_taxonomy_config.py",
        )
        for path in modules:
            source = path.read_text(encoding="utf-8")
            self.assertIn("audit_core.config", source, path)
            self.assertIn("load_config(", source, path)

    def test_context_policy_is_not_hardcoded_in_fact_projection(self):
        source = (ROOT / "audit_core" / "extractor" / "facts.py").read_text(encoding="utf-8")
        self.assertIn("default_context_engine()", source)
        for forbidden in (
            "note-context-", "hashlib.sha256", "2025年度财务报表附注",
            "种植物保险", "定期存款\"", "年度报告",
        ):
            self.assertNotIn(forbidden, source)

    def test_pipeline_has_single_rule_family_gateway(self):
        source = (ROOT / "audit_core" / "organizer" / "pipeline.py").read_text(encoding="utf-8")
        self.assertIn("RuleExecutor", source)
        for direct in (
            "evaluate_relations(", "evaluate_notes(", "evaluate_note_internal(",
            "evaluate_movements(",
        ):
            self.assertNotIn(direct, source)

    def test_iteration_tool_only_uses_stable_facade(self):
        path = ROOT / "tools" / "organizer_regression.py"
        source = path.read_text(encoding="utf-8")
        self.assertIn("from application.iteration_api import", source)
        imports = _imports(path)
        self.assertFalse(any(name.startswith("audit_core") for name in imports))
        self.assertFalse(any(name.startswith("application.") and name != "application.iteration_api"
                             for name in imports))

    def test_production_rule_configs_are_issuer_and_sample_independent(self):
        for name in (
            "context_rules.json", "gap_taxonomy.json",
            "reconciliation_items.json", "generic_relation_rules.json",
        ):
            text = (ROOT / "config" / name).read_text(encoding="utf-8")
            for issuer in ("中国人保", "中国人寿", "新华保险", "友邦保险"):
                self.assertNotIn(issuer, text, name)
            self.assertNotIn("expected_calculated", text, name)
            self.assertNotIn("pdf_start_page", text, name)

    def test_rule_catalog_and_acceptance_have_machine_readable_versions(self):
        items = json.loads((ROOT / "config" / "reconciliation_items.json").read_text(encoding="utf-8"))
        policy = json.loads((ROOT / "config" / "iteration_policy.json").read_text(encoding="utf-8"))
        acceptance = json.loads(
            (ROOT / "config" / "reconciliation_acceptance.json").read_text(encoding="utf-8")
        )
        self.assertEqual("2026.12.04", items["catalog_version"])
        self.assertEqual("2026.12.04", policy["policy_version"])
        self.assertEqual(1, acceptance["schema_version"])


    def test_relation_diagnostics_facade_stays_small(self):
        path = ROOT / "audit_core" / "organizer" / "table_relations.py"
        source = path.read_text(encoding="utf-8")
        self.assertLessEqual(len(source.splitlines()), 200)

    def test_pipeline_delegates_legacy_gap_projection_to_builder(self):
        pipeline = (ROOT / "audit_core" / "organizer" / "pipeline.py").read_text(
            encoding="utf-8",
        )
        builder = (ROOT / "audit_core" / "organizer" / "relation_ledger_builder.py").read_text(
            encoding="utf-8",
        )
        self.assertNotIn("legacy_gap_reason", pipeline)
        self.assertIn("def apply_usage_gap_fields(", builder)

    def test_report_layers_do_not_read_legacy_gap_fields(self):
        roots = (ROOT / "application", ROOT / "presentation", ROOT / "web")
        for root in roots:
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix not in {".py", ".js"}:
                    continue
                source = path.read_text(encoding="utf-8")
                self.assertNotIn("legacy_gap_reason", source, path)
                self.assertNotIn("legacy_missing_reasons", source, path)


if __name__ == "__main__":
    unittest.main()
