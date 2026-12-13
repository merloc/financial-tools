import io
import unittest
from pathlib import Path

from openpyxl import load_workbook

from application.export_service import ExportService
from audit_core.contracts.results import CheckResult, UnifiedResultEnvelope


def check(key, level, number_title):
    return CheckResult(
        key=key, kind="numeric_reconciliation", source_id="s",
        source_name="sample.pdf", category=f"{level}类别",
        title=number_title, conclusion="一致", display_id=key,
        formula="甲=乙", calculated="1", disclosed="1", difference="0",
        evidence=[{"table": "T1", "label": number_title, "period": "2025",
                   "value": "1", "page": 1, "text": number_title,
                   "method": "pdf-text", "confidence": 0.9}],
        check_level=level, check_domain="data_verification",
    )


def achieve_task():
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


def legacy_task():
    envelope = UnifiedResultEnvelope(
        source={"id": "s", "name": "sample.pdf"},
        checks=[check("n1", "", "数字甲")],
        metadata={"execution_profile": "legacy"},
    )
    return {
        "id": "task", "files": [{
            "id": "s", "name": "sample.pdf", "status": "done",
            "result_envelope": envelope.to_dict(),
        }],
    }


def export_bytes():
    service = ExportService(
        root=Path("."), template=Path("."), current_version="v1",
        now=lambda: "2026-01-01T00:00:00+08:00", rules=[],
    )
    return service.export_xlsx(achieve_task(), "all", {})


def legacy_export_bytes():
    service = ExportService(
        root=Path("."), template=Path("."), current_version="v1",
        now=lambda: "2026-01-01T00:00:00+08:00", rules=[],
    )
    return service.export_xlsx(legacy_task(), "all", {})


class VerificationExportTests(unittest.TestCase):
    def test_workbook_uses_level_sheets(self):
        wb = load_workbook(io.BytesIO(export_bytes()))
        for name in ("L1-主表内部核对", "L2-主表附注核对", "L3-附注内部核对"):
            self.assertIn(name, wb.sheetnames)
        self.assertNotIn("合理性分析", wb.sheetnames)
        self.assertNotIn("数字核对", wb.sheetnames)

    def test_level_sheets_number_from_one(self):
        wb = load_workbook(io.BytesIO(export_bytes()))
        expected = {
            "L1-主表内部核对": [1, 2],
            "L2-主表附注核对": [1, 2, 3],
            "L3-附注内部核对": [1],
        }
        for name, numbers in expected.items():
            ws = wb[name]
            self.assertEqual("编号", ws.cell(row=1, column=1).value)
            actual = [int(ws.cell(row=row, column=1).value)
                      for row in range(2, ws.max_row + 1)]
            self.assertEqual(numbers, actual)

    def test_legacy_export_stays_on_legacy_sheets(self):
        wb = load_workbook(io.BytesIO(legacy_export_bytes()))
        self.assertIn("数字核对", wb.sheetnames)
        self.assertIn("合理性分析", wb.sheetnames)
        self.assertNotIn("L1-主表内部核对", wb.sheetnames)


if __name__ == "__main__":
    unittest.main()
