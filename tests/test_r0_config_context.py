import json
import tempfile
import unittest
from pathlib import Path

from audit_core.config import ConfigError, config_digests, load_config, load_manifest
from audit_core.contracts.document import TableGrid, TableGridRow
from audit_core.contracts.results import UnifiedResultEnvelope
from audit_core.extractor.facts import amount_cells_from_table
from audit_core.extractor.context_rules import ContextRuleEngine
from application.evaluation_metrics import MetricEvaluator


ROOT = Path(__file__).resolve().parents[1]


class _Terminology:
    def match(self, label, statement=None, industry=None):
        values = {
            "货币资金": ("bs-cash", ["资产负债表"]),
            "定期存款": ("bs-term-deposits", ["资产负债表"]),
        }
        value = values.get(label)
        if value is None:
            return []
        return [{
            "id": value[0],
            "standard_name": label,
            "statements": value[1],
            "match_score": 1.0,
        }]


def _table(*, statement="附注", title="财务报表附注"):
    return TableGrid(
        id="table-1",
        page=10,
        title=title,
        statement_type=statement,
        rows=[
            TableGridRow(index=0, label="种植物保险"),
            TableGridRow(index=1, label="合计", role="total"),
        ],
    )


class R0ConfigTests(unittest.TestCase):
    def test_manifest_loads_all_iteration_configs_and_digests(self):
        manifest = load_manifest()
        self.assertEqual(1, manifest["schema_version"])
        for name in ("context_rules", "gap_taxonomy", "iteration_policy",
                     "iteration_backlog", "reconciliation_items",
                     "reconciliation_acceptance"):
            self.assertIn(name, manifest["configs"])
            artifact = load_config(name)
            self.assertTrue(artifact.payload)
            self.assertEqual(64, len(artifact.sha256))
        digests = config_digests(("context_rules", "iteration_policy"))
        self.assertEqual(
            {"context_rules", "iteration_policy", "combined"}, set(digests)
        )

    def test_unlisted_and_outside_config_paths_are_rejected(self):
        with self.assertRaises(ConfigError):
            load_config("not_registered")
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.json"
            manifest.write_text(json.dumps({
                "schema_version": 1,
                "configs": {
                    "escape": {"path": "../escape.json", "schema_version": 1},
                },
            }), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config("escape", manifest_path=manifest)


class R0ContextRuleTests(unittest.TestCase):
    def setUp(self):
        self.engine = ContextRuleEngine.load()

    def test_unique_note_label_gets_stable_contextual_identity(self):
        table = _table()
        row = table.rows[0]
        first = self.engine.binding(table, row, set())
        second = self.engine.binding(table, row, set())
        self.assertIsNotNone(first)
        self.assertEqual(first, second)
        self.assertEqual("note-context-", first.concept_id[:13])
        self.assertEqual("contextual_note_label", first.basis)
        self.assertEqual("contextual_role", first.concept_kind)

    def test_duplicate_role_uses_row_context_and_non_concepts_are_rejected(self):
        table = _table()
        duplicate = type(table.rows[1])(index=1, label="合计", role="total")
        first = self.engine.binding(table, duplicate, {"合计"})
        second = self.engine.binding(table, duplicate, {"合计"})
        self.assertEqual(first, second)
        self.assertEqual("contextual_row_role", first.basis)
        self.assertIsNone(self.engine.binding(table, TableGridRow(index=2, label="2025年12月31日"), set()))
        self.assertIsNone(self.engine.binding(table, TableGridRow(index=3, label="单位：人民币百万元"), set()))

    def test_statement_inference_is_configured_and_context_neutral(self):
        table = _table(statement="未知表格", title="资产负债表项目")
        table.rows = [
            TableGridRow(index=0, label="货币资金"),
            TableGridRow(index=1, label="定期存款"),
        ]
        inference = self.engine.infer_statement(table, _Terminology(), industry="保险")
        self.assertEqual("资产负债表", inference["statement_type"])
        self.assertEqual("repeated_exact_row_semantics", inference["basis"])
        self.assertIsNone(
            self.engine.infer_statement(
                _table(statement="未知表格", title=""), _Terminology(), industry="保险"
            )
        )

    def test_contextual_cells_are_not_reported_as_canonical_binding(self):
        table = _table()
        table.columns = []
        table.rows = [TableGridRow(
            index=0,
            label="种植物保险",
            cells=[type("Cell", (), {
                "column": 0,
                "raw_text": "100",
                "normalized_value": 100,
                "amount_kind": "explicit",
                "confidence": 0.95,
                "method": "pdf-text",
                "label_source": "pdf-text",
                "amount_source": "pdf-text",
                "region_id": "",
                "reasons": [],
                "page": 10,
                "bbox": [0, 0, 1, 1],
            })()],
        )]
        cells, _ = amount_cells_from_table(table, _Terminology(), industry="保险")
        self.assertEqual(1, len(cells))
        self.assertEqual("contextual_role", cells[0].concept_kind)
        self.assertEqual("contextual_only", cells[0].binding_kind)

    def test_metrics_keep_canonical_and_contextual_fact_rates_separate(self):
        envelope = UnifiedResultEnvelope(
            source={"id": "source", "name": "sample.pdf"},
            facts=[
                {
                    "id": "canonical", "concept_id": "bs-cash", "value": "1",
                    "evidence": {"concept_kind": "canonical", "binding_kind": "complete"},
                },
                {
                    "id": "context", "concept_id": "note-context-1", "value": "1",
                    "evidence": {"concept_kind": "contextual_role", "binding_kind": "contextual_only"},
                },
                {
                    "id": "unresolved", "concept_id": "unknown", "value": "1",
                    "evidence": {"concept_kind": "unresolved", "binding_kind": "pending"},
                },
            ],
            coverage={},
        )
        metrics = MetricEvaluator().file_metrics({
            "diagnostics": {"input": {"sha256": "hash"}},
            "generic_extraction": {"counts": {"amount_cells": 3}},
        }, envelope)
        self.assertEqual(3, metrics["total_fact_count"].value)
        self.assertEqual(1, metrics["bound_fact_count"].value)
        self.assertEqual(1, metrics["contextual_role_fact_count"].value)
        self.assertEqual(1, metrics["unresolved_fact_count"].value)
        self.assertAlmostEqual(1 / 3, metrics["canonical_binding_rate"].value, places=5)


if __name__ == "__main__":
    unittest.main()
