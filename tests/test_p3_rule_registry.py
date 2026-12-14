import json
import unittest
from decimal import Decimal
from pathlib import Path
import tempfile
from unittest.mock import patch

from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer import DataOrganizerProducer
from audit_core.organizer.notes import evaluate_notes
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.rules import (
    RuleExecutor,
    build_rule_ledger,
    load_reconciliation_items,
    summarize_rule_ledger,
    validate_executable_rules,
)
from audit_core.contracts.results import ProcessingContext
from application.evaluation_metrics import MetricEvaluator
from application.processing.persistence import ResultPersistenceStage
from application.task_service import TaskService
from presentation.view_models import CoverageView


ROOT = Path(__file__).resolve().parents[1]


def fact(concept, value, *, statement="资产负债表", scope="合并", year="2025"):
    period = (
        Period("as_of", as_of=f"{year}-12-31")
        if statement == "资产负债表"
        else Period("flow", start_date=f"{year}-01-01", end_date=f"{year}-12-31")
    )
    return AmountFact(
        id=f"{concept}-{scope}-{year}",
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=1,
        location="table:1:row:1",
        entity="test",
        scope=scope,
        concept_id=concept,
        period=period,
        measure_role="reported_amount",
        currency="人民币",
        unit="百万元",
        source_type="GENERIC_TABLE",
        source_path=("table", "row:1"),
        method="pdf-text",
        confidence=0.95,
        evidence={
            "raw_label": concept,
            "statement_type": statement,
            "table_id": "table",
            "row_index": 1,
            "column_index": 1,
        },
    )


