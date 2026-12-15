import unittest
from dataclasses import replace
from decimal import Decimal

from audit_core.contracts.document import (
    DocumentPage,
    TableGrid,
    TableGridCell,
    TableGridColumn,
    TableGridRow,
)
from audit_core.contracts.results import UnifiedResultEnvelope
from audit_core.contracts.structure import DocumentStructure, StructureNode
from audit_core.facts import AmountFact, FactCollection, Period
from audit_core.extractor.docx_grid import (
    _note_columns,
    _scope_for_column,
    build_docx_table_grids,
)
from audit_core.extractor.grammar import load_grammar
from audit_core.extractor.notes import facts_from_note_tables
from audit_core.extractor.table_context import resolve_docx_table_context
from audit_core.extractor.structure_tree import structure_summary
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.verification.executor import VerificationExecutor
from audit_core.organizer.verification.note_needs import iter_note_needs
from audit_core.organizer.verification.plan import create_plan
from audit_core.organizer.verification.structure import build_structural_evaluation
from application.query_service import QueryService
from verification_fixtures import fact as fixture_fact


def _docx_row(row_index, cells, logical, **extra):
    meta = {
        "section_index": 0,
        "block_index": row_index + 1,
        "grid_columns": len(logical),
        "row_cells": cells,
        "row_logical_cells": logical,
        "section_header_texts": [],
        **extra,
    }
    return DocumentPage(
        page_number=None,
        node_type="table_row",
        table_index=0,
        row_index=row_index,
        cells=logical,
        method="python-docx",
        source_version="python-docx",
        extra={"docx": meta},
    )


