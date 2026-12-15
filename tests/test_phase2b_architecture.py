import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote
from urllib.request import Request, urlopen

import app
from application.query_service import QueryService


def extraction_task(task_id="f" * 32):
    envelope = {
        "schema_version": 1,
        "source": {"id": "source", "name": "sample.pdf", "status": "done"},
        "catalog": [{"name": "资产负债表", "pages": [1], "periods": ["2024"],
                     "scopes": ["合并"], "currency": "人民币", "unit": "百万元"}],
        "facts": [],
        "checks": [],
        "coverage": {},
        "diagnostics": {},
        "reviews": [],
        "candidate_decisions": [],
        "metadata": {"producer": "data_organizer"},
    }
    return {
        "id": task_id,
        "created": "2026-11-28T12:00:00+08:00",
        "updated": "2026-11-28T12:01:00+08:00",
        "status": "complete",
        "stage": "extraction",
        "generated_version": app.APP_VERSION,
        "files": [{
            "id": "source",
            "name": "sample.pdf",
            "company": "测试发行人",
            "year": "2024",
            "status": "done",
            "pages": 1,
            "result_envelope": envelope,
            "review_decisions": [],
            "generic_tables": [{"id": "GT-1", "statement_type": "资产负债表"}],
            "generic_amount_cells": [{
                "table_id": "GT-1", "row": 2, "column": 0,
                "label": "货币资金", "raw_amount": "100", "value": "100",
                "page": 1, "period": {"year": "2024"}, "scope": "合并",
                "currency": "人民币", "unit": "百万元",
                "concept_id": "bs-cash", "concept_name": "货币资金",
                "method": "pdf-text", "confidence": 0.95,
                "status": "bound", "reasons": [],
            }],
            "quality_report": {"pages_read": 1},
            "candidate_regions": [],
            "navigation": {"targets": []},
        }],
    }


