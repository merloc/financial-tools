import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from audit_core.contracts.results import UnifiedResultEnvelope
from application.processing.coordinator import ProcessingCoordinator
from application.processing_service import ProcessingService
from application.task_service import TaskService


class ProcessingStageTests(unittest.TestCase):
    def test_stage_order_and_compatibility_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = root / "files"
            files.mkdir()
            (files / "source.pdf").write_bytes(b"stub")
            tasks = TaskService(root / "tasks", current_version="test")
            task = {"id": "a" * 32, "stage": "extraction", "status": "processing",
                    "files": [{"id": "source", "name": "source.pdf", "stored": "source.pdf",
                               "status": "queued"}]}
            tasks.save(task)
            service = ProcessingService(task_service=tasks, files_dir=files, root=root,
                                        data_dir=root, application_version="test",
                                        terminology=object(),
                                        runtime_diagnostics_fn=lambda: {})
            calls = []
            generic = Mock(facts=[], pending_items=[], diagnostics={})
            extracted = Mock(generic=generic)
            envelope = UnifiedResultEnvelope(source={"id": "source", "status": "done"})
            service.extraction_stage.run = Mock(side_effect=lambda *a, **k:
                                                (calls.append("extract"), extracted)[1])
            service.fact_stage.run = Mock(side_effect=lambda **k:
                                          (calls.append("assemble"), object())[1])
            service.analysis_stage.run = Mock(side_effect=lambda **k:
                                              (calls.append("analyze"), envelope)[1])
            original_persist = service.persistence.envelope

            def persist(source, result):
                calls.append("persist")
                original_persist(source, result)

            service.persistence.envelope = persist
            result = service.process(task["id"])
            self.assertEqual(["extract", "assemble", "analyze", "persist"], calls)
            self.assertEqual("complete", result["status"])
            self.assertEqual(result, tasks.get(task["id"]))

    def test_failed_stage_skips_later_stages_and_persists_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = root / "files"
            files.mkdir()
            (files / "source.pdf").write_bytes(b"stub")
            tasks = TaskService(root / "tasks", current_version="test")
            task = {"id": "b" * 32, "stage": "extraction", "status": "processing",
                    "files": [{"id": "source", "name": "source.pdf", "stored": "source.pdf",
                               "status": "queued"}]}
            tasks.save(task)
            service = ProcessingService(task_service=tasks, files_dir=files, root=root,
                                        data_dir=root, application_version="test",
                                        terminology=object(), runtime_diagnostics_fn=lambda: {})
            service.extraction_stage.run = Mock(side_effect=ValueError("extract failed"))
            service.fact_stage.run = Mock()
            service.analysis_stage.run = Mock()
            result = ProcessingCoordinator(service).run(task["id"])
            self.assertEqual("partial", result["status"])
            self.assertEqual("failed", result["files"][0]["status"])
            self.assertIn("extract failed", result["files"][0]["error"])
            service.fact_stage.run.assert_not_called()
            service.analysis_stage.run.assert_not_called()
            self.assertEqual(result, tasks.get(task["id"]))

    def test_empty_fact_warning_and_task_completion_are_saved_together(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = root / "files"
            files.mkdir()
            (files / "source.pdf").write_bytes(b"stub")
            tasks = TaskService(root / "tasks", current_version="test")
            task = {
                "id": "c" * 32, "stage": "reconciliation", "status": "processing",
                "files": [{
                    "id": "source", "name": "source.pdf", "stored": "source.pdf",
                    "status": "queued", "diagnostics": {"input": {}},
                }],
            }
            tasks.save(task)
            service = ProcessingService(
                task_service=tasks, files_dir=files, root=root,
                data_dir=root, application_version="test",
                terminology=object(), runtime_diagnostics_fn=lambda: {},
            )
            service._load_rules = Mock(return_value=(None, None))
            extracted = SimpleNamespace(
                pages=[], meta={},
                generic=SimpleNamespace(
                    facts=[], pending_items=[], diagnostics={},
                ),
            )
            service.extraction_stage.run = Mock(return_value=extracted)
            service.fact_stage.run = Mock(return_value=SimpleNamespace(
                facts=[], pending=[], diagnostics={"main_fact_count": 0},
            ))
            service.analysis_stage.run = Mock(return_value=UnifiedResultEnvelope(
                source={"id": "source", "name": "source.pdf", "status": "done"},
                diagnostics={"organizer": {}},
                coverage={"status": "FACTS_ONLY"},
            ))
            result = service.process(task["id"])
            source = result["files"][0]
            self.assertEqual("complete", result["status"])
            self.assertEqual("done", source["status"])
            self.assertEqual(100, source["progress"]["percent"])
            self.assertIn("未解析出可进入 FactBook 的金额事实", source["analysis_warning"])


if __name__ == "__main__":
    unittest.main()
