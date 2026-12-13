import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFICATION = ROOT / "audit_core" / "organizer" / "verification"
PRODUCERS = VERIFICATION / "producers"

COMPANY_LITERALS = ("人保", "平安", "中国人寿", "新华保险")
PATH_LITERALS = ("C:\\", "/Users/", "/home/", ".pdf")
YEAR_COMPARISON = re.compile(
    r"\b(?:year|年份)\s*(?:==|!=|in)\s*[\(\[\"']?\s*(?:19|20)\d{2}"
)
PAGE_COMPARISON = re.compile(r"\bpage\s*(?:==|!=)\s*\d")
REL_MOV_IMPORTS = (
    "evaluate_relations", "evaluate_movements", "rules.executor",
    "from ..relations", "from ..rules import RuleExecutor",
)


def python_files(directory):
    return sorted(directory.glob("*.py"))


class GenericGuardTests(unittest.TestCase):
    def test_verification_has_no_dataset_literals(self):
        for path in python_files(VERIFICATION):
            source = path.read_text(encoding="utf-8")
            for literal in COMPANY_LITERALS + PATH_LITERALS:
                self.assertNotIn(literal, source, f"{path.name}: {literal}")
            self.assertIsNone(YEAR_COMPARISON.search(source), path.name)
            self.assertIsNone(PAGE_COMPARISON.search(source), path.name)

    def test_producers_do_not_import_relation_or_movement_evaluators(self):
        for path in python_files(PRODUCERS):
            source = path.read_text(encoding="utf-8")
            for marker in REL_MOV_IMPORTS:
                self.assertNotIn(marker, source, f"{path.name}: {marker}")

    def test_pipeline_run_has_no_profile_branch(self):
        source = (ROOT / "audit_core" / "organizer" / "pipeline.py").read_text(
            encoding="utf-8"
        )
        self.assertNotRegex(source, r"if\s+[^\n]*achieve")

    def test_query_service_reads_level_instead_of_inferring_it(self):
        source = (ROOT / "application" / "query_service.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("check.check_level", source)
        for field in ("kind", "category", "title"):
            self.assertNotRegex(
                source,
                rf"check_level\s*=\s*[^\n]*\b{field}\b",
            )


if __name__ == "__main__":
    unittest.main()