class Phase2BArchitectureTests(unittest.TestCase):
    def test_runtime_diagnostics_adapter_accepts_zero_arguments(self):
        service = app._processing_service()
        diagnostics = service.runtime_diagnostics_fn()
        self.assertEqual(app.APP_VERSION, diagnostics["application_version"])

    def test_background_startup_failure_marks_task_terminal(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(app, "TASKS", Path(directory)), \
                patch.object(app, "ACTIVE_TASKS", {"9" * 32}):
            task_id = "9" * 32
            app.save_task({
                "id": task_id,
                "created": "2026-11-30T10:00:00+08:00",
                "updated": "2026-11-30T10:00:00+08:00",
                "status": "processing",
                "files": [{
                    "id": "source", "name": "sample.pdf", "stored": "sample.pdf",
                    "status": "queued",
                    "progress": {"percent": 0, "stage": "queued", "label": "等待解析"},
                }],
            })
            with patch.object(app, "_processing_service", return_value=Mock(
                    process=Mock(side_effect=RuntimeError("startup failed")))):
                app._run_processing(task_id, object())
            saved = app.get_task(task_id)
            self.assertEqual("partial", saved["status"])
            self.assertEqual("failed", saved["files"][0]["status"])
            self.assertEqual(100, saved["files"][0]["progress"]["percent"])
            self.assertEqual("failed", saved["files"][0]["progress"]["stage"])
            self.assertNotIn(task_id, app.ACTIVE_TASKS)

    def test_app_is_http_composition_root_not_business_orchestration(self):
        source = (app.ROOT / "app.py").read_text(encoding="utf-8")
        for forbidden in (
            "def domain_objects", "def diagnostic_log",
            "def extraction_export", "def export(", "def analyze(", "def evaluate(",
            "def filtered(", "def source_money_defaults", "def generic_relation_result",
            "source[\"results\"]", "source[\"catalog\"]",
        ):
            self.assertNotIn(forbidden, source)
        for import_line in (
            "from application.bootstrap import assemble_web",
            "from application.diagnostic_service import",
            "from application.extraction_export_service import",
        ):
            self.assertIn(import_line, source)
        for constructor in ("TaskService(", "ProcessingService(", "QueryService(",
                            "ReviewService(", "ExtractionService(", "ExportService("):
            self.assertNotIn(constructor, source)

    def test_presentation_has_no_application_imports(self):
        for path in (app.ROOT / "presentation").rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("from application.", source, path)
            self.assertNotIn("import application.", source, path)

    def test_browser_modules_are_served_and_no_monkey_patch_files_exist(self):
        root = app.ROOT / "web"
        self.assertFalse((root / "app.js").exists())
        self.assertFalse((root / "app_ext.js").exists())
        self.assertFalse((root / "config_status.js").exists())
        main_source = (root / "main.js").read_text(encoding="utf-8")
        style_source = (root / "style.css").read_text(encoding="utf-8")
        self.assertIn("file-progress-fill", main_source)
        self.assertIn(".file-progress-fill", style_source)
        server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            for path in ("/main.js", "/task_store.js", "/renderers/result_table.js"):
                with urlopen(base + path) as response:
                    payload = response.read().decode("utf-8")
                self.assertIn("import", payload if path != "/main.js" else payload)
                self.assertTrue(response.headers.get_content_type().startswith("text/") or
                                response.headers.get_content_type() == "application/javascript")
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for module validation")
    def test_javascript_modules_pass_module_syntax_and_api_export_runtime_checks(self):
        root = app.ROOT / "web"
        modules = [
            *sorted(root.glob("*.js")),
            *sorted((root / "renderers").glob("*.js")),
        ]
        for path in modules:
            result = subprocess.run(
                ["node", "--input-type=module", "--check"],
                input=path.read_text(encoding="utf-8"),
                text=True,
                encoding="utf-8",
                capture_output=True,
                cwd=app.ROOT,
                timeout=10,
            )
            self.assertEqual(0, result.returncode, f"{path}: {result.stderr}")
        probe = subprocess.run(
            [
                "node", "--input-type=module", "-e",
                "import('./web/api_client.js').then(m => {"
                "if (typeof m.api !== 'function') process.exit(2);"
                "})",
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=app.ROOT,
            timeout=10,
        )
        self.assertEqual(0, probe.returncode, probe.stderr)

    def test_extraction_view_and_confirmation_use_independent_review_storage(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)):
            task = extraction_task()
            app.save_task(task)
            server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with urlopen(base + f"/api/tasks/{task['id']}/view/extractions") as response:
                    view = json.load(response)
                self.assertEqual(1, len(view["records"]))
                record = view["records"][0]
                self.assertEqual("货币资金", record["rawSubject"])
                self.assertEqual("资产负债表", record["statement"])
                self.assertEqual("source:GT-1-2-0", record["key"])
                request = Request(
                    base + f"/api/tasks/{task['id']}/extractions/{quote(record['id'], safe='')}/confirm",
                    data=json.dumps({
                        "decision": "confirmed",
                        "reviewer": "审核员",
                        "reason": "金额与原文一致",
                        "standard_concept": "货币资金",
                    }).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(request) as response:
                    saved = json.load(response)
                self.assertEqual("confirmed", saved["status"])
                persisted = app.get_task(task["id"])
                source = persisted["files"][0]
                self.assertEqual("confirmed", source["extraction_reviews"][0]["decision"])
                self.assertNotIn("results", source)
                self.assertNotIn("catalog", source)
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)

    def test_processing_source_without_envelope_returns_progress_view(self):
        task = {
            "id": "c" * 32, "status": "processing", "stage": "reconciliation",
            "created": "2026-11-30T16:40:00+08:00", "updated": "2026-11-30T16:40:01+08:00",
            "files": [{
                "id": "source", "name": "processing.pdf", "status": "processing",
                "progress": {"percent": 42, "stage": "document_extraction", "label": "解析 PDF 页 3/8"},
            }],
            "queue": {"state": "waiting", "position": 2},
        }
        view = QueryService(current_version=app.APP_VERSION).task_view(task)
        self.assertEqual("processing", view.sources[0].status)
        self.assertEqual(42, view.sources[0].progress["percent"])
        self.assertEqual(2, view.queue["position"])
        self.assertEqual(0, len(view.results))
        self.assertIn("尚未生成", view.sources[0].analysisWarning)

    def test_source_view_prefers_current_task_status_and_progress_over_stale_envelope(self):
        envelope = {
            "schema_version": 1,
            "source": {"id": "source", "name": "sample.pdf", "status": "processing"},
            "catalog": [], "facts": [], "checks": [], "coverage": {},
            "diagnostics": {}, "reviews": [], "candidate_decisions": [], "metadata": {},
        }
        task = {
            "id": "a" * 32, "status": "complete", "stage": "reconciliation",
            "created": "2026-11-30T10:00:00+08:00", "updated": "2026-11-30T10:01:00+08:00",
            "files": [{
                "id": "source", "name": "sample.pdf", "status": "done",
                "progress": {"percent": 100, "stage": "done", "label": "解析完成"},
                "result_envelope": envelope,
            }],
        }
        view = QueryService(current_version=app.APP_VERSION).task_view(task)
        self.assertEqual("done", view.sources[0].status)
        self.assertEqual(100, view.sources[0].progress["percent"])
        self.assertEqual("done", view.sources[0].progress["stage"])


if __name__ == "__main__":
    unittest.main()
