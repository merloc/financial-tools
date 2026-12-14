import ast
import io
import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

import app
from application.query_service import QueryService
from audit_core.contracts.results import ProcessingContext, ResultProducer
from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.organizer import DataOrganizerProducer, FactBook
from audit_core.organizer.coverage import build_coverage
from audit_core.organizer.notes import evaluate_note_internal, evaluate_notes
from audit_core.organizer.relations import evaluate_relations, load_relation_rules
from audit_core.semantics.terminology import TerminologyStore
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]


class Phase1Terminology:
    warning = ""

    def match(self, label, statement=None, industry=None):
        names = {
            "资产总计": ("bs-assets-total", "资产总计"),
            "负债合计": ("bs-liabilities-total", "负债合计"),
            "股东权益合计": ("bs-equity-total", "股东权益合计"),
            "负债及股东权益总计": ("bs-liabilities-equity", "负债及股东权益总计"),
        }
        if label not in names:
            return []
        concept, standard = names[label]
        return [{"id": concept, "standard_name": standard, "match_score": 1.0}]


def _word(text, x0, y0, width=100, height=14):
    return {"text": text, "bbox": [x0, y0, x0 + width, y0 + height], "confidence": 0.95}


def synthetic_pages():
    words = [
        _word("合并资产负债表", 250, 40, 240, 22),
        _word("单位：人民币百万元", 380, 75, 220, 14),
        _word("项目", 70, 110, 70, 14),
        _word("2024年", 480, 110, 70, 14),
        _word("2023年", 630, 110, 70, 14),
        _word("合并", 200, 140, 70, 14),
        _word("资产总计", 70, 190, 150, 14), _word("2,000", 480, 190, 70, 14), _word("1,900", 630, 190, 70, 14),
        _word("负债合计", 70, 230, 150, 14), _word("1,000", 480, 230, 70, 14), _word("950", 630, 230, 70, 14),
        _word("股东权益合计", 70, 270, 180, 14), _word("1,000", 480, 270, 70, 14), _word("950", 630, 270, 70, 14),
        _word("负债及股东权益总计", 70, 310, 220, 14), _word("2,000", 480, 310, 70, 14), _word("1,900", 630, 310, 70, 14),
    ]
    return [{
        "page": 1, "raw": "合并资产负债表", "text": "合并资产负债表",
        "width": 1000, "height": 700, "method": "pdf-text", "confidence": 0.95,
        "words": words, "visual_tables": [{"horizontal": 6, "vertical": 3}],
    }]


def fact(concept, value, *, statement="资产负债表", period_year="2024", scope="合并",
         raw_label=None, note_reference="", note_child="", fact_id=None, page=10,
         source_type="PRIMARY_STATEMENT", table_id="T", measure_role="reported_amount"):
    as_of = f"{period_year}-12-31"
    period = Period("flow", start_date=f"{period_year}-01-01", end_date=as_of) if statement in {
        "利润表", "现金流量表", "收入表", "全面收入表"
    } else Period("as_of", as_of=as_of)
    return AmountFact(
        id=fact_id or f"{concept}-{scope}-{period_year}-{table_id}",
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=page,
        location=f"table:{table_id}:row:1",
        entity="issuer",
        scope=scope,
        concept_id=concept,
        period=period,
        measure_role=measure_role,
        currency="人民币",
        unit="百万元",
        source_type=source_type,
        source_path=(table_id, "row:1"),
        method="pdf-text",
        confidence=0.9,
        evidence={
            "raw_label": raw_label or concept,
            "standard_label": raw_label or concept,
            "statement_type": statement,
            "table_id": table_id,
            "table_title": f"{statement}表",
            "row_index": 1,
            "column_index": 1,
            "column_headers": [f"{period_year}年"],
            "restatement": "unknown",
            "note_reference": note_reference,
            "note_child_reference": note_child,
            "bbox": [0, 0, 10, 10],
            "source_text": f"{raw_label or concept} {value}",
            "page_method": "pdf-text",
        },
    )


