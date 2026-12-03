import json
import tempfile
import unittest
from pathlib import Path

from tools.organizer_regression import load_sources, write_reports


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
    def test_later_task_root_overrides_duplicate_source_and_writes_reports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first"
            second = root / "second"
            output = root / "reports"
            _task(first, name="same.pdf", checks=1)
            _task(second, name="same.pdf", checks=2)

            sources = load_sources([first, second])
            summary = write_reports(sources, output)

            self.assertEqual(1, len(sources))
            self.assertEqual(1, summary["files"])
            self.assertTrue((output / "extraction_quality.csv").is_file())
            self.assertTrue((output / "reconciliation_quality.csv").is_file())
            self.assertTrue((output / "negative_cases.csv").is_file())
            self.assertTrue((output / "reconciliation_compare.md").is_file())


if __name__ == "__main__":
    unittest.main()
