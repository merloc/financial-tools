import json
import tempfile
import threading
import unittest
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
from unittest.mock import patch

import app
from audit_core.semantics.terminology import TerminologyStore
from openpyxl import load_workbook


DEFAULT = Path(__file__).resolve().parents[1] / "config" / "terminology.default.json"


class TerminologyTests(unittest.TestCase):
    def test_first_run_seeds_user_config_and_respects_custom_edits(self):
        with tempfile.TemporaryDirectory() as folder:
            user_path = Path(folder) / "config" / "terminology.json"
            first = TerminologyStore.load(DEFAULT, user_path)
            self.assertEqual(1, first.version)
            data = json.loads(user_path.read_text(encoding="utf-8"))
            data["terms"][0]["aliases"].append("用户别名")
            user_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            second = TerminologyStore.load(DEFAULT, user_path)
            self.assertIn("用户别名", second.aliases_for("资产总计", "资产负债表"))
            self.assertIsNone(second.warning)

    def test_previous_vocabulary_is_upgraded_without_removing_user_edits(self):
        with tempfile.TemporaryDirectory() as folder:
            user_path = Path(folder) / "config" / "terminology.json"
            old = json.loads(DEFAULT.read_text(encoding="utf-8"))
            removed = old["terms"][-1]["id"]
            old["terms"] = old["terms"][:-1]
            old["terms"][0]["aliases"].append("用户保留别名")
            old["vocabulary_version"] = "2026.2"
            user_path.parent.mkdir(parents=True)
            user_path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
            store = TerminologyStore.load(DEFAULT, user_path)
            self.assertEqual("2026.4", store.vocabulary_version)
            self.assertIn("用户保留别名", store.aliases_for("资产总计", "资产负债表"))
            self.assertIn(removed, {term["id"] for term in store.entries})

    def test_invalid_or_incompatible_config_falls_back_without_overwriting(self):
        with tempfile.TemporaryDirectory() as folder:
            user_path = Path(folder) / "terminology.json"
            broken = '{"schema_version":99,"terms":[]}'
            user_path.write_text(broken, encoding="utf-8")
            store = TerminologyStore.load(DEFAULT, user_path)
            self.assertTrue(store.warning)
            self.assertTrue(store.aliases_for("资产总计", "资产负债表"))
            self.assertEqual(broken, user_path.read_text(encoding="utf-8"))

    def test_disabled_and_deleted_terms_are_not_used(self):
        data = json.loads(DEFAULT.read_text(encoding="utf-8"))
        data["terms"][0]["enabled"] = False
        data["terms"] = data["terms"][1:]
        store = TerminologyStore(TerminologyStore.validate(data), 1, "test")
        self.assertEqual((), store.aliases_for("资产总计", "资产负债表"))

    def test_rejects_duplicate_ids_unknown_statement_and_missing_fields(self):
        data = json.loads(DEFAULT.read_text(encoding="utf-8"))
        data["terms"].append(dict(data["terms"][0]))
        with self.assertRaisesRegex(ValueError, "重复"):
            TerminologyStore.validate(data)
        data = json.loads(DEFAULT.read_text(encoding="utf-8"))
        data["terms"][0]["statements"] = ["未知报表"]
        with self.assertRaisesRegex(ValueError, "未知报表"):
            TerminologyStore.validate(data)
        data["terms"][0].pop("enabled")
        with self.assertRaisesRegex(ValueError, "必填字段"):
            TerminologyStore.validate(data)

    def test_export_records_task_vocabulary_and_coverage_explanation(self):
        task = {
            "id": "task-id",
            "terminology_version": 1,
            "terminology_digest": "abc123",
            "warnings": ["configuration warning"],
            "files": [{"id": "file-id", "name": "sample.pdf", "status": "failed", "error": "unreadable", "results": [], "catalog": []}],
        }
        workbook = load_workbook(BytesIO(app.export(task, "full", {})), read_only=True, data_only=True)
        intro = list(workbook["使用说明"].values)
        coverage = list(workbook["覆盖边界"].values)
        self.assertIn(("术语配置版本", 1), intro)
        self.assertIn(("术语配置 SHA-256", "abc123"), intro)
        self.assertEqual("unreadable", coverage[1][4])

    def test_diagnostic_log_lists_generated_checks_without_source_text(self):
        task = {
            "id": "task-id",
            "created": "2026-11-22T10:00:00+08:00",
            "status": "complete",
            "terminology_version": 1,
            "terminology_digest": "abc123",
            "diagnostic_runtime": {"application_version": "1.0.7", "tesseract": {"chi_sim_available": False}},
            "files": [{
                "name": "annual.pdf",
                "status": "done",
                "company": "友邦保险",
                "year": "2025",
                "diagnostics": {"input": {"sha256": "filehash", "page_count": 1, "page_extraction": [{"page": 1, "method": "pdf-text", "text_characters": 120}]}},
                "catalog": [{"name": "资产负债表", "years": ["2025"], "scopes": ["合并"]}],
                "results": [{"id": "BS01-合并2025", "engine": "自动筛查", "category": "资产负债表", "scope": "合并 2025", "status": "一致", "confidence": 0.9, "evidence_count": 3, "evidence": [{"page": 1, "text": "客户年报敏感原文"}]}],
            }],
        }
        log = app.diagnostic_log(task)
        self.assertIn("BS01-合并2025", log)
        self.assertIn("chi_sim_available", log)
        self.assertNotIn("客户年报敏感原文", log)

    def test_diagnostic_download_endpoint_serves_task_log(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "TASKS", Path(folder)):
            task_id = "a" * 32
            app.save_task({
                "id": task_id,
                "created": "2026-11-22T10:00:00+08:00",
                "status": "complete",
                "files": [{"name": "annual.pdf", "status": "done", "results": [{"id": "BS01-合并2025", "evidence": []}]}],
            })
            server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/tasks/{task_id}/diagnostics") as response:
                    payload = response.read().decode("utf-8")
                    self.assertEqual("text/plain; charset=utf-8", response.headers["Content-Type"])
                    self.assertIn("BS01-合并2025", payload)
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