class P3RuleRegistryTests(unittest.TestCase):
    def test_catalog_contains_161_unique_items_and_legacy_owners(self):
        definitions, metadata = load_reconciliation_items()

        self.assertEqual(161, len(definitions))
        self.assertEqual(161, len({item.reference_id for item in definitions}))
        self.assertEqual(17, len(metadata["legacy_rule_owners"]))
        self.assertGreater(metadata["implemented_count"], 0)
        text = (ROOT / "config" / "reconciliation_items.json").read_text(encoding="utf-8")
        for issuer in ("中国人寿", "新华保险", "友邦保险", "中国人保"):
            self.assertNotIn(issuer, text)
        self.assertNotIn("expected_calculated", text)
        self.assertNotIn("pdf_start_page", text)
        families = {item.implementation_family for item in definitions}
        self.assertIn("equity_movement", families)
        self.assertIn("management_discussion", families)
        self.assertIn("note_internal", families)

    def test_executable_rules_must_match_catalog_variants(self):
        from audit_core.organizer.relations import load_relation_rules
        definitions, catalog = load_reconciliation_items()
        rules, _ = load_relation_rules()
        owners = catalog["legacy_rule_owners"]
        for rule in rules:
            rule["reference_id"] = owners[rule["id"]]
        validate_executable_rules(definitions, rules)
        rules[0]["target"] = "tampered-target"
        with self.assertRaises(ValueError):
            validate_executable_rules(definitions, rules)

    def test_legacy_production_rules_come_from_catalog_not_legacy_loader(self):
        facts = [
            fact("bs-assets-total", 100),
            fact("bs-liabilities-total", 60),
            fact("bs-equity-total", 40),
        ]
        with patch(
            "audit_core.organizer.pipeline.load_relation_rules",
            side_effect=AssertionError("legacy loader must not run by default"),
        ):
            envelope = DataOrganizerProducer(profile="legacy").produce(ProcessingContext(
                task_id="task",
                source={"id": "source", "name": "sample.pdf"},
                fact_collection=FactCollection(facts),
            ))
        a11 = next(
            item for item in envelope.coverage["reconciliation_items"]
            if item["reference_id"] == "A11"
        )
        self.assertEqual("executed", a11["execution_status"])

    def test_legacy_relation_check_carries_reference_id_and_ledger_executes(self):
        facts = [
            fact("bs-assets-total", 100),
            fact("bs-liabilities-total", 60),
            fact("bs-equity-total", 40),
        ]
        envelope = DataOrganizerProducer(profile="legacy").produce(ProcessingContext(
            task_id="task",
            source={"id": "source", "name": "sample.pdf"},
            fact_collection=FactCollection(facts),
        ))

        relation_checks = [
            check for check in envelope.checks
            if check.metadata.get("reference_id")
        ]
        self.assertTrue(relation_checks)
        self.assertTrue(all(check.metadata["reference_id"] for check in relation_checks))
        ledger = envelope.coverage["reconciliation_items"]
        self.assertEqual(161, len(ledger))
        a11 = next(item for item in ledger if item["reference_id"] == "A11")
        self.assertEqual("implemented", a11["implementation_status"])
        self.assertEqual("executed", a11["execution_status"])
        self.assertTrue(a11["check_keys"])
        self.assertNotIn("roles", a11)
        self.assertTrue(hasattr(envelope, "_full_rule_ledger"))
        metrics = MetricEvaluator().file_metrics({
            "diagnostics": {"input": {"sha256": "hash"}, "organizer": {
                "note_link_gap_count": 0, "relation_gap_count": 0,
            }},
        }, envelope)
        self.assertEqual(161, metrics["reconciliation_item_count"].value)
        self.assertGreater(metrics["rule_implemented_count"].value, 0)
        self.assertGreater(metrics["rule_executed_count"].value, 0)
        coverage_view = CoverageView.from_envelope(envelope)
        self.assertEqual(161, coverage_view.reconciliationSummary["item_count"])
        self.assertEqual(161, len(coverage_view.ruleLedger))

    def test_full_rule_ledger_is_persisted_as_artifact(self):
        facts = [
            fact("bs-assets-total", 100),
            fact("bs-liabilities-total", 60),
            fact("bs-equity-total", 40),
        ]
        envelope = DataOrganizerProducer(profile="legacy").produce(ProcessingContext(
            task_id="a" * 32,
            source={"id": "source", "name": "sample.pdf"},
            fact_collection=FactCollection(facts),
        ))
        with tempfile.TemporaryDirectory() as directory:
            service = TaskService(Path(directory))
            source = {"id": "source", "name": "sample.pdf", "task_id": "a" * 32}
            ResultPersistenceStage(service, "test").envelope(source, envelope)
            ledger_path = Path(source["artifacts"]["rule_ledger"])
            self.assertTrue(ledger_path.is_file())
            payload = json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(161, len(payload))
            self.assertIn("roles", payload[0])
            self.assertEqual(str(ledger_path),
                             envelope.coverage["reconciliation_ledger_ref"])
            self.assertFalse(hasattr(envelope, "_full_rule_ledger"))
            self.assertNotIn("roles", source["result_envelope"]["coverage"]
                             ["reconciliation_items"][0])

    def test_rule_executor_is_the_single_family_gateway(self):
        source = (
            ROOT / "audit_core" / "organizer" / "pipeline.py"
        ).read_text(encoding="utf-8")
        self.assertIn("RuleExecutor", source)
        for direct in (
            "evaluate_relations(", "evaluate_notes(", "evaluate_note_internal(",
            "evaluate_movements(",
        ):
            self.assertNotIn(direct, source)

        facts = [
            fact("bs-assets-total", 100),
            fact("bs-liabilities-total", 60),
            fact("bs-equity-total", 40),
        ]
        from audit_core.organizer.fact_book import FactBook
        from audit_core.organizer.relations import load_relation_rules
        rules, _ = load_relation_rules()
        _, catalog = load_reconciliation_items()
        owners = catalog["legacy_rule_owners"]
        for rule in rules:
            rule["reference_id"] = owners[rule["id"]]
        result = RuleExecutor(rules).execute(
            FactBook(FactCollection(facts)),
            source_id="source",
            source_name="sample.pdf",
        )
        self.assertTrue(result.outcomes)
        self.assertTrue(all(hasattr(item, "execution_status") for item in result.outcomes))
        self.assertTrue(any(item.tracked and item.reference_id == "A11"
                            for item in result.outcomes))

    def test_planned_items_and_missing_evidence_are_not_passed(self):
        definitions, _ = load_reconciliation_items()
        ledger = build_rule_ledger(definitions, [], [{
            "reference_id": "A11",
            "reasons": ["bs-equity-total:NOT_FOUND_AMOUNT"],
        }])
        summary = summarize_rule_ledger(ledger)

        a11 = next(item for item in ledger if item["reference_id"] == "A11")
        planned = next(item for item in ledger if item["implementation_status"] == "planned")
        self.assertEqual("data_missing", a11["execution_status"])
        self.assertEqual("missing", a11["evidence_status"])
        self.assertEqual("data_missing", planned["execution_status"])
        self.assertIn("implementation_planned", planned["missing_reasons"])
        self.assertEqual(161, summary["item_count"])
        self.assertGreater(summary["execution_status_counts"]["data_missing"], 0)

    def test_dynamic_note_internal_checks_are_not_registered_as_reference_rules(self):
        total = fact("note-total", 100, statement="附注")
        detail_a = AmountFact.from_dict({
            **fact("note-a", 40, statement="附注").to_dict(),
            "measure_role": "note_detail",
        })
        detail_b = AmountFact.from_dict({
            **fact("note-b", 60, statement="附注").to_dict(),
            "measure_role": "note_detail",
        })
        total = AmountFact.from_dict({
            **total.to_dict(),
            "measure_role": "note_total",
            "evidence": {
                **total.evidence,
                "component_fact_ids": [detail_a.id, detail_b.id],
                "note_reference": "1",
                "table_id": "NOTE",
            },
        })
        envelope = DataOrganizerProducer(profile="legacy").produce(ProcessingContext(
            task_id="task",
            source={"id": "source", "name": "sample.pdf"},
            fact_collection=FactCollection([detail_a, detail_b, total]),
        ))

        note_checks = [check for check in envelope.checks if check.kind == "note_reconciliation"]
        self.assertTrue(note_checks)
        self.assertTrue(all(not check.metadata.get("reference_id") for check in note_checks))
        registered_keys = {
            key
            for item in envelope.coverage["reconciliation_items"]
            for key in item.get("check_keys") or []
        }
        self.assertTrue(all(check.key not in registered_keys for check in note_checks))

    def test_prebound_note_links_do_not_hide_remaining_note_gaps(self):
        main_linked = AmountFact.from_dict({
            **fact("bs-cash", 100).to_dict(),
            "evidence": {
                **fact("bs-cash", 100).evidence,
                "raw_label": "货币资金",
                "note_reference": "1",
            },
        })
        main_unbound = AmountFact.from_dict({
            **fact("bs-fixed-assets", 200).to_dict(),
            "id": "main-fixed-assets",
            "evidence": {
                **fact("bs-fixed-assets", 200).evidence,
                "raw_label": "固定资产",
                "note_reference": "2",
            },
        })
        note_linked = AmountFact.from_dict({
            **fact("bs-cash", 100, statement="附注").to_dict(),
            "id": "note-linked",
            "source_type": "CITED_NOTE",
            "measure_role": "note_total",
            "evidence": {
                **fact("bs-cash", 100, statement="附注").evidence,
                "note_reference": "1",
                "note_links": [{"main_fact_id": main_linked.id}],
            },
        })
        checks, _, gaps = evaluate_notes(
            FactBook(FactCollection([main_linked, main_unbound, note_linked])),
            source_id="source",
            source_name="sample.pdf",
        )

        self.assertEqual(1, len(checks))
        self.assertEqual(1, len(gaps))
        self.assertEqual("2", gaps[0]["note_reference"])
        self.assertEqual(main_unbound.id, gaps[0]["main_fact_id"])


if __name__ == "__main__":
    unittest.main()
