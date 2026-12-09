import unittest

from audit_core.organizer.relation_ledger_builder import (
    apply_usage_gap_fields,
    build_gap_counts_by_kind,
    build_gap_domain_summary,
    build_table_relation_summary,
)


class RelationLedgerBuilderTests(unittest.TestCase):
    def test_gap_summaries_are_isolated_by_kind_and_preserve_global_total(self):
        gap_rows = [
            {
                "kind": "main_note_usage",
                "gap_reason": "NOTE_HEADING_MISSING",
                "gap_subreason": "heading_not_found",
            },
            {
                "kind": "main_note_correspondence",
                "gap_reason": "TARGET_FACT_NOT_FOUND",
                "gap_subreason": "no_total",
            },
            {
                "kind": "table_total_sum",
                "gap_reason": "FORMULA_NOT_DECLARED",
                "gap_subreason": "formula_not_declared",
            },
            {
                "kind": "note_internal_sum",
                "gap_reason": "INTERNAL_COMPONENT_MISSING",
                "gap_subreason": "component_missing",
            },
        ]

        reason_by_kind, subreason_by_kind = build_gap_counts_by_kind(gap_rows)
        domains = build_gap_domain_summary(gap_rows)
        summary = build_table_relation_summary(
            source_id="src",
            source_name="sample.pdf",
            family_count=0,
            main_tables=[],
            table_total_checks=[],
            usage=[],
            main_note_checks=[],
            note_internal=[],
            gap_rows=gap_rows,
        )

        self.assertEqual({
            "main_note_correspondence": {"TARGET_FACT_NOT_FOUND": 1},
            "main_note_usage": {"NOTE_HEADING_MISSING": 1},
            "note_internal_sum": {"INTERNAL_COMPONENT_MISSING": 1},
            "table_total_sum": {"FORMULA_NOT_DECLARED": 1},
        }, reason_by_kind)
        self.assertEqual({
            "main_note_correspondence": {"no_total": 1},
            "main_note_usage": {"heading_not_found": 1},
            "note_internal_sum": {"component_missing": 1},
            "table_total_sum": {"formula_not_declared": 1},
        }, subreason_by_kind)
        self.assertEqual(2, domains["main_note_relation"]["count"])
        self.assertEqual(2, domains["internal_check"]["count"])
        self.assertEqual(
            {"TARGET_FACT_NOT_FOUND": 1, "NOTE_HEADING_MISSING": 1},
            domains["main_note_relation"]["reason_counts"],
        )
        self.assertNotIn(
            "INTERNAL_COMPONENT_MISSING",
            domains["main_note_relation"]["reason_counts"],
        )
        self.assertEqual(sum(
            value["count"] for value in summary["relation_gap_domain_summary"].values()
        ), sum(sum(counts.values()) for counts in summary["relation_gap_counts_by_kind"].values()))
        self.assertEqual(4, sum(summary["not_verifiable_reason_counts"].values()))
        self.assertEqual(
            summary["not_verifiable_reason_counts"],
            {
                "NOTE_HEADING_MISSING": 1,
                "TARGET_FACT_NOT_FOUND": 1,
                "FORMULA_NOT_DECLARED": 1,
                "INTERNAL_COMPONENT_MISSING": 1,
            },
        )

    def test_usage_compatibility_projection_is_centralized(self):
        gap = {"reason": "NOTE_TABLE_NOT_RECOVERED"}
        usage = {
            "gap_reason": "NOTE_HEADING_MISSING",
            "gap_subreason": "heading_not_found",
            "gap_detail_reasons": ["note_heading_missing"],
            "legacy_gap_reason": "NOTE_TABLE_NOT_RECOVERED",
            "path_need_id": "path-1",
            "fact_need_id": "fact-1",
        }

        projected = apply_usage_gap_fields(gap, usage)

        self.assertEqual("NOTE_TABLE_NOT_RECOVERED", projected["legacy_reason"])
        self.assertEqual("NOTE_HEADING_MISSING", projected["reason"])
        self.assertEqual("heading_not_found", projected["subreason"])
        self.assertEqual(["note_heading_missing"], projected["detail_reasons"])
        self.assertEqual("NOTE_TABLE_NOT_RECOVERED", projected["legacy_gap_reason"])
        self.assertEqual("path-1", projected["path_need_id"])
        self.assertEqual("fact-1", projected["fact_need_id"])

    def test_unclassified_gap_falls_back_to_raw_reasons(self):
        reason_by_kind, _ = build_gap_counts_by_kind([{
            "kind": "main_note_usage",
            "reasons": ["note_total_missing", "note_heading_missing"],
        }])

        self.assertEqual(
            {"note_total_missing": 1, "note_heading_missing": 1},
            reason_by_kind["main_note_usage"],
        )


if __name__ == "__main__":
    unittest.main()
