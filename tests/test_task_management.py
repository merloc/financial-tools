import io
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from openpyxl import load_workbook
from docx import Document

import app
from application.diagnostic_service import diagnostic_log
from application.task_logging import task_log_summary
from audit_core.contracts.results import CheckResult, UnifiedResultEnvelope


class TaskManagementTests(unittest.TestCase):
    def test_web_task_logs_diagnostics_rerun_and_cleanup(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(app, "TASKS", Path(directory) / "tasks"), \
                patch.object(app, "FILES", Path(directory) / "files"):
            app.FILES.mkdir()
            document = Document()
            document.add_paragraph("Synthetic annual report 2025")
            path = app.FILES / "source.docx"
            document.save(path)
            source = {"id": "a" * 32, "name": "sample.docx", "stored": path.name,
                      "status": "queued", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            first = app._task_service().create([source], stage="extraction",
                                               terminology=app.TERMINOLOGY)
            app._run_processing(first["id"], app.TERMINOLOGY)
            saved = app.get_task(first["id"])
            self.assertEqual("complete", saved["status"])
            summary = task_log_summary(app.TASKS, first["id"])
            self.assertIn("events.jsonl", summary["files"])
            self.assertEqual(0, summary["error_count"])
            self.assertGreater(summary["peak_rss_bytes"], 0)
            quality = summary["quality_snapshots"][source["id"]]
            envelope = saved["files"][0]["result_envelope"]
            self.assertEqual(len(envelope["facts"]), quality["fact_count"])
            self.assertEqual(len(envelope["checks"]), quality["check_count"])
            self.assertEqual(saved["files"][0]["generic_extraction"]["counts"]["tables"],
                             quality["table_count"])
            events_text = (app.TASKS / first["id"] / "logs" / "events.jsonl").read_text()
            self.assertIn("analysis.summary", events_text)
            self.assertIn("extraction.facts_summarized", events_text)
            self.assertNotIn("extraction.page_sample", events_text)
            self.assertNotIn("Synthetic annual report", events_text)
            text = diagnostic_log(saved, current_version=app.APP_VERSION,
                                  generated_at=app.now(), tasks_dir=app.TASKS)
            self.assertIn("task_logs", text)
            self.assertNotIn("Synthetic annual report", text)
            app.set_task_closed(first["id"], True)
            self.assertTrue((app.TASKS / first["id"] / "logs" / "events.jsonl").is_file())
            rerun = app._task_service().create_rerun(saved, stage="extraction")
            app._run_processing(rerun["id"], app.TERMINOLOGY)
            self.assertNotEqual(first["id"], rerun["id"])
            self.assertTrue((app.TASKS / rerun["id"] / "logs" / "events.jsonl").is_file())
            reloaded = app._task_service().list_summaries()
            self.assertEqual(2, len(reloaded))
            deleted = app.delete_tasks([first["id"]])
            self.assertEqual([first["id"]], deleted["deleted"])
            self.assertFalse((app.TASKS / first["id"]).exists())
            self.assertTrue((app.TASKS / rerun["id"]).exists())

    def test_failed_web_task_keeps_error_stack_and_diagnostic_fallback(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(app, "TASKS", Path(directory) / "tasks"):
            task_id = "f" * 32
            app.save_task({"id": task_id, "status": "processing", "files": [
                {"id": "source", "name": "bad.pdf", "stored": "bad.pdf", "status": "queued"}]})
            with patch.object(app, "_processing_service", side_effect=RuntimeError("startup failed")):
                app._run_processing(task_id, app.TERMINOLOGY)
            saved = app.get_task(task_id)
            self.assertEqual("partial", saved["status"])
            summary = task_log_summary(app.TASKS, task_id)
            self.assertEqual(1, summary["error_count"])
            self.assertEqual({"RuntimeError": 1}, summary["error_types"])
            errors = (app.TASKS / task_id / "logs" / "errors.jsonl").read_text()
            self.assertIn("startup failed", errors)
            self.assertIn("task_runner.py", errors)
            self.assertIn("bad.pdf", diagnostic_log(saved, current_version=app.APP_VERSION,
                                                      generated_at=app.now(), tasks_dir=app.TASKS))
            (app.TASKS / task_id / "logs" / "events.jsonl").unlink()
            fallback = task_log_summary(app.TASKS, task_id)
            self.assertEqual(0, fallback["error_count"])
            self.assertIn("bad.pdf", diagnostic_log(saved, current_version=app.APP_VERSION,
                                                      generated_at=app.now(), tasks_dir=app.TASKS))

    def test_diagnostics_http_download_includes_log_index(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(app, "TASKS", Path(directory) / "tasks"):
            task_id = "e" * 32
            app.save_task({"id": task_id, "status": "processing", "files": [
                {"id": "source", "name": "bad.pdf", "stored": "bad.pdf", "status": "queued"}]})
            with patch.object(app, "_processing_service", side_effect=RuntimeError("startup failed")):
                app._run_processing(task_id, app.TERMINOLOGY)
            server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/tasks/"
                             f"{task_id}/diagnostics") as response:
                    body = response.read().decode("utf-8")
                    self.assertTrue(response.headers["Content-Type"].startswith("text/plain"))
                self.assertIn("events.jsonl", body)
                self.assertIn("RuntimeError", body)
                self.assertIn("bad.pdf", body)
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)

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
