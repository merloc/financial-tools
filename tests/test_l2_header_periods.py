import unittest
from types import SimpleNamespace

from audit_core.facts import SHARED_SCOPE
from audit_core.contracts.document import (
    DocumentPage,
    GridLine,
    TableGrid,
    TableGridColumn,
)
from audit_core.extractor.docx_grid import build_docx_table_grids
from audit_core.extractor.facts import _period_object
from audit_core.extractor.headers import (
    bind_header,
    is_attribution_only_header,
    period_from_header_text,
)
from audit_core.extractor.notes import _fallback_period


def _header_line(text, *tokens):
    return GridLine(
        index=0,
        text=text,
        tokens=[
            {"text": token, "bbox": list(bbox)}
            for token, bbox in tokens
        ],
    )


class L2HeaderPeriodTests(unittest.TestCase):
    def test_attribution_year_is_not_a_reporting_period(self):
        header = "计入2024年度非经常性损益的金额"
        self.assertTrue(is_attribution_only_header(header))
        self.assertEqual({}, period_from_header_text(header, kind="flow"))

    def test_reporting_year_column_may_also_carry_non_recurring_context(self):
        period = period_from_header_text(
            "2023年度 非经常性损益的金额",
            kind="flow",
        )
        self.assertEqual("2023", period["year"])
        self.assertEqual("flow", period["kind"])

    def test_declared_statement_period_kind_is_not_overridden_by_wording(self):
        period = period_from_header_text(
            "截至2025年12月31日止年度财务报表",
            kind="as_of",
        )
        self.assertEqual("2025", period["year"])
        self.assertEqual("as_of", period["kind"])

    def test_english_header_keeps_exact_opening_date(self):
        period = period_from_header_text(
            "As at 1 January 2024",
            kind="as_of",
        )
        self.assertEqual("2024-01-01", period["as_of"])

    def test_group_scope_header_splits_consolidated_and_company_columns(self):
        table = TableGrid(
            id="NOTE",
            page=1,
            title="保险合同资产及负债",
            statement_type="附注",
            evidence=[{}],
            columns=[
                TableGridColumn(index=0, x_center=140),
                TableGridColumn(index=1, x_center=340),
                TableGridColumn(index=2, x_center=500),
                TableGridColumn(index=3, x_center=700),
                TableGridColumn(index=4, x_center=860),
            ],
        )
        line = GridLine(
            index=0,
            text="附注 本集团 本公司",
            tokens=[
                {"text": "附注", "bbox": [125, 60, 155, 76]},
                {"text": "本集团", "bbox": [280, 60, 560, 76]},
                {"text": "本公司", "bbox": [620, 60, 900, 76]},
            ],
        )

        table = bind_header(
            table,
            [line],
            {"title_terms": {}},
        )

        self.assertEqual(
            ["合并", "合并", "母公司", "母公司"],
            [column.scope for column in table.columns[1:]],
        )

    def test_shared_scope_header_preserves_both_applicable_scopes(self):
        table = TableGrid(
            id="NOTE",
            page=1,
            title="保险服务收入",
            statement_type="附注",
            evidence=[{}],
            columns=[
                TableGridColumn(index=0, x_center=360),
                TableGridColumn(index=1, x_center=620),
            ],
        )
        line = GridLine(
            index=0,
            text="本集团及本公司 2025年度 2024年度",
            tokens=[
                {"text": "本集团及本公司", "bbox": [300, 60, 680, 76]},
                {"text": "2025年度", "bbox": [300, 82, 420, 98]},
                {"text": "2024年度", "bbox": [560, 82, 680, 98]},
            ],
        )

        table = bind_header(
            table,
            [line],
            {"title_terms": {}},
        )

        self.assertEqual(["合并", "母公司"], table.evidence[0]["applicable_scopes"])
        self.assertEqual(
            [SHARED_SCOPE, SHARED_SCOPE],
            [column.scope for column in table.columns],
        )

    def test_missing_year_digits_use_exact_context_date_sequence(self):
        table = TableGrid(
            id="MAIN",
            page=63,
            title="合并资产负债表",
            statement_type="资产负债表",
            evidence=[{}],
            columns=[
                TableGridColumn(index=0, x_center=160),
                TableGridColumn(index=1, x_center=360),
                TableGridColumn(index=2, x_center=560),
                TableGridColumn(index=3, x_center=760),
            ],
        )
        line = GridLine(
            index=0,
            text="附注 年12月31日 年12月31日 年1月1日",
            tokens=[
                {"text": "附注", "bbox": [135, 60, 190, 76]},
                {"text": "年12月31日", "bbox": [300, 60, 420, 76]},
                {"text": "年12月31日", "bbox": [500, 60, 620, 76]},
                {"text": "年1月1日", "bbox": [700, 60, 810, 76]},
            ],
        )

        table = bind_header(
            table,
            [line],
            {"title_terms": {}},
            title="合并资产负债表",
            context_text=(
                "合并资产负债表 2025年12月31日 "
                "(除特别注明外，金额单位均为人民币元) "
                "附注 2025年12月31日 2024年12月31日 2024年1月1日"
            ),
        )

        self.assertEqual("note_reference", table.columns[0].role)
        self.assertEqual(
            ["2025-12-31", "2024-12-31", "2024-01-01"],
            [column.period.get("as_of") for column in table.columns[1:]],
        )
        self.assertEqual(
            "2024-01-01",
            _period_object(table.columns[3].period).as_of,
        )

    def test_context_dates_bind_primary_columns_not_low_support_fragments(self):
        table = TableGrid(
            id="MAIN",
            page=63,
            title="合并资产负债表",
            statement_type="资产负债表",
            evidence=[{}],
            columns=[
                TableGridColumn(index=0, x_center=140, support=20),
                TableGridColumn(index=1, x_center=340, support=18),
                TableGridColumn(index=2, x_center=360, support=3),
                TableGridColumn(index=3, x_center=560, support=18),
                TableGridColumn(index=4, x_center=580, support=3),
                TableGridColumn(index=5, x_center=760, support=18),
            ],
        )
        line = GridLine(
            index=0,
            text="附注 年12月31日 年12月31日 年1月1日",
            tokens=[
                {"text": "附注", "bbox": [120, 60, 160, 76]},
                {"text": "年12月31日", "bbox": [300, 60, 390, 76]},
                {"text": "年12月31日", "bbox": [520, 60, 610, 76]},
                {"text": "年1月1日", "bbox": [720, 60, 810, 76]},
            ],
        )

        table = bind_header(
            table,
            [line],
            {"title_terms": {}},
            title="合并资产负债表",
            context_text=(
                "合并资产负债表 2025年12月31日 "
                "附注 2025年12月31日 2024年12月31日 2024年1月1日"
            ),
        )

        self.assertEqual("note_reference", table.columns[0].role)
        self.assertEqual(
            ["2025-12-31", "2024-12-31", "2024-01-01"],
            [
                table.columns[index].period.get("as_of")
                for index in (1, 3, 5)
            ],
        )
        self.assertFalse(table.columns[2].period.get("as_of"))
        self.assertFalse(table.columns[4].period.get("as_of"))

    def test_bound_header_preserves_header_path_and_column_groups(self):
        table = TableGrid(
            id="NOTE",
            page=1,
            statement_type="附注",
            evidence=[{}],
            columns=[
                TableGridColumn(index=0, x_center=480),
                TableGridColumn(index=1, x_center=630),
                TableGridColumn(index=2, x_center=780),
            ],
        )
        line = _header_line(
            "2024年度 2023年度 计入2024年度非经常性损益的金额",
            ("2024年度", [430, 80, 530, 96]),
            ("2023年度", [580, 80, 680, 96]),
            ("计入2024年度非经常性损益的金额", [700, 80, 860, 96]),
        )
        context_line = GridLine(
            index=1,
            text="非经常性损益的金额",
            tokens=[{
                "text": "非经常性损益的金额",
                "bbox": [580, 100, 860, 116],
            }],
        )

        bound = bind_header(table, [line, context_line], {"title_terms": {}})

        self.assertEqual(["2024年度"], bound.columns[0].header_path)
        self.assertEqual("2024", bound.columns[0].period["year"])
        self.assertEqual(
            ["2023年度", "非经常性损益的金额"],
            bound.columns[1].header_path,
        )
        self.assertEqual("2023", bound.columns[1].period["year"])
        self.assertIn("非经常性损益", bound.columns[1].column_group)
        self.assertEqual(1, bound.columns[2].parent_column)
        self.assertNotIn("year", bound.columns[2].period)
        self.assertEqual("attribution", bound.columns[2].role)

    def test_fallback_period_prefers_explicit_header_over_stale_geometry(self):
        table = TableGrid(
            id="NOTE",
            page=1,
            columns=[
                TableGridColumn(
                    index=0,
                    header_path=["2024年度"],
                    header_texts=["2024年度"],
                    period={"year": "2024", "kind": "flow"},
                ),
                TableGridColumn(
                    index=1,
                    header_path=["计入2024年度非经常性损益的金额"],
                    header_texts=["计入2024年度非经常性损益的金额"],
                    period={"year": "2024", "kind": "flow"},
                    role="attribution",
                ),
                TableGridColumn(
                    index=2,
                    header_path=["2023年度", "非经常性损益的金额"],
                    header_texts=["2023年度", "非经常性损益的金额"],
                    period={"year": "2024", "kind": "flow"},
                ),
            ],
        )

        first, first_basis = _fallback_period(
            table,
            SimpleNamespace(column=0, label="合计", period={}),
            default_year="2024",
            period_kind="flow",
        )
        attribution, attribution_basis = _fallback_period(
            table,
            SimpleNamespace(column=1, label="合计", period={}),
            default_year="2024",
            period_kind="flow",
        )
        third, third_basis = _fallback_period(
            table,
            SimpleNamespace(column=2, label="合计", period={}),
            default_year="2024",
            period_kind="flow",
        )

        self.assertEqual("2024", first["year"])
        self.assertEqual("column_header", first_basis)
        self.assertEqual({}, attribution)
        self.assertEqual("attribution_column_unbound", attribution_basis)
        self.assertEqual("2023", third["year"])
        self.assertEqual("column_header", third_basis)

    def test_docx_multilevel_headers_do_not_bind_attribution_year(self):
        pages = [
            DocumentPage(
                page_number=None,
                node_type="paragraph",
                text="2025年度财务报表附注\n1.营业外收入",
                method="python-docx",
            ),
            DocumentPage(
                page_number=None,
                node_type="table_row",
                table_index=0,
                row_index=0,
                cells=[
                    "项目",
                    "2024年度",
                    "2023年度",
                    "计入2024年度非经常性损益的金额",
                ],
                method="python-docx",
            ),
            DocumentPage(
                page_number=None,
                node_type="table_row",
                table_index=0,
                row_index=1,
                cells=["合计", "35", "94", "35"],
                method="python-docx",
            ),
            DocumentPage(
                page_number=None,
                node_type="table_row",
                table_index=0,
                row_index=2,
                cells=["其他", "29", "79", "29"],
                method="python-docx",
            ),
        ]

        tables, _ = build_docx_table_grids(pages)

        self.assertEqual(1, len(tables))
        columns = tables[0].columns
        self.assertEqual(["2024", "2023", None], [
            column.period.get("year") for column in columns
        ])
        self.assertEqual("attribution", columns[2].role)
        self.assertEqual(
            "计入2024年度非经常性损益的金额",
            columns[2].header_path[-1],
        )

    def test_column_hierarchy_roundtrips(self):
        column = TableGridColumn(
            index=1,
            header_texts=["2024年度"],
            header_path=["金额", "2024年度"],
            column_group="金额",
            parent_column=0,
            period={"year": "2024", "kind": "flow"},
        )

        restored = TableGridColumn.from_dict(column.to_dict())

        self.assertEqual(column.header_path, restored.header_path)
        self.assertEqual("金额", restored.column_group)
        self.assertEqual(0, restored.parent_column)


if __name__ == "__main__":
    unittest.main()