class Phase1FactBookTests(unittest.TestCase):
    def test_fact_collection_roundtrip_and_indexes(self):
        cash = fact("cash", 10)
        collection = FactCollection([cash], pending=[], diagnostics={"pipeline": "test"})
        restored = FactCollection.from_dict(collection.to_dict())
        self.assertEqual("10", restored.facts[0].to_dict()["value"])

        book = FactBook(restored)
        self.assertEqual(1, len(book.by_statement["资产负债表"]))
        self.assertEqual(1, len(book.by_scope["合并"]))
        self.assertEqual(1, len(book.by_concept["cash"]))
        selection = book.unique(book.key_for(cash))
        self.assertEqual("CONFIRMED", selection.reason_code)
        self.assertEqual(cash.id, selection.fact.id)

    def test_multiple_candidates_are_rejected_without_value_selection(self):
        first = fact("cash", 10, table_id="A", fact_id="A")
        second = fact("cash", 999, table_id="B", fact_id="B")
        book = FactBook(FactCollection([first, second]))
        selection = book.unique(book.key_for(first))
        self.assertEqual("MULTIPLE_AMOUNT_CANDIDATES", selection.reason_code)
        self.assertIsNone(selection.fact)
        self.assertEqual({first.id, second.id}, {item.id for item in selection.candidates})
        self.assertTrue(all(not decision.selected for decision in selection.decisions))

    def test_ambiguous_relation_keeps_candidate_fact_ids_in_evidence(self):
        facts = [
            fact("bs-assets-total", 100, table_id="A", fact_id="assets-a"),
            fact("bs-assets-total", 101, table_id="B", fact_id="assets-b"),
            fact("bs-liabilities-total", 60), fact("bs-equity-total", 40),
        ]
        rules, _ = load_relation_rules()
        checks, _, _ = evaluate_relations(FactBook(FactCollection(facts)), rules[:1],
                                          source_id="src", source_name="sample.pdf",
                                          include_unresolved=True)
        self.assertEqual("无法核对", checks[0].conclusion)
        self.assertEqual({"assets-a", "assets-b"}, {
            item["fact_id"] for item in checks[0].evidence if item["role"] == "target_candidate"
        })

    def test_source_constraint_resolves_only_without_value_comparison(self):
        first = fact("cash", 10, table_id="A", fact_id="A")
        second = fact("cash", 999, table_id="B", fact_id="B")
        book = FactBook(FactCollection([first, second]))
        selection = book.unique(book.key_for(first), source_table_id="B")
        self.assertEqual(second.id, selection.fact.id)


class Phase1RelationTests(unittest.TestCase):
    def test_configured_relation_uses_fact_ids_and_tolerance(self):
        facts = [
            fact("bs-assets-total", 100), fact("bs-liabilities-total", 60),
            fact("bs-equity-total", 40), fact("bs-liabilities-equity", 100),
        ]
        rules, metadata = load_relation_rules()
        checks, decisions, gaps = evaluate_relations(
            FactBook(FactCollection(facts)), rules, source_id="src", source_name="sample.pdf",
            include_unresolved=True,
        )
        self.assertTrue(metadata["sha256"])
        self.assertEqual({"GEN-BS01", "GEN-BS02", "GEN-BS03", "GEN-BS06-合并"},
                         {check.metadata["rule_id"] for check in checks})
        self.assertEqual("一致", checks[0].conclusion)
        self.assertIn("100", {item["value"] for item in checks[0].evidence})
        self.assertTrue(checks[0].metadata["evidence_fact_ids"])
        self.assertTrue(decisions)
        self.assertFalse(gaps)

    def test_missing_operand_is_explicit_not_guessed(self):
        facts = [fact("bs-assets-total", 100)]
        rules, _ = load_relation_rules()
        checks, _, gaps = evaluate_relations(
            FactBook(FactCollection(facts)), rules, source_id="src", source_name="sample.pdf",
            include_unresolved=True,
        )
        self.assertEqual("无法核对", checks[0].conclusion)
        self.assertEqual("EVIDENCE_INCOMPLETE", checks[0].resolution_status)
        self.assertIn("bs-liabilities-total:NOT_FOUND_AMOUNT",
                      checks[0].metadata["missing_reasons"])
        self.assertEqual([], gaps)

    def test_optional_operand_is_skipped_without_making_tolerance_impossible(self):
        facts = [
            fact("bs-equity-total", 100, scope="母公司"), fact("equity-paid-in-capital", 30, scope="母公司"),
            fact("equity-capital-reserve", 20, scope="母公司"),
            fact("equity-other-comprehensive-income", -10, scope="母公司"),
            fact("equity-surplus-reserve", 10, scope="母公司"),
            fact("equity-general-risk-reserve", 5, scope="母公司"),
            fact("equity-retained-earnings", 45, scope="母公司"),
        ]
        rules, _ = load_relation_rules()
        bs06 = next(rule for rule in rules if rule["id"] == "GEN-BS06-母公司")
        checks, _, _ = evaluate_relations(FactBook(FactCollection(facts)), [bs06],
                                          source_id="src", source_name="sample.pdf")
        self.assertEqual("一致", checks[0].conclusion)
        self.assertEqual([], checks[0].metadata["missing_reasons"])

    def test_rule_file_is_schema_valid_and_issuer_neutral(self):
        text = (ROOT / "config" / "generic_relation_rules.json").read_text(encoding="utf-8")
        data = json.loads(text)
        self.assertEqual(1, data["schema_version"])
        self.assertGreaterEqual(len(data["rules"]), 16)
        self.assertTrue(any(rule.get("scopes") for rule in data["rules"]))
        for issuer in ("中国人寿", "新华保险", "友邦保险", "中国人保"):
            self.assertNotIn(issuer, text)

    def test_every_rule_concept_is_declared_by_bundled_terminology(self):
        terminology = TerminologyStore.validate(
            json.loads((ROOT / "config" / "terminology.default.json").read_text(encoding="utf-8"))
        )
        ids = {term["id"] for term in terminology}
        rules, _ = load_relation_rules()
        referenced = {rule["target"] for rule in rules} | {
            operand["concept"] for rule in rules for operand in rule["operands"]
        }
        self.assertEqual(set(), referenced - ids)

    def test_income_and_cash_flow_relation_signs_follow_negative_disclosure(self):
        facts = [
            fact("pl-revenue", 100, statement="利润表"),
            fact("pl-operating-expenses", -40, statement="利润表"),
            fact("pl-operating-profit", 60, statement="利润表"),
            fact("cf-operating-inflow", 200, statement="现金流量表"),
            fact("cf-operating-outflow", -50, statement="现金流量表"),
            fact("cf-operating-net-cash", 150, statement="现金流量表"),
        ]
        rules, _ = load_relation_rules()
        selected = [rule for rule in rules if rule["id"] in {"GEN-PL01", "GEN-CF01"}]
        checks, _, gaps = evaluate_relations(FactBook(FactCollection(facts)), selected,
                                             source_id="src", source_name="sample.pdf")
        self.assertEqual([], gaps)
        self.assertEqual({"一致"}, {check.conclusion for check in checks})


