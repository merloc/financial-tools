"""Run a Web task with structured logging and terminal failure handling."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable

from application.task_logging import create_task_logging
from observability.contracts import LogLevel
from observability.resource import sample_resources


def run_task(*, task_id: str, terminology: Any, tasks_dir: Path, version: str,
             logging_factory: Any, processing_service: Callable,
             get_task: Callable, save_task: Callable,
             now: Callable[[], str], active_tasks: set[str] | None = None,
             lock: threading.RLock | None = None) -> None:
    logging = create_task_logging(tasks_dir, task_id, version, logging_factory)
    log = logging.session
    log.emit("run.started")
    log.flush()
    stop_sampling = threading.Event()

    def sample_loop() -> None:
        while not stop_sampling.is_set():
            log.emit("resource.sample", data={**sample_resources(tasks_dir), **log.status})
            log.flush()
            stop_sampling.wait(5)

    sampler = threading.Thread(target=sample_loop, daemon=True, name="task-resource-sampler")
    sampler.start()
    try:
        try:
            processing_service(terminology, log=log).process(task_id)
            task = get_task(task_id)
            log.emit("run.finished", data={"status": task.get("status", "")})
        except Exception as exc:
            log.error(exc, code="TASK_FAILED")
            log.flush()
            task = get_task(task_id)
            message = str(exc)[:500]
            for source in task.get("files", []):
                if source.get("status") in ("queued", "processing"):
                    source["status"] = "failed"
                    source["error"] = message
                    source.setdefault("diagnostics", {})["error"] = message
                    source["progress"] = {
                        "percent": 100, "stage": "failed", "label": "解析失败",
                        "updated": now(),
                    }
            task["status"] = "partial"
            task["updated"] = now()
            save_task(task)
            log.emit("run.finished", level=LogLevel.ERROR, data={"status": task["status"]})
    finally:
        stop_sampling.set()
        sampler.join(timeout=1)
        log.close()
        if active_tasks is not None and lock is not None:
            with lock:
                active_tasks.discard(task_id)
