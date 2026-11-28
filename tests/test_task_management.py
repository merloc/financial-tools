import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from openpyxl import load_workbook

import app


class TaskManagementTests(unittest.TestCase):
    def test_cleanup_deletes_only_completed_task_json(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)):
            done_id = "a" * 32
            busy_id = "b" * 32
            missing_id = "c" * 32
            app.save_task({"id": done_id, "status": "complete", "files": [{"status": "done", "review": {"decision": "一致"}}]})
            app.save_task({"id": busy_id, "status": "processing", "files": [{"status": "processing"}]})
            report = app.delete_tasks([done_id, busy_id, missing_id, "../outside"])
            self.assertEqual([done_id], report["deleted"])
            self.assertEqual({busy_id, missing_id}, {item["id"] for item in report["skipped"]})
            self.assertEqual(["../outside"], [item["id"] for item in report["failed"]])
            self.assertFalse((Path(directory) / (done_id + ".json")).exists())
            self.assertTrue((Path(directory) / (busy_id + ".json")).exists())

    def test_legacy_version_and_filtered_export_keep_original_number(self):
        self.assertEqual("未知", app.task_metadata({"created": "2024-01-01"})["generated_version"])
        results = [
            {"id": label, "source_id": "s", "source_name": "sample.pdf", "category": "测试", "scope": "合并 2024",
             "description": label, "formula": "", "calculated": "1", "disclosed": "1", "arithmetic_difference": "0",
             "status": status, "severity": "—", "evidence_count": 0, "evidence": [], "review": None,
             "engine": "自动筛查"}
            for label, status in (("one", "一致"), ("two", "不一致"))
        ]
        task = {"id": "task", "created": "2024-01-01", "files": [{"name": "sample.pdf", "status": "done", "results": results}]}
        query = {"status": ["不一致"], "section": ["reconciliation"]}
        book = load_workbook(io.BytesIO(app.EXPORT_SERVICE.export_xlsx(task, "filtered", query)))
        self.assertEqual(("sample.pdf", "two"), (book["数字核对"]["A2"].value, book["数字核对"]["B2"].value))

    def test_task_structure_and_cleanup_endpoints(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)):
            task_id = "d" * 32
            app.save_task({"id": task_id, "created": "2026-11-25", "updated": "2026-11-25",
                           "status": "complete", "files": [{"id": "source", "name": "report.pdf", "status": "done",
                           "results": [], "note_regions": [{"page": 2, "kind": "financial_notes"}],
                           "note_tree": [{"path": ["8"]}], "note_tables": [{"id": "table"}]}]})
            server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with urlopen(base + f"/api/tasks/{task_id}/note-tree") as response:
                    structure = json.load(response)
                self.assertEqual(["8"], structure["sources"][0]["nodes"][0]["path"])
                self.assertEqual("table", structure["sources"][0]["tables"][0]["id"])
                request = Request(base + "/api/tasks/cleanup", data=json.dumps({"ids": [task_id]}).encode(),
                                  headers={"Content-Type": "application/json"}, method="POST")
                with urlopen(request) as response:
                    self.assertEqual([task_id], json.load(response)["deleted"])
                self.assertFalse((Path(directory) / f"{task_id}.json").exists())
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
