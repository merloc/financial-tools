import unittest

from application.query_service import QueryService
from audit_core.contracts.results import CheckResult, UnifiedResultEnvelope


def check(key, level, number_title):
    return CheckResult(
        key=key, kind="numeric_reconciliation", source_id="s",
        source_name="sample.pdf", category=f"{level}类别",
        title=number_title, conclusion="一致", display_id=key,
        check_level=level, check_domain="data_verification",
    )


def signal_task():
    envelope = UnifiedResultEnvelope(
        source={"id": "s", "name": "sample.pdf"},
        checks=[
            check("l1a", "L1", "L1 甲"), check("l1b", "L1", "L1 乙"),
            check("l2a", "L2", "L2 甲"), check("l2b", "L2", "L2 乙"),
            check("l2c", "L2", "L2 丙"), check("l3a", "L3", "L3 甲"),
        ],
        coverage={"verification": {"levels": {"L1": {}, "L2": {}, "L3": {}}}},
        metadata={"execution_profile": "achieve"},
    )
    return {
        "id": "task", "files": [{
            "id": "s", "name": "sample.pdf", "status": "done",
            "result_envelope": envelope.to_dict(),
        }],
    }


class VerificationViewTests(unittest.TestCase):
    def test_levels_number_from_one_independently(self):
        service = QueryService()
        view = service.task_view(signal_task())
        numbers = {item.key: item.number for item in view.results}
        self.assertEqual(1, numbers["l1a"])
        self.assertEqual(2, numbers["l1b"])
        self.assertEqual(1, numbers["l2a"])
        self.assertEqual(3, numbers["l2c"])
        self.assertEqual(1, numbers["l3a"])
        self.assertEqual("achieve", view.executionProfile)
        self.assertEqual(["L1", "L2", "L3"],
                         view.availableSections[0]["levels"])

    def test_level_filter_and_detail_numbers_match_list(self):
        service = QueryService()
        task = signal_task()
        listing = service.result_list(task, {"level": ["L2"]})
        self.assertEqual([1, 2, 3], [item.number for item in listing.items])
        for item in listing.items:
            detail = service.detail(task, item.key)
            self.assertEqual(item.number, detail.item.number)

    def test_filter_does_not_renumber(self):
        service = QueryService()
        task = signal_task()
        listing = service.result_list(task, {"level": ["L2"], "status": ["一致"]})
        self.assertEqual([1, 2, 3], [item.number for item in listing.items])

    def test_sort_does_not_renumber(self):
        service = QueryService()
        task = signal_task()
        default = {item.key: item.number
                   for item in service.result_list(task).items}
        sorted_listing = service.result_list(
            task, {"level": ["L2"], "sort": "title", "order": "desc"},
        )
        for item in sorted_listing.items:
            self.assertEqual(default[item.key], item.number)


if __name__ == "__main__":
    unittest.main()
