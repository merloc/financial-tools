import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from openpyxl import load_workbook

import app
from audit_core.contracts.results import CheckResult, UnifiedResultEnvelope


class TaskManagementTests(unittest.TestCase):
    def test_cleanup_deletes_finished_and_orphaned_tasks_but_protects_active_tasks(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)), \
                patch.object(app, "ACTIVE_TASKS", {"b" * 32}):
            done_id = "a" * 32
            active_id = "b" * 32
            orphan_id = "d" * 32
            missing_id = "c" * 32
            app.save_task({"id": done_id, "status": "complete", "files": [{"status": "done"}]})
            app.save_task({"id": active_id, "status": "processing", "files": [{"status": "processing"}]})
            app.save_task({"id": orphan_id, "status": "processing", "files": [{"status": "processing"}]})
            report = app.delete_tasks([done_id, active_id, orphan_id, missing_id, "../outside"])
            self.assertEqual([done_id, orphan_id], report["deleted"])
            self.assertEqual({active_id, missing_id}, {item["id"] for item in report["skipped"]})
            self.assertEqual(["../outside"], [item["id"] for item in report["failed"]])
            self.assertFalse((Path(directory) / (done_id + ".json")).exists())
            self.assertFalse((Path(directory) / (orphan_id + ".json")).exists())
            self.assertTrue((Path(directory) / (active_id + ".json")).exists())

    def test_filtered_export_keeps_original_result_number(self):
        self.assertEqual("未知", app.task_metadata({"created": "2024-01-01"})["generated_version"])
        checks = [
            CheckResult(
                key=f"source:{label}", kind="numeric_reconciliation",
                source_id="source", source_name="sample.pdf", category="测试",
                scope="合并 2024", period="2024", title=label,
                conclusion=conclusion, display_id=label,
            )
            for label, conclusion in (("one", "一致"), ("two", "不一致"))
        ]
        envelope = UnifiedResultEnvelope(
            source={"id": "source", "name": "sample.pdf", "status": "done"},
            checks=checks,
        )
        task = {
            "id": "task", "created": "2024-01-01",
            "files": [{"name": "sample.pdf", "status": "done", "result_envelope": envelope.to_dict()}],
        }
        query = {"status": ["不一致"], "section": ["reconciliation"]}
        book = load_workbook(io.BytesIO(app.EXPORT_SERVICE.export_xlsx(task, "filtered", query)))
        self.assertEqual(("sample.pdf", "two"), (book["数字核对"]["A2"].value, book["数字核对"]["B2"].value))

    def test_removed_task_api_endpoints_and_cleanup(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)):
            task_id = "d" * 32
            envelope = UnifiedResultEnvelope(
                source={"id": "source", "name": "report.pdf", "status": "done"},
            )
            app.save_task({
                "id": task_id, "created": "2026-11-25", "updated": "2026-11-25",
                "status": "processing",
                "files": [{
                    "id": "source", "name": "report.pdf", "status": "processing",
                    "progress": {"percent": 7, "stage": "document_extraction", "label": "解析中"},
                }],
            })
            server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                for path in (
                    f"/api/tasks/{task_id}",
                    f"/api/tasks/{task_id}/note-tree",
                    f"/api/tasks/{task_id}/comparison",
                ):
                    with self.assertRaises(HTTPError) as error:
                        urlopen(base + path)
                    self.assertEqual(404, error.exception.code)
                request = Request(
                    base + "/api/tasks/cleanup",
                    data=json.dumps({"ids": [task_id]}).encode(),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with urlopen(request) as response:
                    self.assertEqual([task_id], json.load(response)["deleted"])
                self.assertFalse((Path(directory) / f"{task_id}.json").exists())
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
