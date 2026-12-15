import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from application.evaluation_metrics import MetricEvaluator
from application.batch_service import _write_file_artifacts
from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.contracts.audit_api import ReconciliationFileResult
from audit_core.contracts.document import (
    TableGrid,
    TableGridCell,
    TableGridColumn,
    TableGridRow,
)
from audit_core.extractor.table_catalog import build_table_catalog
from audit_core.organizer import DataOrganizerProducer
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.gap_taxonomy import target_fact_diagnosis
from audit_core.organizer.table_relations import evaluate_table_relations
from audit_core.contracts.results import CheckResult, ProcessingContext


def _fact(
    concept,
    value,
    *,
    fact_id,
    table_id,
    statement="资产负债表",
    scope="合并",
    currency="人民币",
    unit="百万元",
    row=0,
    column=1,
    row_role="item",
    row_level=0,
    parent_row=None,
    source_type="GENERIC_TABLE",
    measure_role="reported_amount",
    note_reference="",
    note_child="",
    label=None,
    components=(),
    period_year="2025",
    table_title="测试表",
    restatement="unknown",
):
    period = Period(
        "as_of" if statement in {"资产负债表", "附注"} else "flow",
        as_of=f"{period_year}-12-31" if statement in {"资产负债表", "附注"} else "",
        start_date=f"{period_year}-01-01" if statement not in {"资产负债表", "附注"} else "",
        end_date=f"{period_year}-12-31",
        restatement=restatement,
    )
    evidence = {
        "raw_label": label or concept,
        "standard_label": label or concept,
        "statement_type": statement,
        "table_id": table_id,
        "table_title": table_title,
        "row_index": row,
        "column_index": column,
        "column_headers": [f"{period_year}年"],
        "note_reference": note_reference,
        "note_child_reference": note_child,
        "row_role": row_role,
        "row_level": row_level,
        "parent_row": parent_row,
        "component_fact_ids": list(components),
    }
    return AmountFact(
        id=fact_id,
        document_sha256="hash",
        raw_amount=str(value),
        value=Decimal(str(value)),
        page=10 if table_id.startswith("MAIN") else 20,
        location=f"{table_id}:{row}:{column}",
        entity="issuer",
        scope=scope,
        concept_id=concept,
        period=period,
        measure_role=measure_role,
        currency=currency,
        unit=unit,
        source_type=source_type,
        source_path=(table_id, f"row:{row}", f"column:{column}"),
        method="pdf-text",
        confidence=0.9,
        evidence=evidence,
    )


