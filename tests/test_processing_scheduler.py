import tempfile
import threading
import time
import unittest
import json
from pathlib import Path
from types import SimpleNamespace

from application.processing_scheduler import (
    ProcessingScheduler,
    ResourceSnapshot,
    SchedulerConfig,
    load_scheduler_config,
)
from application.task_service import TaskService


def good_resource(_path):
    return ResourceSnapshot(
        available_memory_bytes=4 * 1024 * 1024 * 1024,
        total_memory_bytes=8 * 1024 * 1024 * 1024,
        cpu_load_per_cpu=0.1,
        tesseract_processes=0,
        sampled_at=time.monotonic(),
    )


class ProcessingSchedulerTests(unittest.TestCase):
    def test_repository_scheduler_config_is_conservative(self):
        config = load_scheduler_config(Path(__file__).resolve().parents[1])
        self.assertTrue(config.enabled)
        self.assertEqual(1, config.max_active_tasks)
        self.assertEqual(2, config.max_global_ocr_processes)

    def test_legacy_task_index_is_rebuilt_with_queue_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tasks = TaskService(root / "tasks", current_version="test")
            task = self.make_task(tasks, "legacy.pdf")
            index = root / "tasks" / ".task-index" / f"{task['id']}.json"
            legacy = json.loads(index.read_text(encoding="utf-8"))
            legacy.pop("queue", None)
            index.write_text(json.dumps(legacy), encoding="utf-8")
            summaries = tasks.list_summaries()
            self.assertEqual("waiting", summaries[0]["queue"]["state"])

    def make_task(self, tasks, name):
        return tasks.create(
            [{"id": name, "name": name, "stored": name, "status": "queued"}],
            stage="reconciliation",
            terminology=SimpleNamespace(schema_version=1),
            initial_status="queued",
        )

    def test_runs_one_task_at_a_time_and_preserves_fifo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tasks = TaskService(root / "tasks", current_version="test")
            first = self.make_task(tasks, "first.pdf")
            second = self.make_task(tasks, "second.pdf")
            third = self.make_task(tasks, "third.pdf")
            calls = []
            first_started = threading.Event()
            release_first = threading.Event()

            def run_item(task_id, _terminology):
                task = tasks.get(task_id)
                calls.append(task["files"][0]["name"])
                if len(calls) == 1:
                    first_started.set()
                    release_first.wait(2)
                task["status"] = "complete"
                for source in task["files"]:
                    source["status"] = "done"
                tasks.save(task)

            scheduler = ProcessingScheduler(
                task_service=tasks,
                tasks_dir=root / "tasks",
                run_item=run_item,
                terminology_loader=lambda: SimpleNamespace(),
                config=SchedulerConfig(
                    max_active_tasks=1,
                    max_waiting_tasks=10,
                    sample_interval_seconds=0.02,
                ),
                resource_sampler=good_resource,
                now_fn=lambda: "2026-12-14T12:00:00+08:00",
            )
            scheduler.submit(first["id"], SimpleNamespace())
            scheduler.submit(second["id"], SimpleNamespace())
            scheduler.submit(third["id"], SimpleNamespace())
            self.assertTrue(first_started.wait(1))
            self.assertEqual(["first.pdf"], calls)
            self.assertEqual("processing", tasks.get(first["id"])["status"])
            self.assertEqual("queued", tasks.get(second["id"])["status"])
            self.assertEqual(1, tasks.get(second["id"])["queue"]["position"])
            self.assertEqual(2, tasks.get(third["id"])["queue"]["position"])

            release_first.set()
            self.assertTrue(scheduler.wait_idle(3))
            scheduler.stop()
            self.assertEqual(["first.pdf", "second.pdf", "third.pdf"], calls)

    def test_memory_gate_keeps_task_queued_until_resources_recover(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tasks = TaskService(root / "tasks", current_version="test")
            task = self.make_task(tasks, "large.pdf")
            snapshots = [
                ResourceSnapshot(
                    available_memory_bytes=64 * 1024 * 1024,
                    total_memory_bytes=8 * 1024 * 1024 * 1024,
                    cpu_load_per_cpu=0.1,
                    tesseract_processes=0,
                    sampled_at=time.monotonic(),
                ),
                good_resource(root),
            ]
            calls = []
            scheduler = ProcessingScheduler(
                task_service=tasks,
                tasks_dir=root / "tasks",
                run_item=lambda task_id, terminology: calls.append(task_id),
                terminology_loader=lambda: SimpleNamespace(),
                config=SchedulerConfig(
                    max_active_tasks=1,
                    sample_interval_seconds=0.02,
                ),
                resource_sampler=lambda path: snapshots.pop(0)
                if len(snapshots) > 1 else snapshots[0],
                now_fn=lambda: "2026-12-14T12:00:00+08:00",
            )
            scheduler.submit(task["id"], SimpleNamespace())
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and calls == []:
                time.sleep(0.02)
            self.assertEqual([task["id"]], calls)
            scheduler.stop()

    def test_cancel_waiting_task_updates_queue_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tasks = TaskService(root / "tasks", current_version="test")
            first = self.make_task(tasks, "first.pdf")
            second = self.make_task(tasks, "second.pdf")
            third = self.make_task(tasks, "third.pdf")
            blocker = threading.Event()
            started = threading.Event()

            def run_item(task_id, _terminology):
                started.set()
                blocker.wait(2)

            scheduler = ProcessingScheduler(
                task_service=tasks,
                tasks_dir=root / "tasks",
                run_item=run_item,
                terminology_loader=lambda: SimpleNamespace(),
                config=SchedulerConfig(
                    max_active_tasks=1,
                    sample_interval_seconds=0.02,
                ),
                resource_sampler=good_resource,
            )
            scheduler.submit(first["id"], SimpleNamespace())
            scheduler.submit(second["id"], SimpleNamespace())
            scheduler.submit(third["id"], SimpleNamespace())
            self.assertTrue(started.wait(1))
            self.assertTrue(scheduler.cancel(second["id"]))
            self.assertEqual(1, tasks.get(third["id"])["queue"]["position"])
            blocker.set()
            scheduler.wait_idle(2)
            scheduler.stop()


if __name__ == "__main__":
    unittest.main()
