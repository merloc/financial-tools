import json
import tempfile
import unittest
from pathlib import Path

from application.iteration_service import index_sources, write_reports


def _task(directory: Path, *, name: str, checks: int) -> Path:
    tasks = directory / "work" / "tasks"
    tasks.mkdir(parents=True)
    payload = {
        "id": "task",
        "files": [{
            "id": "source",
            "name": name,
            "sha256": "a" * 64,
            "status": "done",
            "result_envelope": {
                "source": {"id": "source", "name": name, "sha256": "a" * 64},
                "facts": [],
                "checks": [],
                "coverage": {},
                "diagnostics": {"organizer": {"check_count": checks}},
            },
            "diagnostics": {},
        }],
    }
    path = tasks / "task.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class P4RegressionToolTests(unittest.TestCase):
    def test_acceptance_config_has_hashes_thresholds_and_negative_cases(self):
        config = json.loads(
            (Path(__file__).resolve().parents[1] / "config" /
             "reconciliation_acceptance.json").read_text(encoding="utf-8")
        )
        self.assertEqual(1, config["schema_version"])
        self.assertEqual(6, len(config["golden_files"]))
        self.assertEqual(
            len(config["golden_files"]),
            len({item["sha256"] for item in config["golden_files"]}),
        )
        self.assertEqual(0.0, config["thresholds"]["note_false_link_rate"])
        self.assertTrue(config["negative_cases"])

    def test_later_task_root_overrides_duplicate_source_and_writes_reports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first"
            second = root / "second"
            output = root / "reports"
            _task(first, name="same.pdf", checks=1)
            _task(second, name="same.pdf", checks=2)

            index = index_sources([first, second])
            summary = write_reports(index, output)

            self.assertEqual(1, len(index))
            self.assertEqual(1, summary["files"])
            self.assertTrue((output / "extraction_quality.csv").is_file())
            self.assertTrue((output / "reconciliation_quality.csv").is_file())
            self.assertTrue((output / "negative_cases.csv").is_file())
            self.assertTrue((output / "reconciliation_compare.md").is_file())

    def test_regression_cli_only_imports_iteration_api(self):
        source = (
            Path(__file__).resolve().parents[1] / "tools" / "organizer_regression.py"
        ).read_text(encoding="utf-8")
        self.assertIn("from application.iteration_api import", source)
        for forbidden in (
            "audit_core", "application.evaluation_metrics", "DataOrganizerProducer",
            "FactCollection", "iteration_service",
        ):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