class R2TableRelationTests(unittest.TestCase):
    def test_exact_parent_note_path_excludes_nested_subnote_candidates(self):
        main = _fact(
            "bs-other-assets", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(17)", note_child="17", label="其他资产",
        )
        parent_note = _fact(
            "bs-other-assets", 100, fact_id="note-parent",
            table_id="NOTE-10-17", statement="附注",
            source_type="CITED_NOTE", measure_role="note_total",
            note_reference="10", note_child="17", row_role="total",
            label="合计", table_title="其他资产",
        )
        parent_note.evidence["note_identity"] = {
            "explicit_reference": "10",
            "child_reference": "17",
            "sequence_reference": "10(17)",
        }
        child_note = _fact(
            "bs-other-assets", 50, fact_id="note-child",
            table_id="NOTE-10-17-1", statement="附注",
            source_type="CITED_NOTE", measure_role="note_total",
            note_reference="10", note_child="17", row_role="total",
            label="合计", table_title="其他应收款",
        )
        child_note.evidence["note_identity"] = {
            "explicit_reference": "10",
            "child_reference": "17",
            "sequence_reference": "10(17)(1)",
        }

        report = evaluate_table_relations(
            FactBook(FactCollection([main, parent_note, child_note])),
            source_id="src", source_name="sample.pdf",
        )

        self.assertEqual(1, len(report.main_note_checks))
        self.assertEqual("passed", report.main_note_checks[0]["status"])
        self.assertEqual(parent_note.id, report.main_note_checks[0]["note_fact_id"])
        self.assertEqual(
            [parent_note.id],
            report.main_note_usage_ledger[0]["candidate_fact_ids"],
        )

    def test_parent_note_reference_resolves_unique_row_in_direct_subnote(self):
        main = _fact(
            "bs-cash-end", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(46)", note_child="46",
            label="期末现金及现金等价物余额",
        )
        subnote_a = _fact(
            "cf-net-profit", 50, fact_id="subnote-a",
            table_id="NOTE-10-46-1", statement="附注",
            source_type="CITED_NOTE", measure_role="note_detail",
            note_reference="10", note_child="46", row=0,
            label="净利润", table_title="将净利润调节为经营活动的现金流量",
        )
        subnote_a.evidence["note_identity"] = {
            "explicit_reference": "10",
            "child_reference": "46",
            "sequence_reference": "10(46)(1)",
        }
        subnote_b = _fact(
            "bs-cash-end", 100, fact_id="subnote-b",
            table_id="NOTE-10-46-2", statement="附注",
            source_type="CITED_NOTE", measure_role="note_detail",
            note_reference="10", note_child="46", row=1,
            label="期末现金及现金等价物余额",
            table_title="列示于现金流量表的现金及现金等价物包括",
        )
        subnote_b.evidence["note_identity"] = {
            "explicit_reference": "10",
            "child_reference": "46",
            "sequence_reference": "10(46)(2)",
        }

        report = evaluate_table_relations(
            FactBook(FactCollection([main, subnote_a, subnote_b])),
            source_id="src", source_name="sample.pdf",
        )

        self.assertEqual(1, len(report.main_note_checks))
        self.assertEqual("passed", report.main_note_checks[0]["status"])
        self.assertEqual(subnote_b.id, report.main_note_checks[0]["note_fact_id"])

    def test_unrelated_main_tables_with_same_statement_type_do_not_share_family(self):
        actual = _fact(
            "cf-operating", 100, fact_id="actual-cf", table_id="MAIN-CF",
            statement="现金流量表", table_title="2025年度合并现金流量表",
        )
        discussion = _fact(
            "cf-operating", 100, fact_id="discussion-cf", table_id="MDA-CF",
            statement="现金流量表",
            table_title="8.0%，主要是受市场利率变化的影响。现金流量表",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([actual, discussion])),
            source_id="src", source_name="sample.pdf",
        )

        self.assertEqual(2, report.summary["main_table_count"])
        self.assertEqual(
            2,
            len({
                item["table_family_id"]
                for item in report.main_statement_tables
            }),
        )

    def test_table_catalog_keeps_unbound_main_table_and_note_reference_rows(self):
        table = TableGrid(
            id="MAIN-BS",
            page=20,
            title="合并资产负债表",
            statement_type="资产负债表",
            scope="合并",
            currency="人民币",
            unit="百万元",
            context_kind="main_statement",
            status="structure_recovered",
            columns=[
                TableGridColumn(index=0, role="note_reference"),
                TableGridColumn(
                    index=1,
                    role="as_of",
                    period={"year": "2025", "kind": "as_of"},
                    scope="合并",
                    currency="人民币",
                    unit="百万元",
                ),
            ],
            rows=[
                TableGridRow(
                    index=0,
                    label="货币资金",
                    cells=[
                        TableGridCell(row=0, column=0, raw_text="6"),
                        TableGridCell(row=0, column=1, raw_text="100"),
                    ],
                ),
            ],
            evidence=[{"page": 20}],
        )

        catalog = build_table_catalog([table])

        self.assertEqual(1, len(catalog))
        self.assertEqual("MAIN-BS", catalog[0]["table_id"])
        self.assertEqual(1, catalog[0]["note_reference_row_count"])
        self.assertEqual(["2025"], catalog[0]["periods"])

    def test_table_catalog_records_main_table_without_bound_facts(self):
        catalog = [{
            "table_id": "MAIN-CF",
            "page": 30,
            "title": "合并现金流量表",
            "statement_type": "现金流量表",
            "scope": "合并",
            "currency": "人民币",
            "unit": "百万元",
            "context_kind": "main_statement",
            "note_reference": "",
            "note_title": "",
            "context_path": ["财务报告", "合并现金流量表"],
            "row_count": 12,
            "column_count": 3,
            "periods": ["2025"],
            "note_reference_row_count": 4,
            "status": "structure_recovered",
            "confidence": 0.9,
            "reasons": [],
            "evidence_pages": [30],
        }]

        report = evaluate_table_relations(
            FactBook(FactCollection([], diagnostics={"table_catalog": catalog})),
            source_id="src",
            source_name="sample.pdf",
        )

        self.assertEqual(1, report.summary["main_table_count"])
        self.assertEqual(1, report.summary["verified_main_table_count"])
        self.assertEqual(0, report.main_statement_tables[0]["fact_count"])
        self.assertEqual(12, report.main_statement_tables[0]["row_count"])
        self.assertEqual(4, report.main_statement_tables[0]["note_reference_row_count"])

    def test_main_note_and_table_sum_ledgers_are_built_from_evidence(self):
        main_detail_a = _fact(
            "bs-current-assets-cash", 60, fact_id="main-a", table_id="MAIN-BS",
            row=0, label="货币资金",
        )
        main_detail_b = _fact(
            "bs-current-assets-inventory", 40, fact_id="main-b", table_id="MAIN-BS",
            row=1, label="存货",
        )
        main_total = _fact(
            "bs-current-assets-total", 100, fact_id="main-total", table_id="MAIN-BS",
            row=2, row_role="total", note_reference="6", label="流动资产合计",
            components=(main_detail_a.id, main_detail_b.id),
        )
        note_detail_a = _fact(
            "note-cash", 60, fact_id="note-a", table_id="NOTE-6", statement="附注",
            source_type="CITED_NOTE", measure_role="note_detail", note_reference="6",
            row=0, label="货币资金",
        )
        note_detail_b = _fact(
            "note-inventory", 40, fact_id="note-b", table_id="NOTE-6", statement="附注",
            source_type="CITED_NOTE", measure_role="note_detail", note_reference="6",
            row=1, label="存货",
        )
        note_total = _fact(
            "bs-current-assets-total", 100, fact_id="note-total", table_id="NOTE-6",
            statement="附注", source_type="CITED_NOTE", measure_role="note_total",
            note_reference="6", row=2, row_role="total", label="合计",
            components=(note_detail_a.id, note_detail_b.id),
            table_title="流动资产合计",
        )
        book = FactBook(FactCollection([
            main_detail_a, main_detail_b, main_total,
            note_detail_a, note_detail_b, note_total,
        ]))

        report = evaluate_table_relations(book, source_id="src", source_name="sample.pdf")

        self.assertEqual(1, report.summary["main_table_count"])
        self.assertEqual(1, report.summary["main_note_reference_count"])
        self.assertEqual(1, report.summary["main_note_resolved_count"])
        self.assertEqual(1, report.summary["main_note_checked_count"])
        self.assertEqual(1, report.summary["main_note_passed_count"])
        self.assertEqual(1, report.summary["note_sum_candidate_count"])
        self.assertEqual("passed", report.note_internal_sum_checks[0]["status"])
        self.assertEqual("resolved", report.main_note_usage_ledger[0]["resolution_status"])
        self.assertEqual("passed", report.main_note_usage_ledger[0]["comparison_status"])
        main_summary = next(
            row for row in report.table_verification_summary
            if row["table_role"] == "main_statement"
        )
        self.assertEqual(1, main_summary["total_passed_count"])
        self.assertEqual(1, main_summary["main_note_resolved_count"])

    def test_internal_check_gaps_use_stage_taxonomy(self):
        main_total = _fact(
            "bs-current-assets-total", 100, fact_id="main-total",
            table_id="MAIN-BS", row=0, row_role="total",
            note_reference="6", label="流动资产合计",
        )
        note_total = _fact(
            "bs-current-assets-total", 100, fact_id="note-total",
            table_id="NOTE-6", statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="6",
            row=0, row_role="total", label="合计",
            table_title="流动资产合计",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main_total, note_total])),
            source_id="src", source_name="sample.pdf",
        )

        by_kind = {
            row["kind"]: row
            for row in report.relation_gap_ledger
        }
        self.assertEqual(
            "INTERNAL_COMPONENT_MISSING",
            by_kind["table_total_sum"]["gap_reason"],
        )
        self.assertEqual(
            "INTERNAL_COMPONENT_MISSING",
            by_kind["note_internal_sum"]["gap_reason"],
        )
        self.assertEqual(
            {
                "INTERNAL_COMPONENT_MISSING": 2,
            },
            report.summary["not_verifiable_reason_counts"],
        )
        self.assertEqual(
            {
                "component_missing": 2,
            },
            report.summary["not_verifiable_gap_subreason_counts"],
        )
        self.assertEqual(
            2,
            report.summary["relation_gap_domain_summary"]["internal_check"]["count"],
        )
        self.assertEqual(
            0,
            report.summary["relation_gap_domain_summary"]["main_note_relation"]["count"],
        )

    def test_characterization_report_projection_stays_stable(self):
        main_cash = _fact(
            "bs-cash", 100, fact_id="main-cash", table_id="MAIN-BS",
            row=0, note_reference="9",
        )
        main_loan = _fact(
            "bs-loan", 50, fact_id="main-loan", table_id="MAIN-BS",
            row=1, note_reference="10",
        )
        note_cash = _fact(
            "bs-cash", 100, fact_id="note-cash", table_id="NOTE-9",
            statement="\u8d44\u4ea7\u8d1f\u503a\u8868",
            source_type="CITED_NOTE", measure_role="note_total",
            note_reference="9", row=0, row_role="total",
            table_title="bs-cash",
        )
        report = evaluate_table_relations(
            FactBook(FactCollection([main_cash, main_loan, note_cash])),
            source_id="src", source_name="sample.pdf",
        )

        usage_core = [
            {
                key: row[key]
                for key in (
                    "main_fact_id", "resolution_status", "comparison_status",
                    "gap_reason", "gap_subreason", "legacy_gap_reason",
                    "missing_reasons", "candidate_fact_ids",
                )
            }
            for row in report.main_note_usage_ledger
        ]
        gap_core = [
            {
                key: row.get(key)
                for key in (
                    "kind", "status", "gap_reason", "gap_subreason", "reasons",
                )
            }
            for row in report.relation_gap_ledger
        ]
        summary_core = {
            key: report.summary[key]
            for key in (
                "main_note_reference_count", "main_note_resolved_count",
                "main_note_missing_count", "main_note_checked_count",
                "main_note_passed_count", "main_note_fact_need_count",
                "main_note_fact_need_unresolved_count",
                "not_verifiable_reason_counts",
                "not_verifiable_gap_subreason_counts",
                "table_total_candidate_count", "note_sum_candidate_count",
                "note_sum_not_verifiable_count",
            )
        }

        self.assertEqual([
            {
                "main_fact_id": "main-cash",
                "resolution_status": "resolved",
                "comparison_status": "passed",
                "gap_reason": "",
                "gap_subreason": "",
                "legacy_gap_reason": "",
                "missing_reasons": [],
                "candidate_fact_ids": ["note-cash"],
            },
            {
                "main_fact_id": "main-loan",
                "resolution_status": "missing",
                "comparison_status": "not_verifiable",
                "gap_reason": "NOTE_HEADING_MISSING",
                "gap_subreason": "heading_not_found",
                "legacy_gap_reason": "NOTE_HEADING_MISSING",
                "missing_reasons": ["note_total_missing", "note_heading_missing"],
                "candidate_fact_ids": [],
            },
        ], usage_core)
        self.assertEqual([
            {
                "kind": "main_note_usage",
                "status": "missing",
                "gap_reason": "NOTE_HEADING_MISSING",
                "gap_subreason": "heading_not_found",
                "reasons": ["note_total_missing", "note_heading_missing"],
            },
            {
                "kind": "note_internal_sum",
                "status": "not_verifiable",
                "gap_reason": "INTERNAL_COMPONENT_MISSING",
                "gap_subreason": "component_missing",
                "reasons": ["component_missing"],
            },
        ], gap_core)
        self.assertEqual({
            "main_note_reference_count": 2,
            "main_note_resolved_count": 1,
            "main_note_missing_count": 1,
            "main_note_checked_count": 1,
            "main_note_passed_count": 1,
            "main_note_fact_need_count": 2,
            "main_note_fact_need_unresolved_count": 1,
            "not_verifiable_reason_counts": {
                "INTERNAL_COMPONENT_MISSING": 1,
                "NOTE_HEADING_MISSING": 1,
            },
            "not_verifiable_gap_subreason_counts": {
                "component_missing": 1,
                "heading_not_found": 1,
            },
            "table_total_candidate_count": 0,
            "note_sum_candidate_count": 1,
            "note_sum_not_verifiable_count": 1,
        }, summary_core)
        self.assertEqual("passed", report.main_note_checks[0]["status"])
        self.assertEqual("0", report.main_note_checks[0]["difference"])

    def test_same_note_family_resolves_reference_but_keeps_amount_ambiguous(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            row=0, note_reference="9", label="货币资金",
        )
        note_a = _fact(
            "bs-cash", 100, fact_id="note-a", table_id="NOTE-9A", statement="附注",
            source_type="CITED_NOTE", measure_role="note_total", note_reference="9",
            row=0, row_role="total", label="合计", table_title="货币资金",
        )
        note_b = _fact(
            "bs-cash", 999, fact_id="note-b", table_id="NOTE-9B", statement="附注",
            source_type="CITED_NOTE", measure_role="note_total", note_reference="9",
            row=0, row_role="total", label="合计", table_title="货币资金",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, note_a, note_b])),
            source_id="src", source_name="sample.pdf",
        )

        self.assertEqual("resolved", report.main_note_usage_ledger[0]["resolution_status"])
        self.assertEqual([], report.main_note_checks)
        self.assertEqual(2, len(report.main_note_usage_ledger[0]["candidate_fact_ids"]))
        self.assertEqual("multiple_note_candidates",
                         report.main_note_usage_ledger[0]["missing_reasons"][0])
        self.assertEqual(
            "MULTIPLE_TARGETS",
            report.main_note_usage_ledger[0]["gap_reason"],
        )
        self.assertEqual(
            "MULTIPLE_TARGET_TOTALS",
            report.main_note_usage_ledger[0]["legacy_gap_reason"],
        )

    def test_prebound_link_resolves_reference_without_claiming_amount_check(self):
        main = _fact(
            "bs-deferred-tax-assets", 20996, fact_id="main", table_id="MAIN-BS",
            row=0, note_reference="24", label="递延所得税资产",
        )
        note = _fact(
            "bs-deferred-tax-assets", 1183, fact_id="note", table_id="NOTE-24",
            statement="附注", source_type="CITED_NOTE", measure_role="note_total",
            note_reference="24", row=0, row_role="total", label="合计",
            table_title="未确认递延所得税资产的可抵扣亏损",
        )
        note.evidence["note_links"] = [{"main_fact_id": main.id}]

        report = evaluate_table_relations(
            FactBook(FactCollection([main, note])),
            source_id="src", source_name="sample.pdf",
        )

        self.assertEqual("resolved", report.main_note_usage_ledger[0]["resolution_status"])
        self.assertEqual("not_verifiable",
                         report.main_note_usage_ledger[0]["comparison_status"])
        self.assertEqual("note_title_mismatch",
                         report.main_note_usage_ledger[0]["missing_reasons"][0])
        self.assertEqual(
            "TITLE_MISMATCH",
            report.main_note_usage_ledger[0]["gap_reason"],
        )
        self.assertEqual([], report.main_note_checks)

    def test_linked_table_count_means_reference_found_not_amount_verified(self):
        main_facts = [
            _fact(
                f"bs-row-{reference}", 100, fact_id=f"main-{reference}",
                table_id="MAIN-BS", row=index, note_reference=str(reference),
                label=f"项目{reference}",
            )
            for index, reference in enumerate((1, 2, 3, 4))
        ]
        note_facts = [
            _fact(
                f"note-row-{reference}", 999, fact_id=f"note-{reference}",
                table_id=f"NOTE-{reference}", statement="附注",
                source_type="CITED_NOTE", measure_role="note_total",
                note_reference=str(reference), row=0, row_role="total",
                label="合计", table_title=f"附表{reference}",
            )
            for reference in (1, 2, 3)
        ]

        report = evaluate_table_relations(
            FactBook(FactCollection([*main_facts, *note_facts])),
            source_id="src", source_name="sample.pdf",
        )

        self.assertEqual(4, report.summary["main_note_reference_count"])
        self.assertEqual(3, report.summary["main_note_resolved_count"])
        self.assertEqual(1, report.summary["main_note_missing_count"])
        self.assertEqual(3, report.summary["linked_note_table_count"])
        self.assertEqual(0, report.summary["main_note_checked_count"])

    def test_child_note_reference_does_not_fall_back_to_parent_or_sibling(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(1)", note_child="1", label="货币资金",
        )
        parent_note = _fact(
            "bs-cash", 100, fact_id="parent-note", table_id="NOTE-10",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", row_role="total",
            label="合计", table_title="货币资金",
        )
        sibling_note = _fact(
            "bs-cash", 999, fact_id="sibling-note", table_id="NOTE-10-2",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="2",
            row_role="total", label="合计", table_title="货币资金",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, parent_note, sibling_note])),
            source_id="src", source_name="sample.pdf",
        )

        row = report.main_note_usage_ledger[0]
        self.assertEqual("missing", row["resolution_status"])
        self.assertEqual("note_total_missing", row["missing_reasons"][0])
        self.assertEqual([], report.main_note_checks)

    def test_parent_only_main_requires_unique_parent_candidate(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10", label="货币资金",
        )
        child_a = _fact(
            "bs-cash", 100, fact_id="child-a", table_id="NOTE-10-1",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="1",
            row_role="total", label="合计", table_title="其他资产",
        )
        child_b = _fact(
            "bs-cash", 200, fact_id="child-b", table_id="NOTE-10-2",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="2",
            row_role="total", label="合计", table_title="其他资产",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, child_a, child_b])),
            source_id="src", source_name="sample.pdf",
        )

        row = report.main_note_usage_ledger[0]
        self.assertEqual("ambiguous", row["resolution_status"])
        self.assertEqual("parent_number_multiple", row["reference_match_basis"])
        self.assertEqual("MULTIPLE_TARGETS", row["gap_reason"])
        self.assertEqual(
            "NOTE_TABLE_BOUNDARY_AMBIGUOUS",
            row["legacy_gap_reason"],
        )
        self.assertEqual(2, len(row["note_family_ids"]))
        self.assertEqual([], report.main_note_checks)

    def test_missing_note_reason_distinguishes_heading_and_table_recovery(self):
        main_with_heading = _fact(
            "bs-reverse-repo-assets", 100, fact_id="main-heading",
            table_id="MAIN-BS", row=0, note_reference="10(2)",
            note_child="2", label="买入返售金融资产",
        )
        main_without_heading = _fact(
            "bs-loan", 50, fact_id="main-no-heading", table_id="MAIN-BS",
            row=1, note_reference="9(1)", note_child="1", label="贷款",
        )
        diagnostics = {"note_fact_producer": {"identity_records": [{
            "chapter_scope": "合并",
            "explicit_reference": "10",
            "sequence_reference": "10(2)",
            "child_reference": "2",
        }]}}
        report = evaluate_table_relations(
            FactBook(FactCollection(
                [main_with_heading, main_without_heading],
                diagnostics=diagnostics,
            )),
            source_id="src", source_name="sample.pdf",
        )
        by_label = {
            row["main_row_label"]: row
            for row in report.main_note_usage_ledger
        }
        self.assertEqual(
            "NOTE_TABLE_NOT_FOUND",
            by_label["买入返售金融资产"]["gap_reason"],
        )
        self.assertEqual(
            "NOTE_TABLE_NOT_RECOVERED",
            by_label["买入返售金融资产"]["legacy_gap_reason"],
        )
        self.assertEqual(
            "NOTE_HEADING_MISSING",
            by_label["贷款"]["gap_reason"],
        )

    def test_note_pending_cells_are_cell_binding_incomplete_not_table_missing(self):
        main = _fact(
            "bs-reverse-repo-assets", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(2)", note_child="2", label="买入返售金融资产",
        )
        diagnostics = {
            "note_fact_producer": {
                "identity_records": [{
                    "chapter_scope": "合并",
                    "explicit_reference": "10",
                    "sequence_reference": "10(2)",
                    "child_reference": "2",
                }],
                "pending_items": [{
                    "page": 166,
                    "reasons": ["currency_unbound", "unit_unbound"],
                    "evidence": {
                        "note_identity": {
                            "chapter_scope": "合并",
                            "explicit_reference": "10",
                            "child_reference": "2",
                        },
                    },
                }],
            },
        }
        report = evaluate_table_relations(
            FactBook(FactCollection([main], diagnostics=diagnostics)),
            source_id="src", source_name="sample.pdf",
        )

        row = report.main_note_usage_ledger[0]
        self.assertEqual("NOTE_CELL_BINDING_INCOMPLETE", row["gap_reason"])
        self.assertEqual("currency_unbound", row["gap_subreason"])
        self.assertIn("unit_unbound", row["gap_detail_reasons"])
        self.assertEqual("NOTE_TABLE_NOT_RECOVERED", row["legacy_gap_reason"])

    def test_resolved_note_detail_is_used_when_total_missing(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(1)", note_child="1", label="货币资金",
        )
        note_detail = _fact(
            "note-cash-detail", 100, fact_id="note", table_id="NOTE-10-1",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_detail", note_reference="10", note_child="1",
            row=0, label="明细", table_title="货币资金",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, note_detail])),
            source_id="src", source_name="sample.pdf",
        )

        row = report.main_note_usage_ledger[0]
        self.assertEqual("resolved", row["resolution_status"])
        self.assertEqual("passed", row["comparison_status"])
        self.assertEqual("note_detail", row["note_measure_role"])
        self.assertEqual("", row["gap_reason"])
        self.assertEqual("", row["gap_subreason"])
        self.assertEqual("", row["legacy_gap_reason"])

    def test_target_fact_diagnosis_splits_concept_period_and_restatement(self):
        cases = (
            ("concept_mismatch", "not-cash", "2024", "unknown"),
            ("period_mismatch", "bs-cash", "2024", "unknown"),
            ("restatement_mismatch", "bs-cash", "2025", "restated"),
        )
        for expected, note_concept, note_year, note_restatement in cases:
            with self.subTest(expected=expected):
                main = _fact(
                    "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
                    note_reference="10(1)", note_child="1",
                    label="货币资金", period_year="2025",
                )
                note = _fact(
                    note_concept, 100, fact_id="note", table_id="NOTE-10-1",
                    statement="附注", source_type="CITED_NOTE",
                    measure_role="note_total", note_reference="10", note_child="1",
                    row_role="total", label="合计", table_title="货币资金",
                    period_year=note_year, restatement=note_restatement,
                )
                self.assertEqual(
                    expected, target_fact_diagnosis(main, [note])[0],
                )

    def test_resolved_note_period_gap_is_note_period_not_provided(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(1)", note_child="1",
            label="货币资金", period_year="2025",
        )
        note = _fact(
            "bs-cash", 100, fact_id="note", table_id="NOTE-10-1",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="1",
            row_role="total", label="合计", table_title="货币资金",
            period_year="2024",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, note])),
            source_id="src", source_name="sample.pdf",
        )
        row = report.main_note_usage_ledger[0]

        self.assertEqual("NOTE_PERIOD_NOT_PROVIDED", row["gap_reason"])
        self.assertEqual("note_period_not_provided", row["gap_subreason"])
        self.assertEqual("not_verifiable", row["comparison_status"])
        self.assertEqual("", row["note_fact_id"])

    def test_resolved_note_without_recovered_facts_is_table_not_found(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(1)", note_child="1", label="货币资金",
        )
        catalog = [{
            "table_id": "NOTE-10-1",
            "page": 166,
            "title": "货币资金",
            "statement_type": "附注",
            "scope": "合并",
            "currency": "人民币",
            "unit": "百万元",
            "context_kind": "note",
            "note_reference": "10",
            "note_child_reference": "1",
            "note_title": "货币资金",
            "status": "structure_recovered",
        }]
        report = evaluate_table_relations(
            FactBook(FactCollection(
                [main], diagnostics={"table_catalog": catalog},
            )),
            source_id="src", source_name="sample.pdf",
        )
        row = report.main_note_usage_ledger[0]
        self.assertEqual("resolved", row["resolution_status"])
        self.assertEqual("not_verifiable", row["comparison_status"])
        self.assertEqual("NOTE_TABLE_NOT_FOUND", row["gap_reason"])
        self.assertEqual("table_has_no_facts", row["gap_subreason"])
        self.assertEqual("NOTE_TABLE_NOT_RECOVERED", row["legacy_gap_reason"])

    def test_path_and_fact_need_ids_are_distinct(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(1)", note_child="1", label="货币资金",
        )
        note = _fact(
            "bs-cash", 100, fact_id="note", table_id="NOTE-10-1",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="1",
            row_role="total", label="合计", table_title="货币资金",
        )
        report = evaluate_table_relations(
            FactBook(FactCollection([main, note])),
            source_id="src", source_name="sample.pdf",
        )
        row = report.main_note_usage_ledger[0]
        self.assertIn(":合并:10:1", row["path_need_id"])
        self.assertIn("bs-cash", row["fact_need_id"])
        self.assertNotEqual(row["path_need_id"], row["fact_need_id"])
        self.assertEqual(1, report.summary["main_note_fact_need_count"])

    def test_parent_only_main_uses_title_to_choose_unique_parent_candidate(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10", label="货币资金",
        )
        cash_note = _fact(
            "bs-cash", 100, fact_id="cash-note", table_id="NOTE-10-1",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="1",
            row_role="total", label="合计", table_title="货币资金",
        )
        other_note = _fact(
            "bs-other", 200, fact_id="other-note", table_id="NOTE-10-2",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="2",
            row_role="total", label="合计", table_title="其他资产",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, cash_note, other_note])),
            source_id="src", source_name="sample.pdf",
        )

        row = report.main_note_usage_ledger[0]
        self.assertEqual("resolved", row["resolution_status"])
        self.assertEqual("parent_number_and_title", row["reference_match_basis"])
        self.assertEqual("passed", row["comparison_status"])

    def test_parent_only_main_uses_unique_note_family_with_child_metadata(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10", label="货币资金",
        )
        note = _fact(
            "bs-cash", 100, fact_id="note", table_id="NOTE-10-1",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="1",
            row_role="total", label="合计", table_title="货币资金",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, note])),
            source_id="src", source_name="sample.pdf",
        )

        row = report.main_note_usage_ledger[0]
        self.assertEqual("resolved", row["resolution_status"])
        self.assertEqual("parent_number_unique", row["reference_match_basis"])
        self.assertEqual("passed", row["comparison_status"])

    def test_exact_child_path_uses_title_to_choose_among_same_path_nodes(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(1)", note_child="1", label="货币资金",
        )
        cash_note = _fact(
            "bs-cash", 100, fact_id="cash-note", table_id="NOTE-10-1-A",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="1",
            row_role="total", label="合计", table_title="货币资金",
        )
        other_note = _fact(
            "bs-cash", 999, fact_id="other-note", table_id="NOTE-10-1-B",
            scope="母公司",
            statement="附注", source_type="CITED_NOTE",
            measure_role="note_total", note_reference="10", note_child="1",
            row_role="total", label="合计", table_title="其他资产",
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([main, cash_note, other_note])),
            source_id="src", source_name="sample.pdf",
        )

        row = report.main_note_usage_ledger[0]
        self.assertEqual("resolved", row["resolution_status"])
        self.assertEqual("note_path_and_title", row["reference_match_basis"])
        self.assertEqual("passed", row["comparison_status"])

    def test_catalog_child_reference_resolves_exact_main_child_path(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            note_reference="10(1)", note_child="1", label="货币资金",
        )
        catalog = [{
            "table_id": "NOTE-10-1",
            "page": 20,
            "title": "货币资金",
            "statement_type": "附注",
            "scope": "合并",
            "currency": "人民币",
            "unit": "百万元",
            "context_kind": "note",
            "note_reference": "10",
            "note_child_reference": "1",
            "note_title": "货币资金",
            "context_path": ["附注", "10", "1"],
            "row_count": 2,
            "column_count": 2,
            "periods": ["2025"],
            "note_reference_row_count": 0,
            "status": "structure_recovered",
            "confidence": 0.9,
            "reasons": [],
            "evidence_pages": [20],
        }]

        report = evaluate_table_relations(
            FactBook(FactCollection(
                [main], diagnostics={"table_catalog": catalog},
            )),
            source_id="src", source_name="sample.pdf",
        )

        row = report.main_note_usage_ledger[0]
        self.assertEqual("resolved", row["resolution_status"])
        self.assertEqual("note_path_unique", row["reference_match_basis"])
        self.assertEqual(1, report.summary["linked_note_table_count"])
        self.assertEqual("not_verifiable", row["comparison_status"])

    def test_registered_relation_check_is_projected_as_table_total_evidence(self):
        total = _fact(
            "bs-assets-total", 100, fact_id="total", table_id="MAIN-BS",
            row=2, row_role="total", label="资产总计",
        )
        component_a = _fact(
            "bs-current-assets", 60, fact_id="a", table_id="MAIN-BS",
            row=0, label="流动资产",
        )
        component_b = _fact(
            "bs-non-current-assets", 40, fact_id="b", table_id="MAIN-BS",
            row=1, label="非流动资产",
        )
        check = CheckResult(
            key="src:check",
            kind="numeric_reconciliation",
            source_id="src",
            source_name="sample.pdf",
            formula="流动资产 + 非流动资产",
            calculated="100",
            disclosed="100",
            difference="0",
            conclusion="一致",
            evidence=[
                {"fact_id": total.id, "role": "target", "page": 10},
                {"fact_id": component_a.id, "role": "operand:bs-current-assets", "page": 10},
                {"fact_id": component_b.id, "role": "operand:bs-non-current-assets", "page": 10},
            ],
            metadata={"tolerance": "1"},
        )

        report = evaluate_table_relations(
            FactBook(FactCollection([total, component_a, component_b])),
            source_id="src",
            source_name="sample.pdf",
            relation_checks=[check],
        )

        self.assertEqual(1, report.summary["table_total_checked_count"])
        self.assertEqual(1, report.summary["table_total_passed_count"])
        self.assertEqual("registered_relation",
                         report.table_total_checks[0]["formula_source"])
        self.assertEqual(
            {component_a.id, component_b.id},
            set(report.table_total_checks[0]["component_fact_ids"]),
        )

    def test_data_organizer_exposes_r2_report_without_changing_checks(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            row=0, note_reference="9", label="货币资金",
        )
        producer = DataOrganizerProducer(profile="legacy")
        envelope = producer.produce(ProcessingContext(
            task_id="task",
            source={"id": "src", "name": "sample.pdf", "status": "done"},
            stage="reconciliation",
            fact_collection=FactCollection([main]),
        ))

        report = envelope.diagnostics["organizer"]["table_relations"]
        self.assertEqual(1, report["summary"]["main_note_reference_count"])
        self.assertEqual("2026.12.09", report["summary"]["gap_taxonomy_version"])
        self.assertEqual(64, len(report["summary"]["gap_taxonomy_sha256"]))
        self.assertEqual(
            1,
            envelope.coverage["table_relations"]["main_note_reference_count"],
        )
        self.assertTrue(any(
            row["kind"] == "main_note_usage"
            for row in report["relation_gap_ledger"]
        ))
        metrics = MetricEvaluator().file_metrics(
            {
                "diagnostics": {
                    "input": {"sha256": "hash"},
                    "organizer": envelope.diagnostics["organizer"],
                },
            },
            envelope,
        )
        self.assertEqual(1, metrics["main_note_reference_count"].value)
        self.assertEqual(0, metrics["main_note_resolved_count"].value)
        self.assertEqual(
            1,
            envelope.diagnostics["organizer"]["unique_note_need_unresolved_count"],
        )
        self.assertEqual(
            1,
            envelope.diagnostics["organizer"]["main_fact_note_link_gap_count"],
        )
        self.assertEqual(
            "NOTE_HEADING_MISSING",
            envelope.diagnostics["organizer"]["main_fact_note_link_gaps"][0]["reason"],
        )
        self.assertEqual(
            envelope.diagnostics["organizer"]["main_fact_note_link_gap_count"],
            envelope.diagnostics["organizer"]["note_link_gap_count"],
        )
        self.assertEqual(1, metrics["unique_note_need_unresolved_count"].value)
        self.assertEqual(1, metrics["main_fact_note_link_gap_count"].value)

    def test_unique_note_gap_and_main_fact_gap_are_split_in_organizer(self):
        main_facts = [
            _fact(
                concept, 100, fact_id=f"main-{concept}", table_id="MAIN-BS",
                row=index, note_reference="9", label=str(concept),
            )
            for index, concept in enumerate(("bs-cash", "bs-inventory", "bs-loan"))
        ]

        envelope = DataOrganizerProducer(profile="legacy").produce(ProcessingContext(
            task_id="task",
            source={"id": "src", "name": "sample.pdf", "status": "done"},
            stage="reconciliation",
            fact_collection=FactCollection(main_facts),
        ))

        organizer = envelope.diagnostics["organizer"]
        table_summary = organizer["table_relations"]["summary"]
        self.assertEqual(1, table_summary["main_note_reference_count"])
        self.assertEqual(1, table_summary["main_note_missing_count"])
        self.assertEqual(1, organizer["unique_note_need_unresolved_count"])
        self.assertEqual(3, organizer["main_fact_note_link_gap_count"])
        self.assertEqual(
            organizer["main_fact_note_link_gap_count"],
            organizer["note_link_gap_count"],
        )
        self.assertEqual(
            1, envelope.coverage["unique_note_need_unresolved_count"],
        )
        self.assertEqual(
            3, envelope.coverage["main_fact_note_link_gap_count"],
        )

        metrics = MetricEvaluator().file_metrics(
            {
                "diagnostics": {
                    "input": {"sha256": "hash"},
                    "organizer": organizer,
                },
            },
            envelope,
        )
        self.assertEqual(1, metrics["unique_note_need_unresolved_count"].value)
        self.assertEqual(3, metrics["main_fact_note_link_gap_count"].value)
        self.assertEqual(3, metrics["note_link_gap_count"].value)

    def test_batch_artifacts_include_table_relation_ledgers(self):
        main = _fact(
            "bs-cash", 100, fact_id="main", table_id="MAIN-BS",
            row=0, note_reference="9", label="货币资金",
        )
        envelope = DataOrganizerProducer(profile="legacy").produce(ProcessingContext(
            task_id="task",
            source={"id": "src", "name": "sample.pdf", "status": "done"},
            stage="reconciliation",
            fact_collection=FactCollection([main]),
        ))
        result = ReconciliationFileResult(
            source_id="src",
            sha256="hash",
            relative_path="sample.pdf",
            status="done",
            envelope=envelope,
            diagnostics={"organizer": envelope.diagnostics["organizer"]},
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifacts = _write_file_artifacts(
                artifact_root=root,
                relative_path=result.relative_path,
                file_result=result,
                task={"files": [{"id": "src", "artifacts": {}}]},
                run_fingerprint="fingerprint",
            )
            self.assertIn("main_note_usage", artifacts)
            self.assertIn("amount_binding_gaps", artifacts)
            self.assertIn("artifact_manifest", artifacts)
            self.assertTrue((root / "main_note_usage_ledger.csv").is_file())
            self.assertTrue((root / "table_total_checks.csv").is_file())
            self.assertTrue((root / "amount_binding_gaps.csv").is_file())
            summary = json.loads((root / "r2_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(1, summary["main_note_reference_count"])
            manifest = json.loads(
                (root / "artifact_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual("fingerprint", manifest["run_fingerprint"])
            self.assertEqual(64, len(manifest["result_fingerprint"]))
            artifact_keys = {item["key"] for item in manifest["artifacts"]}
            self.assertIn("relation_gap_ledger", artifact_keys)
            self.assertIn("amount_binding_gaps", artifact_keys)


if __name__ == "__main__":
    unittest.main()