class WordClosedLoopFeatureTests(unittest.TestCase):
    def test_scope_column_header_wins_over_ambiguous_table_title(self):
        title = "合并及公司资产负债表"
        self.assertEqual(
            "合并",
            _scope_for_column("合并 2025年12月31日", title, "unknown"),
        )
        self.assertEqual(
            "母公司",
            _scope_for_column("公司 2025年12月31日", title, "unknown"),
        )

    def test_headerless_note_column_is_not_a_formatted_amount_column(self):
        header_rows = [{
            "logical_cells": ["", "2025年12月31日", "2025年12月31日"],
            "cells": [],
        }]
        data_rows = [
            {"logical_cells": ["项目甲", "304", "1,000"], "cells": []},
            {"logical_cells": ["项目乙", "12", "2,000"], "cells": []},
        ]
        self.assertEqual(set(), _note_columns(header_rows, data_rows, 3))

        # A genuine note column may sit away from the first column, but it
        # must be adjacent to the label and have no descriptive amount header.
        header_rows = [{
            "logical_cells": ["", "2025年", "2025年", "2025年"],
            "cells": [],
        }]
        data_rows = [
            {
                "logical_cells": ["项目甲", "", "8", "1,000"],
                "cells": [
                    {"column": 0, "grid_span": 1, "text": "项目甲"},
                    {"column": 2, "grid_span": 1, "text": "8"},
                    {"column": 3, "grid_span": 1, "text": "1,000"},
                ],
            },
            {
                "logical_cells": ["项目乙", "", "56(1)", "2,000"],
                "cells": [
                    {"column": 0, "grid_span": 1, "text": "项目乙"},
                    {"column": 2, "grid_span": 1, "text": "56(1)"},
                    {"column": 3, "grid_span": 1, "text": "2,000"},
                ],
            },
        ]
        self.assertEqual({2}, _note_columns(header_rows, data_rows, 4))

    def test_physical_span_cell_is_projected_once_and_note_is_not_amount(self):
        header = _docx_row(
            0,
            [
                {"physical_index": 0, "column": 0, "grid_span": 1, "text": "项目"},
                {"physical_index": 1, "column": 1, "grid_span": 1, "text": "附注六"},
                {"physical_index": 2, "column": 2, "grid_span": 2, "text": "2025年12月31日"},
                {"physical_index": 3, "column": 4, "grid_span": 2, "text": ""},
                {"physical_index": 4, "column": 6, "grid_span": 1, "text": "2024年12月31日"},
            ],
            ["项目", "附注六", "2025年12月31日", "2025年12月31日", "", "", "2024年12月31日"],
        )
        data = _docx_row(
            1,
            [
                {"physical_index": 0, "column": 0, "grid_span": 1, "text": "应收保费"},
                {"physical_index": 1, "column": 1, "grid_span": 2, "text": "5"},
                {"physical_index": 2, "column": 3, "grid_span": 1, "text": "900"},
                {"physical_index": 3, "column": 4, "grid_span": 1, "text": ""},
                {"physical_index": 4, "column": 5, "grid_span": 2, "text": "1,000"},
            ],
            ["应收保费", "5", "5", "900", "", "1,000", "1,000"],
        )
        tables, _ = build_docx_table_grids([header, data], load_grammar()[0])
        self.assertEqual(1, len(tables))
        table = tables[0]
        self.assertEqual(["note_reference", "as_of", "as_of"], [
            column.role for column in table.columns
        ])
        row = table.rows[1]
        self.assertEqual("应收保费", row.label)
        self.assertEqual([
            (0, "5", "note_reference", 2),
            (1, "900", "amount", 1),
            (2, "1,000", "amount", 2),
        ], [
            (cell.column, cell.raw_text, cell.amount_kind, cell.source_span)
            for cell in row.cells
        ])

    def test_note_row_period_inheritance_and_total_column_role(self):
        table = TableGrid(
            id="NOTE",
            page=None,
            title="1. 明细",
            statement_type="附注",
            context_kind="note",
            scope="合并",
            currency="人民币",
            unit="百万元",
            note_reference="7",
            columns=[
                TableGridColumn(
                    index=0, role="amount", scope="合并",
                    currency="人民币", unit="百万元",
                    header_texts=["2025年度", "金额"],
                ),
                TableGridColumn(
                    index=1, role="amount", scope="合并",
                    currency="人民币", unit="百万元",
                    header_texts=["2025年度", "合计"],
                ),
            ],
            rows=[
                TableGridRow(index=0, label="2025年度"),
                TableGridRow(
                    index=1,
                    label="明细项目",
                    cells=[
                        TableGridCell(
                            row=1, column=0, raw_text="100",
                            normalized_value=Decimal("100"),
                            amount_kind="amount", status="structure_recovered",
                            method="python-docx", confidence=0.95,
                            source_row=1, source_column=3, source_span=2,
                        ),
                        TableGridCell(
                            row=1, column=1, raw_text="100",
                            normalized_value=Decimal("100"),
                            amount_kind="amount", status="structure_recovered",
                            method="python-docx", confidence=0.95,
                        ),
                    ],
                ),
            ],
            evidence=[{
                "note_reference": "7",
                "note_child_reference": "1",
                "note_identity": {"title": "明细"},
            }],
        )
        main = AmountFact(
            id="MAIN",
            document_sha256="hash",
            raw_amount="100",
            value=Decimal("100"),
            page=None,
            location="main",
            entity="test",
            scope="合并",
            concept_id="",
            period=Period("as_of", as_of="2025-12-31"),
            measure_role="reported_amount",
            currency="人民币",
            unit="百万元",
            source_type="GENERIC_TABLE",
            evidence={"statement_type": "资产负债表", "note_reference": "7(1)"},
        )
        notes, _, _ = facts_from_note_tables(
            [table], [main], None, entity="test",
            document_sha256="hash", default_year="2025",
        )
        self.assertEqual(2, len(notes))
        self.assertTrue(all(fact.period.kind == "flow" for fact in notes))
        first = next(fact for fact in notes if fact.evidence["column_index"] == 0)
        self.assertEqual(1, first.evidence["source_row"])
        self.assertEqual(3, first.evidence["source_column"])
        self.assertEqual(2, first.evidence["source_span"])
        total = next(fact for fact in notes if fact.evidence["column_index"] == 1)
        self.assertEqual("note_total", total.measure_role)
        self.assertEqual("column_header", total.evidence["role_basis"])

    def test_total_column_does_not_promote_every_multi_row_detail_to_total(self):
        table = TableGrid(
            id="NOTE",
            page=1,
            title="债权投资",
            statement_type="附注",
            scope="合并",
            currency="人民币",
            unit="百万元",
            columns=[
                TableGridColumn(
                    index=0,
                    header_texts=["2025年12月31日"],
                    period={"year": "2025", "kind": "as_of"},
                    scope="合并",
                    currency="人民币",
                    unit="百万元",
                    status="header_bound",
                ),
                TableGridColumn(
                    index=1,
                    header_texts=["合计"],
                    period={"year": "2025", "kind": "as_of"},
                    scope="合并",
                    currency="人民币",
                    unit="百万元",
                    status="header_bound",
                ),
            ],
            rows=[
                TableGridRow(
                    index=0,
                    label="债权投资计划",
                    cells=[
                        TableGridCell(
                            row=0, column=0, raw_text="74,420",
                            normalized_value=Decimal("74420"),
                            amount_kind="explicit",
                            status="structure_recovered",
                            method="pdf-text", confidence=0.95,
                        ),
                        TableGridCell(
                            row=0, column=1, raw_text="74,420",
                            normalized_value=Decimal("74420"),
                            amount_kind="explicit",
                            status="structure_recovered",
                            method="pdf-text", confidence=0.95,
                        ),
                    ],
                ),
                TableGridRow(
                    index=1,
                    label="合计",
                    cells=[
                        TableGridCell(
                            row=1, column=0, raw_text="74,420",
                            normalized_value=Decimal("74420"),
                            amount_kind="explicit",
                            status="structure_recovered",
                            method="pdf-text", confidence=0.95,
                        ),
                        TableGridCell(
                            row=1, column=1, raw_text="74,420",
                            normalized_value=Decimal("74420"),
                            amount_kind="explicit",
                            status="structure_recovered",
                            method="pdf-text", confidence=0.95,
                        ),
                    ],
                ),
            ],
            evidence=[{
                "note_reference": "10",
                "note_child_reference": "5",
                "note_identity": {
                    "sequence_reference": "10(5)",
                    "title": "债权投资",
                },
            }],
        )
        main = fixture_fact(
            "main", "债权投资", 74420, note_reference="10(5)",
        )

        notes, _, _ = facts_from_note_tables(
            [table],
            [main],
            None,
            entity="test",
            document_sha256="hash",
            default_year="2025",
        )

        detail_total = next(
            fact for fact in notes
            if fact.evidence["raw_label"] == "债权投资计划"
            and fact.evidence["column_index"] == 1
        )
        row_total = next(
            fact for fact in notes
            if fact.evidence["raw_label"] == "合计"
            and fact.evidence["column_index"] == 1
        )
        self.assertEqual("note_detail", detail_total.measure_role)
        self.assertEqual("note_total", row_total.measure_role)

    def test_compound_references_create_one_l2_need_per_reference(self):
        main = fixture_fact("main", "货币资金", 50, note_reference="8")
        main = replace(
            main,
            evidence={
                **main.evidence,
                "note_references": ["8", "56(1)"],
            },
        )
        note_8 = fixture_fact(
            "n8", "货币资金", 50, statement="附注", measure_role="note_total",
            note_reference="8", table_title="货币资金", source_type="CITED_NOTE",
        )
        note_56 = fixture_fact(
            "n56", "货币资金", 50, statement="附注", measure_role="note_total",
            note_reference="56(1)", table_title="货币资金", source_type="CITED_NOTE",
        )
        book = FactBook(FactCollection([main, note_8, note_56]))
        needs = iter_note_needs(book)
        self.assertEqual({"8", "56(1)"}, {
            need.note_reference for need in needs
        })
        evaluation = build_structural_evaluation(
            book, source_id="src", source_name="sample.docx",
        )
        run = VerificationExecutor(create_plan("l2", ("L2",))).execute(evaluation)
        self.assertEqual(2, run.level_metrics["L2"]["reference_needs"])
        self.assertEqual(["一致", "一致"], [
            check.conclusion for check in run.checks
        ])

    def test_horizontal_total_column_check_passes(self):
        main = fixture_fact("main", "项目合计", 300, statement="附注", role="item")
        comp_a = replace(
            fixture_fact("a", "项目甲", 100, statement="附注", row=1, column=0),
            evidence={
                "raw_label": "项目甲", "statement_type": "附注",
                "table_id": "NOTE", "table_title": "项目",
                "row_index": 1, "column_index": 0,
                "column_headers": ["2025", "项目甲"],
                "note_reference": "7", "note_child_reference": "1",
                "row_role": "item",
            },
        )
        comp_b = replace(
            fixture_fact("b", "项目乙", 200, statement="附注", row=1, column=1),
            evidence={
                "raw_label": "项目乙", "statement_type": "附注",
                "table_id": "NOTE", "table_title": "项目",
                "row_index": 1, "column_index": 1,
                "column_headers": ["2025", "项目乙"],
                "note_reference": "7", "note_child_reference": "1",
                "row_role": "item",
            },
        )
        total = replace(
            fixture_fact(
                "t", "项目合计", 300, statement="附注", row=1, column=2,
                measure_role="note_total",
            ),
            evidence={
                "raw_label": "合计", "statement_type": "附注",
                "table_id": "NOTE", "table_title": "项目",
                "row_index": 1, "column_index": 2,
                "column_headers": ["2025", "合计"],
                "note_reference": "7", "note_child_reference": "1",
                "row_role": "total",
            },
        )
        evaluation = build_structural_evaluation(
            FactBook(FactCollection([main, comp_a, comp_b, total])),
            source_id="src",
            source_name="sample.docx",
        )
        horizontal = [
            row for row in evaluation.note_total_checks
            if row.role_basis == "column_total_header"
        ]
        self.assertEqual(1, len(horizontal))
        self.assertEqual("passed", horizontal[0].status)
        self.assertEqual(300, int(horizontal[0].calculated))

    def test_structure_summary_counts_multilevel_heading(self):
        structure = DocumentStructure(document_sha256="hash")
        root = structure.add_node(StructureNode(node_id="root", kind="document", title="年报"))
        structure.add_node(StructureNode(
            node_id="h2",
            kind="note_heading",
            title="(a) 明细",
            parent_id=root.node_id,
            context={"heading_level": 2, "subheading_reference": "a"},
        ))
        summary = structure_summary(structure)
        self.assertEqual(1, summary["heading_count"])
        self.assertEqual(1, summary["multi_level_heading_count"])

    def test_l2_prefers_net_note_row_over_gross_canonical_concept_match(self):
        main = replace(
            fixture_fact(
                "MAIN-TAX-ASSET", "递延所得税资产", 20996,
                note_reference="24", row=21,
                table_title="合并及公司资产负债表",
            ),
            concept_id="bs-deferred-tax-assets",
        )
        title = "(1) 递延所得税资产和递延所得税负债互抵金额和列示净额"

        def note(fact_id, label, concept, value, row):
            item = fixture_fact(
                fact_id, label, value, statement="附注", row=row,
                note_reference="24", table_title=title,
                measure_role="note_detail", source_type="CITED_NOTE",
            )
            return replace(
                item,
                concept_id=concept,
                period=main.period,
                evidence={
                    **item.evidence,
                    "note_child_reference": "1",
                    "note_title": "递延所得税资产和递延所得税负债",
                    "note_subtitle": title,
                },
            )

        gross = note(
            "NOTE-GROSS", "递延所得税资产", "bs-deferred-tax-assets",
            41456, 2,
        )
        net = note(
            "NOTE-NET", "递延所得税资产列示净额", "note-context-net",
            20996, 4,
        )
        evaluation = build_structural_evaluation(
            FactBook(FactCollection([main, gross, net])),
            source_id="source", source_name="sample.docx",
        )
        run = VerificationExecutor(create_plan("l2", ("L2",))).execute(
            evaluation
        )

        self.assertEqual(1, len(run.checks))
        check = run.checks[0]
        self.assertEqual("一致", check.conclusion)
        self.assertEqual(net.id, check.metadata["target_fact_id"])
        self.assertEqual("0", check.difference)

    def test_l2_adjustment_group_detail_is_not_bound_as_direct_target(self):
        main = replace(
            fixture_fact(
                "MAIN-OCI",
                "- Changes in the fair value of debt instruments at fair value "
                "through other comprehensive income",
                -138686,
                statement="全面收入表",
                note_reference="18",
                row=6,
                table_title="CONSOLIDATED STATEMENT OF COMPREHENSIVE INCOME",
            ),
            unit="千元",
        )
        column = TableGridColumn(
            index=0,
            role="flow",
            scope="合并",
            currency="人民币",
            unit="千元",
            header_texts=["Year ended", "31 December 2025"],
            period={"year": "2025", "kind": "flow"},
        )
        table = TableGrid(
            id="NOTE-OCI",
            page=None,
            title="18. OTHER COMPREHENSIVE INCOME",
            statement_type="附注",
            scope="合并",
            currency="人民币",
            unit="千元",
            note_reference="18",
            columns=[column],
            rows=[
                TableGridRow(
                    index=3,
                    label="Debt financial assets at fair value through "
                    "other comprehensive income",
                ),
                TableGridRow(
                    index=4,
                    label="(Losses)/Gains from changes in the fair value of "
                    "debt instruments at fair value through other "
                    "comprehensive income",
                    parent_row=3,
                    cells=[TableGridCell(
                        row=4, column=0, raw_text="(127,065)",
                        normalized_value=Decimal("-127065"),
                        amount_kind="amount", status="structure_recovered",
                        method="python-docx", confidence=0.95,
                    )],
                ),
                TableGridRow(
                    index=7,
                    label="Income tax relating to debt financial assets at "
                    "fair value through other comprehensive income",
                    parent_row=3,
                    cells=[TableGridCell(
                        row=7, column=0, raw_text="47,478",
                        normalized_value=Decimal("47478"),
                        amount_kind="amount", status="structure_recovered",
                        method="python-docx", confidence=0.95,
                    )],
                ),
            ],
            evidence=[{
                "note_reference": "18",
                "note_child_reference": "",
                "note_title": "OTHER COMPREHENSIVE INCOME",
                "note_identity": {
                    "title": "OTHER COMPREHENSIVE INCOME",
                    "parent_title": "",
                    "explicit_reference": "18",
                    "sequence_reference": "18",
                    "scope": "合并",
                },
            }],
        )
        notes, pending, _ = facts_from_note_tables(
            [table], [main], None, entity="test",
            document_sha256="hash", default_year="2025",
        )
        self.assertEqual([], pending)
        self.assertTrue(notes)
        self.assertTrue(all(
            item.evidence.get("row_group_has_adjustments") for item in notes
        ))

        evaluation = build_structural_evaluation(
            FactBook(FactCollection([main, *notes])),
            source_id="source", source_name="sample.docx",
        )
        run = VerificationExecutor(create_plan("l2", ("L2",))).execute(
            evaluation
        )

        self.assertEqual(1, len(run.checks))
        self.assertEqual("无法核对", run.checks[0].conclusion)
        self.assertEqual("TITLE_MISMATCH", run.checks[0].resolution_status)
        self.assertIsNone(run.checks[0].difference)

    def test_non_financial_docx_table_is_recovered_without_main_statement_context(self):
        structure = DocumentStructure(document_sha256="hash")
        root = structure.add_node(StructureNode(
            node_id="doc", kind="document", title="年报",
        ))
        report = structure.add_node(StructureNode(
            node_id="report", kind="report_section", title="财务报告",
            parent_id=root.node_id,
        ))
        structure.add_node(StructureNode(
            node_id="main", kind="main_statement", title="合并资产负债表",
            parent_id=report.node_id,
            context={
                "statement_type": "资产负债表",
                "scope": "合并",
                "currency": "人民币",
                "unit": "百万元",
                "section_index": 0,
                "block_index": 5,
                "source": "docx_section_header",
            },
        ))
        cases = (
            ("empty", [], "docx_empty_table"),
            (
                "signature",
                [{
                    "column": 0,
                    "grid_span": 1,
                    "text": "董事长、法定代表人",
                }],
                "docx_table_without_financial_values",
            ),
        )
        for name, cells, expected_basis in cases:
            with self.subTest(name=name):
                table = TableGrid(
                    id=f"{name}-TABLE",
                    page=None,
                    caption="合并及公司资产负债表",
                    section_index=0,
                    block_index=10,
                    source_format="docx",
                    source_grid=[{
                        "row_index": 0,
                        "cells": cells,
                        "logical_cells": [cell["text"] for cell in cells],
                    }],
                    evidence=[{
                        "source": "docx_table_snapshot",
                        "section_index": 0,
                        "block_index": 10,
                    }],
                )
                resolve_docx_table_context(
                    table, structure, load_grammar()[0],
                )

                self.assertEqual("unknown", table.context_kind)
                self.assertEqual(expected_basis, table.context_basis)
                self.assertEqual("未知表格", table.statement_type)
                self.assertEqual([], table.context_path)

    def test_l2_resolver_applies_opposite_sign_presentation_multiplier(self):
        main = replace(
            fixture_fact(
                "MAIN-TAX-LIABILITY", "递延所得税负债", 747,
                note_reference="24", row=15,
                table_title="合并资产负债表",
            ),
            concept_id="bs-deferred-tax-liabilities",
        )
        note = fixture_fact(
            "NOTE-TAX-LIABILITY", "递延所得税负债列示净额", -747,
            statement="附注", row=5, note_reference="24",
            table_title="(1) 递延所得税资产和递延所得税负债互抵金额和列示净额",
            measure_role="note_detail", source_type="CITED_NOTE",
        )
        note = replace(
            note,
            concept_id="note-context-net-liability",
            period=main.period,
            evidence={
                **note.evidence,
                "note_child_reference": "1",
                "note_title": "递延所得税资产和递延所得税负债",
            },
        )
        evaluation = build_structural_evaluation(
            FactBook(FactCollection([main, note])),
            source_id="source", source_name="sample.docx",
        )
        run = VerificationExecutor(create_plan("l2", ("L2",))).execute(
            evaluation
        )

        self.assertEqual(1, len(run.checks))
        check = run.checks[0]
        self.assertEqual("一致", check.conclusion)
        self.assertEqual("-1", check.metadata["source_multiplier"])
        self.assertEqual(
            "generic_opposite_sign", check.metadata["presentation_rule"],
        )
        self.assertEqual("0", check.difference)

    def test_analysis_completeness_view_exposes_counts_and_levels(self):
        envelope = UnifiedResultEnvelope(
            source={"id": "source", "name": "sample.docx", "status": "done"},
            coverage={
                "fact_count": 2,
                "pending_count": 0,
                "table_relations": {
                    "main_note_reference_count": 1,
                    "main_note_relation_row_count": 2,
                    "main_note_resolved_count": 1,
                    "main_note_resolved_relation_row_count": 2,
                    "main_note_checked_count": 1,
                    "table_total_candidate_count": 1,
                    "table_total_checked_count": 1,
                    "note_sum_candidate_count": 1,
                    "note_sum_checked_count": 1,
                    "main_fact_count": 1,
                    "note_fact_count": 1,
                },
                "verification": {
                    "levels": {
                        "L1": {"candidates": 1, "generated": 1, "passed": 1},
                        "L2": {
                            "candidates": 2, "generated": 2,
                            "passed": 1, "not_verifiable": 1,
                        },
                        "L3": {"candidates": 1, "generated": 1, "passed": 1},
                    },
                },
            },
        )
        source = {
            "id": "source",
            "name": "sample.docx",
            "status": "done",
            "generic_extraction": {
                "counts": {
                    "tables": 1, "amount_cells": 2, "facts": 2, "pending_items": 0,
                },
                "diagnostics": {
                    "grid": {
                        "source_table_count": 1,
                        "tables_recovered": 1,
                        "source_format": "docx",
                        "table_context_counts": {"main_statement": 1},
                        "rejection_reasons": {},
                    },
                    "document_structure": {
                        "heading_count": 1,
                        "multi_level_heading_count": 1,
                        "note_heading_count": 1,
                        "note_continuation_count": 0,
                    },
                },
            },
            "generic_tables": [{
                "id": "T1",
                "title": "合并资产负债表",
                "statement_type": "资产负债表",
                "context_kind": "main_statement",
                "scope": "合并",
                "currency": "人民币",
                "unit": "元",
                "context_path": ["财务报告", "合并资产负债表"],
                "columns": [{"period": {"year": "2025"}, "scope": "合并"}],
                "source_grid": [{"cells": [
                    {"grid_span": 1, "v_merge": ""},
                    {"grid_span": 2, "v_merge": ""},
                ]}],
            }],
            "diagnostics": {
                "note_fact_producer": {
                    "note_table_count": 0,
                    "note_fact_count": 0,
                    "source_note_table_count": 0,
                    "recovered_note_table_count": 0,
                },
            },
            "result_envelope": envelope.to_dict(),
        }
        view = QueryService().task_view({
            "id": "t" * 32,
            "status": "complete",
            "files": [source],
        })
        completeness = view.sources[0].analysisCompleteness
        self.assertEqual(1, completeness["source_table_count"])
        self.assertEqual(1, completeness["recovered_table_count"])
        self.assertEqual(1, completeness["heading_count"])
        self.assertEqual(1, completeness["multi_level_heading_count"])
        self.assertEqual(1, completeness["merged_cell_count"])
        self.assertEqual("合并资产负债表", completeness["main_statements"][0]["title"])
        self.assertTrue(completeness["summary"]["data_projection_complete"])
        self.assertTrue(completeness["summary"]["state_conserved"])
        self.assertTrue(view.coverage[0].analysisCompleteness)


if __name__ == "__main__":
    unittest.main()
