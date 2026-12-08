import unittest

from tools.build_r5_comparison import build_comparison


def _row(**metrics):
    return {
        "status": "done",
        "metrics": {
            name: {"value": value}
            for name, value in metrics.items()
        },
    }


class R5ComparisonTests(unittest.TestCase):
    def test_improvement_and_regression_are_classified_by_metrics(self):
        before = {
            "a.pdf": _row(
                fact_count=100, check_count=10, main_note_resolved_count=5,
                unique_note_need_unresolved_count=4,
                main_fact_note_link_gap_count=8,
            ),
            "b.pdf": _row(
                fact_count=100, check_count=20, main_note_resolved_count=5,
                unique_note_need_unresolved_count=4,
                main_fact_note_link_gap_count=8,
            ),
        }
        after = {
            "a.pdf": _row(
                fact_count=110, check_count=12, main_note_resolved_count=7,
                unique_note_need_unresolved_count=2,
                main_fact_note_link_gap_count=5,
            ),
            "b.pdf": _row(
                fact_count=100, check_count=19, main_note_resolved_count=4,
                unique_note_need_unresolved_count=5,
                main_fact_note_link_gap_count=9,
            ),
        }
        result = build_comparison(before, after)
        rows = {row["relative_path"]: row for row in result["files"]}
        self.assertEqual("improved", rows["a.pdf"]["conclusion"])
        self.assertEqual("regressed_checks", rows["b.pdf"]["conclusion"])
        self.assertEqual(1, result["totals"]["check_count"]["delta"])

    def test_missing_metric_is_reported_as_none(self):
        result = build_comparison(
            {"a.pdf": _row(fact_count=1)},
            {"a.pdf": _row(fact_count=2)},
        )
        row = result["files"][0]
        self.assertIsNone(row["metrics"]["main_note_resolved_count"]["before"])
        self.assertEqual(1, row["metrics"]["fact_count"]["delta"])

    def test_legacy_gap_metrics_are_derived_from_old_fields(self):
        legacy = _row(
            main_note_reference_count=10,
            main_note_resolved_count=6,
            main_note_missing_count=2,
            note_link_gap_count=7,
        )
        result = build_comparison({"a.pdf": legacy}, {"a.pdf": legacy})
        metrics = result["files"][0]["metrics"]
        self.assertEqual(2, metrics["main_note_ambiguous_count"]["before"])
        self.assertEqual(4, metrics["unique_note_need_unresolved_count"]["before"])
        self.assertEqual(7, metrics["main_fact_note_link_gap_count"]["before"])


if __name__ == "__main__":
    unittest.main()
