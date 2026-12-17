import json
import tempfile
import unittest
from pathlib import Path

from tools.summarize_all23_regression import render


def _write_run(
    root: Path,
    *,
    ocr_enabled: bool,
    runtime_installed: bool,
) -> Path:
    run_dir = root / "run"
    reports = run_dir / "reports"
    reports.mkdir(parents=True)
    manifest = {
        "execution_note": "分段串行执行",
        "run_parameters": {
            "execution": {"ocr_enabled": ocr_enabled},
        },
        "ocr_runtime": {
            "installed": runtime_installed,
            "version": "4.1.1" if runtime_installed else "not installed",
            "languages": ["chi_sim", "chi_tra", "eng"] if runtime_installed else [],
        },
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8",
    )
    (reports / "batch_summary.json").write_text(
        json.dumps({
            "report": {
                "run_id": "run-1",
                "status": "completed",
                "input_root": "年报",
                "duration_seconds": 12.5,
            },
        }),
        encoding="utf-8",
    )
    (reports / "file_results.json").write_text(
        json.dumps([
            {
                "relative_path": "pdf/a.pdf",
                "status": "done",
                "page_count": 10,
                "duration_seconds": 5.0,
                "metrics": {
                    "check_count": 4,
                    "ocr_pages": 5 if ocr_enabled else 0,
                    "ocr_attempted_pages": 7,
                    "ocr_accepted_pages": 4 if ocr_enabled else 0,
                    "ocr_numeric_gain": 12 if ocr_enabled else 0,
                    "unreadable_pages": 1,
                },
            },
            {
                "relative_path": "word/b.docx",
                "status": "failed",
                "page_count": 2,
                "duration_seconds": 1.0,
                "metrics": {},
            },
        ]),
        encoding="utf-8",
    )
    artifact = run_dir / "artifacts" / "source-a"
    artifact.mkdir(parents=True)
    (artifact / "r2_summary.json").write_text(
        json.dumps({
            "source_name": "a.pdf",
            "main_table_count": 1,
            "verified_main_table_count": 1,
            "total_fact_count": 3,
            "state_domains": {
                "main_table_total_checks": {
                    "candidate": 2,
                    "passed": 1,
                    "failed": 0,
                    "not_verifiable": 1,
                    "candidate_ambiguous": 0,
                },
            },
        }),
        encoding="utf-8",
    )
    return run_dir


class All23RegressionReportTests(unittest.TestCase):
    def test_ocr_report_records_runtime_and_execution_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = _write_run(
                Path(directory),
                ocr_enabled=True,
                runtime_installed=True,
            )
            text = render(run_dir)

        self.assertIn("L1/L2/L3 OCR 回归统计", text)
        self.assertIn("启用 OCR（`ocr_enabled=true`；Tesseract 4.1.1", text)
        self.assertIn("- 执行说明：分段串行执行", text)
        self.assertIn("1/2 完成，1 未完成", text)
        self.assertIn(
            "| L1 主表内部 | 2 | 1 | 1 | 0 | 1 | 0 | 0 | 0 | 50.0% | 50.0% | 100.0% |",
            text,
        )
        self.assertIn("## 三、OCR 执行情况", text)
        self.assertIn("计划 OCR 7 页，实际 OCR 5 页，接受 4 个目标，新增数字 12 个", text)
        self.assertIn("OCR 接受目标", text)
        self.assertIn("同一页可能产生多个目标", text)
        self.assertIn("| pdf/a.pdf | done | 10 | 7 | 5 | 4 | 12 | 1 | 5.0 |", text)
        self.assertIn("| word/b.docx | failed |", text)

    def test_text_report_marks_ocr_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = _write_run(
                Path(directory),
                ocr_enabled=False,
                runtime_installed=False,
            )
            text = render(run_dir)

        self.assertIn("显式禁用 OCR（`ocr_enabled=false`）", text)
        self.assertIn("本次禁用 OCR；计划标记 7 页，实际 OCR 0 页", text)
        self.assertIn("不代表启用 OCR 后的业务结果", text)


if __name__ == "__main__":
    unittest.main()
