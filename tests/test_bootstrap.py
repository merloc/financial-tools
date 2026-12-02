import tempfile
import ast
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import app
from application import runtime_factory
from application.bootstrap import assemble_runtime, assemble_web
from application.processing_service import ProcessingService
from application.task_service import TaskService


class BootstrapTests(unittest.TestCase):
    def test_dependency_boundaries_have_no_allowlist(self):
        root = app.ROOT
        forbidden = {
            "audit_core": ("application", "presentation", "web", "observability.sinks"),
            "observability": ("application", "audit_core", "presentation", "web"),
            "presentation": ("application",),
        }
        for package, disallowed in forbidden.items():
            for path in (root / package).rglob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    names = []
                    if isinstance(node, ast.Import):
                        names = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.level == 0:
                        names = [node.module or ""]
                    for name in names:
                        self.assertFalse(any(name == blocked or name.startswith(blocked + ".")
                                             for blocked in disallowed), (path, name))

    def test_batch_compatibility_delegates_to_shared_bootstrap(self):
        with patch.object(runtime_factory, "assemble_runtime", return_value=object()) as assemble:
            value = runtime_factory.build_runtime(work_dir="work", ocr_enabled=False)
            self.assertIs(value, assemble.return_value)
            self.assertEqual("work", assemble.call_args.kwargs["work_dir"])

    def test_web_and_batch_use_shared_task_processing_assembly(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            web = assemble_web(
                root=app.ROOT, data_dir=root, files_dir=root / "files",
                tasks_dir=root / "tasks", template=app.TEMPLATE,
                version=app.APP_VERSION, terminology=app.TERMINOLOGY,
                terminology_overlay=root / "config" / "terminology.overrides.json",
                lock=threading.RLock(), extract_fn=app.extract,
                file_diagnostics_fn=app.file_diagnostics, metadata_fn=app.metadata,
                now_fn=app.now)
            batch = assemble_runtime(work_dir=root / "batch", root=app.ROOT,
                                     application_version=app.APP_VERSION, ocr_enabled=False)
            self.assertIsInstance(web.task, TaskService)
            self.assertIsInstance(batch.task_service, TaskService)
            self.assertIsInstance(web.processing, ProcessingService)
            self.assertIsInstance(batch.processing_service, ProcessingService)
            self.assertIs(web.processing.task_service, web.task)
            self.assertIs(batch.processing_service.task_service, batch.task_service)
            self.assertEqual(web.processing.application_version,
                             batch.processing_service.application_version)


if __name__ == "__main__":
    unittest.main()
