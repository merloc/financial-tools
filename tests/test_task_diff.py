import unittest

from audit_core.task_diff import compare_tasks


class TaskDiffTests(unittest.TestCase):
    def test_reconciliation_review_is_separate_from_parse_resolution(self):
        main = {"table": "损益表", "label": "所得税费用"}
        source = {"name": "report.pdf", "sha256": "hash"}
        old = {"id": "old", "files": [{**source, "results": [{
            "id": "NOTE-LINK-8-0-合并-2024-1-tax", "scope": "合并 2024", "status": "待人工复核",
            "resolution_status": "CONFIRMED", "reconciliation_status": "SIGN_CONVENTION_DIFFERENCE",
            "evidence": [main]}]}]}
        new = {"id": "new", "files": [{**source, "results": [{
            "id": "NOTE-LINK-8-0-合并-2024-1-tax", "scope": "合并 2024", "status": "待人工复核",
            "resolution_status": "CONFIRMED", "reconciliation_status": "SIGN_CONVENTION_DIFFERENCE",
            "evidence": [main]}]}]}
        report = compare_tasks(old, new)
        self.assertEqual(1, report["summary"]["reconciliation_review"])
        self.assertEqual(0, report["summary"]["still_pending"])

    def test_pending_two_periods_maps_to_two_confirmed_results(self):
        source = {"name": "report.pdf", "sha256": "hash"}
        old = {"id": "old", "files": [{**source, "results": [{
            "id": "NOTE-PENDING-8-0-合并-1-cash-2024,2023", "scope": "合并 2024/2023",
            "periods": ["2024", "2023"], "note_reference": "8", "status": "待人工复核",
            "resolution_status": "UNRESOLVED", "reason_code": "NOT_FOUND_NOTE",
            "evidence": [{"table": "资产负债表", "label": "货币资金"}]}]}]}
        links = [{"id": f"NOTE-LINK-8-0-合并-{year}-1-cash", "scope": f"合并 {year}",
                  "note_reference": "附注8", "status": "一致", "resolution_status": "CONFIRMED",
                  "evidence": [{"table": "资产负债表", "label": "货币资金"}]}
                 for year in ("2024", "2023")]
        new = {"id": "new", "files": [{**source, "results": links}]}
        report = compare_tasks(old, new)
        self.assertEqual(2, len(report["resolved"]))
        self.assertFalse(report["added"] or report["changed"] or report["ambiguous"])
        self.assertEqual("NOT_EVALUATED", report["validation_gaps"][0]["status"])
        self.assertEqual(2, report["summary"]["resolved"])

    def test_duplicate_semantic_keys_remain_ambiguous(self):
        result = {"id": "one", "status": "一致", "scope": "2024", "description": "cash", "evidence": []}
        source = {"name": "report.pdf", "sha256": "hash", "results": [result]}
        report = compare_tasks({"id": "old", "files": [source]},
                               {"id": "new", "files": [{**source, "results": [result, {**result, "id": "two"}]}]})
        self.assertEqual(1, len(report["ambiguous"]))


if __name__ == "__main__":
    unittest.main()
