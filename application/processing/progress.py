"""Task progress persistence and matching stage events."""
from __future__ import annotations

from time import perf_counter
from typing import Any, Callable

from application.task_service import default_progress


class ProgressRecorder:
    def __init__(self, *, task: dict[str, Any], source: dict[str, Any],
                 save: Callable, now_fn: Callable, log: Any | None = None) -> None:
        self.task = task
        self.source = source
        self.save = save
        self.now_fn = now_fn
        self.log = log
        self.last_saved = perf_counter()
        self.last_percent = 3
        self.last_seen_percent = 3
        self.stage = "preparing"
        self.stage_started = self.last_saved
        if log is not None:
            log.emit("processing.file_started")
            log.child(stage=self.stage).emit("stage.started")

    def update(self, percent: int, stage: str, label: str, *, force: bool = False,
               substage: str = "", completed: int | None = None,
               total: int | None = None, persist: bool = True) -> None:
        percent = max(0, min(100, int(percent)))
        percent = max(self.last_seen_percent, percent)
        self.last_seen_percent = percent
        current = perf_counter()
        if self.log is not None and stage != self.stage:
            self.log.child(stage=self.stage).emit(
                "stage.finished", data={"status": "failed" if stage == "failed" else "completed"},
                duration_seconds=current - self.stage_started)
            if stage not in {"done", "failed"}:
                self.log.child(stage=stage).emit("stage.started")
            self.stage = stage
            self.stage_started = current
        if self.log is not None and substage:
            self.log.emit(
                "processing.substage_changed",
                data={
                    "substage": substage,
                    "completed": completed,
                    "total": total,
                    "percent": percent,
                },
            )
        self.source["progress"] = default_progress(
            percent=percent, stage=stage, label=label, updated=self.now_fn(),
            substage=substage, completed=completed, total=total,
        )
        if persist and (
            force or percent - self.last_percent >= 5
            or current - self.last_saved >= 3.0
        ):
            self.task["updated"] = self.now_fn()
            self.save(self.task)
            self.last_saved = current
            self.last_percent = percent