class Phase1NoteAndProducerTests(unittest.TestCase):
    def test_note_match_and_missing_note_use_only_fact_metadata(self):
        main = fact("bs-cash", 50, note_reference="8", fact_id="main-cash", table_id="MAIN")
        note = fact("bs-cash", 50, statement="附注", note_reference="8",
                    source_type="CITED_NOTE", fact_id="note-cash", table_id="NOTE",
                    measure_role="note_total")
        checks, decisions, gaps = evaluate_notes(FactBook(FactCollection([main, note])),
                                                 source_id="src", source_name="sample.pdf",
                                                 include_unresolved=True)
        self.assertEqual(1, len(checks))
        self.assertEqual("一致", checks[0].conclusion)
        self.assertEqual({"main-cash", "note-cash"}, set(checks[0].metadata["evidence_fact_ids"]))
        self.assertIn("note-cash", {decision.fact_id for decision in decisions})
        self.assertEqual([], gaps)

        missing_checks, _, _ = evaluate_notes(FactBook(FactCollection([main])),
                                              source_id="src", source_name="sample.pdf",
                                              include_unresolved=True)
        self.assertEqual("无法核对", missing_checks[0].conclusion)
        self.assertEqual("NOT_FOUND_AMOUNT", missing_checks[0].resolution_status)

    def test_note_match_resolves_parent_child_reference_without_raw_string_equality(self):
        main = fact("bs-cash", 50, note_reference="10(1)", fact_id="main-cash",
                    table_id="MAIN")
        note = fact("bs-cash", 50, statement="附注", note_reference="10",
                    note_child="1", source_type="CITED_NOTE", fact_id="note-cash",
                    table_id="NOTE", measure_role="note_total")

        checks, decisions, gaps = evaluate_notes(
            FactBook(FactCollection([main, note])),
            source_id="src",
            source_name="sample.pdf",
        )

        self.assertEqual([], gaps)
        self.assertEqual(1, len(checks))
        self.assertEqual("一致", checks[0].conclusion)
        self.assertEqual(
            {"main-cash", "note-cash"},
            set(checks[0].metadata["evidence_fact_ids"]),
        )
        self.assertIn("note-cash", {decision.fact_id for decision in decisions})

    def test_note_match_does_not_treat_child_as_parent_total(self):
        main = fact("bs-cash", 50, note_reference="10", fact_id="main-cash",
                    table_id="MAIN")
        child_note = fact("bs-cash", 50, statement="附注", note_reference="10",
                          note_child="1", source_type="CITED_NOTE",
                          fact_id="note-cash", table_id="NOTE",
                          measure_role="note_total")

        checks, _, gaps = evaluate_notes(
            FactBook(FactCollection([main, child_note])),
            source_id="src",
            source_name="sample.pdf",
            include_unresolved=True,
        )

        self.assertEqual(1, len(gaps))
        self.assertEqual("NOT_FOUND_AMOUNT", gaps[0]["reason"])
        self.assertEqual(1, len(checks))
        self.assertEqual("无法核对", checks[0].conclusion)
        self.assertEqual("NOT_FOUND_AMOUNT", checks[0].resolution_status)

    def test_prebound_note_link_uses_fact_metadata_and_recomputes_presentation_sign(self):
        main = fact("pl-admin-expenses", -100, statement="利润表", period_year="2025",
                    raw_label="业务及管理费", note_reference="38", fact_id="main-expense",
                    table_id="MAIN")
        note = fact("pl-admin-expenses", 100, statement="附注", period_year="2025",
                    raw_label="业务及管理费", note_reference="38", fact_id="note-expense",
                    table_id="NOTE", source_type="CITED_NOTE", measure_role="note_total")
        note.evidence["note_links"] = [{
            "result_id": "note-link-38",
            "main_fact_id": main.id,
            "source_multiplier": "-1",
            "presentation_rule": "expense_occurrence_to_profit_effect",
        }]
        checks, _, gaps = evaluate_notes(FactBook(FactCollection([main, note])),
                                         source_id="src", source_name="sample.pdf")
        self.assertEqual(1, len(checks))
        self.assertEqual([], gaps)
        self.assertEqual("一致", checks[0].conclusion)
        self.assertEqual({"main-expense", "note-expense"}, set(checks[0].metadata["evidence_fact_ids"]))
        self.assertEqual("expense_occurrence_to_profit_effect", checks[0].metadata["presentation_rule"])

    def test_note_crosscheck_accepts_structurally_ready_contextual_note(self):
        main = fact("货币资金", 50, note_reference="8", fact_id="main-cash", table_id="MAIN")
        note = fact(
            "货币资金", 50, statement="附注", note_reference="8",
            source_type="CITED_NOTE", fact_id="note-cash", table_id="NOTE",
            measure_role="note_total",
        )
        note = replace(
            note,
            evidence={
                **note.evidence,
                "concept_kind": "contextual_role",
                "table_title": "货币资金",
            },
        )

        checks, _, gaps = evaluate_notes(
            FactBook(FactCollection([main, note])),
            source_id="src",
            source_name="sample.pdf",
        )

        self.assertEqual([], gaps)
        self.assertEqual(1, len(checks))
        self.assertEqual("一致", checks[0].conclusion)

    def test_discovered_notes_are_reported_as_unsupported_when_not_yet_bound(self):
        collection = FactCollection([fact("bs-cash", 50)], diagnostics={"statement_coverage": {"附注": 3}})
        coverage = build_coverage(collection, [], [])
        self.assertEqual(3, coverage["note_table_count"])
        self.assertEqual(0, coverage["note_check_count"])
        self.assertEqual("附注主表核对", coverage["unsupported"][0]["name"])
        self.assertIn("附注主表核对", coverage["uncovered"])

    def test_note_internal_relation_is_recomputed_from_fact_ids(self):
        def note_fact(name, value, row, role, components=()):
            data = fact(name, value, statement="附注", period_year="2025",
                        raw_label=name, fact_id=f"note-{row}", table_id="NOTE",
                        source_type="CITED_NOTE", measure_role=role)
            data.evidence["component_fact_ids"] = list(components)
            data.evidence["note_reference"] = "9"
            return data
        detail_a = note_fact("分部A", 40, 0, "note_detail")
        detail_b = note_fact("分部B", 60, 1, "note_detail")
        subtotal_a = note_fact("小计A", 100, 2, "note_subtotal", [detail_a.id, detail_b.id])
        detail_c = note_fact("分部C", 20, 3, "note_detail")
        subtotal_b = note_fact("小计B", 20, 4, "note_subtotal", [detail_c.id])
        total = note_fact("合计", 120, 5, "note_total", [subtotal_a.id, subtotal_b.id])
        checks, _ = evaluate_note_internal(FactBook(FactCollection(
            [detail_a, detail_b, subtotal_a, detail_c, subtotal_b, total]
        )), source_id="src", source_name="sample.pdf")
        self.assertEqual(1, len(checks))
        self.assertEqual("一致", checks[0].conclusion)
        self.assertEqual({subtotal_a.id, subtotal_b.id, total.id},
                         set(checks[0].metadata["evidence_fact_ids"]))

    def test_data_organizer_implements_result_producer_without_reading_pdf(self):
        facts = [fact("bs-assets-total", 100), fact("bs-liabilities-total", 60),
                 fact("bs-equity-total", 40), fact("bs-liabilities-equity", 100)]
        producer = DataOrganizerProducer(profile="legacy")
        self.assertIsInstance(producer, ResultProducer)
        envelope = producer.produce(ProcessingContext(
            task_id="task", source={"id": "src", "name": "sample.pdf", "status": "done"},
            stage="reconciliation",
            fact_collection=FactCollection(facts, diagnostics={"pipeline_version": "generic"}),
            metadata={"application_version": "test"},
        ))
        self.assertEqual("data_organizer", envelope.metadata["producer"])
        self.assertGreaterEqual(len(envelope.checks), 3)
        self.assertTrue(all(check.evidence for check in envelope.checks))
        self.assertEqual(len(facts), envelope.coverage["fact_count"])
        self.assertEqual("FACT_ONLY; no PDF, OCR or extraction record was read",
                         envelope.diagnostics["organizer"]["boundary"])
        self.assertGreater(envelope.diagnostics["organizer"]["relation_gap_count"], 0)

        forbidden = {"fitz", "pymupdf", "audit_core.extraction", "analysis_engine",
                     "report_adapters", "note_reconciliation"}
        imported = set()
        for path in (ROOT / "audit_core" / "organizer").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
        self.assertFalse(forbidden & imported, forbidden & imported)

    def test_app_process_switches_to_generic_extraction_and_data_organizer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files_dir = root / "files"
            tasks_dir = root / "tasks"
            files_dir.mkdir()
            (files_dir / "source.pdf").write_bytes(b"fake")
            task_id = "e" * 32
            task = {
                "id": task_id, "created": "2026-11-28", "updated": "2026-11-28",
                "status": "processing", "stage": "reconciliation",
                "files": [{"id": "source", "name": "sample.pdf", "stored": "source.pdf",
                           "status": "queued"}],
                "generated_version": app.APP_VERSION,
            }
            extract_mock = Mock(return_value=synthetic_pages())
            with patch.object(app, "FILES", files_dir), \
                 patch.object(app, "TASKS", tasks_dir), \
                 patch.object(app, "extract", extract_mock), \
                 patch.object(app, "file_diagnostics", return_value={"sha256": "hash", "extension": ".pdf"}), \
                 patch.object(app, "metadata", return_value={"company": "test", "year": "2024", "pages": 1}), \
                 patch("application.bootstrap.runtime_diagnostics", return_value={}):
                app.save_task(task)
                app._processing_service(Phase1Terminology()).process(task_id)

            persisted = json.loads((tasks_dir / f"{task_id}.json").read_text(encoding="utf-8"))
            source = persisted["files"][0]
            self.assertEqual("done", source["status"])
            self.assertEqual(100, source["progress"]["percent"])
            self.assertEqual("done", source["progress"]["stage"])
            self.assertIn("progress_callback", extract_mock.call_args.kwargs)
            self.assertEqual("data_organizer", source["result_envelope"]["metadata"]["producer"])
            self.assertEqual("data_organizer", source["result_envelope"]["diagnostics"]["organizer"]["producer"])
            self.assertGreaterEqual(len(source["result_envelope"]["facts"]), 4)
            timings = source["diagnostics"]["timings"]
            for key in (
                "document_extraction_seconds", "generic_extraction_seconds",
                "note_fact_production_seconds", "data_organizer_and_persist_seconds",
                "source_total_seconds",
            ):
                self.assertIn(key, timings)
                self.assertGreaterEqual(timings[key], 0)
            self.assertEqual([], source["extractions"])
            self.assertGreater(len(source["result_envelope"]["checks"]), 0)
            view = QueryService(current_version=app.APP_VERSION).task_view(persisted)
            self.assertEqual(len(source["result_envelope"]["checks"]), len(view.results))
            self.assertEqual("done", view.sources[0].status)
            self.assertEqual(100, view.sources[0].progress["percent"])
            book = load_workbook(io.BytesIO(app.EXPORT_SERVICE.export_xlsx(persisted, "full", {})))
            self.assertIn("检查汇总", book.sheetnames)
            self.assertIn("L1-主表内部核对", book.sheetnames)
            self.assertIn("L2-主表附注核对", book.sheetnames)
            self.assertIn("L3-附注内部核对", book.sheetnames)


if __name__ == "__main__":
    unittest.main()

