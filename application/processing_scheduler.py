"""FIFO task scheduler with resource-aware admission."""
from __future__ import annotations

import heapq
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from audit_core.extraction.tesseract_budget import OcrBackpressureState
from observability.resource import sample_resources


class SchedulerQueueFull(RuntimeError):
    """Raised when the bounded queue cannot accept another task."""


@dataclass(frozen=True)
class SchedulerConfig:
    enabled: bool = True
    max_active_tasks: int = 1
    max_global_ocr_processes: int = 2
    max_waiting_tasks: int = 100
    sample_interval_seconds: float = 2.0
    resource_gate_enabled: bool = True
    hard_min_available_memory_bytes: int = 256 * 1024 * 1024
    additional_task_memory_reserve_ratio: float = 0.12
    max_load_per_cpu: float = 0.85
    unknown_resource_policy: str = "conservative"
    timeout_retry_attempts: int = 1
    timeout_backoff_seconds: tuple[float, ...] = (15.0, 60.0)
    small_batch_max_targets: int = 2
    global_timeout_threshold: int = 2
    global_cooldown_seconds: float = 30.0

    def __post_init__(self) -> None:
        if self.max_active_tasks < 1:
            raise ValueError("max_active_tasks must be at least 1")
        if self.max_global_ocr_processes < 1:
            raise ValueError("max_global_ocr_processes must be at least 1")
        if self.max_waiting_tasks < 1:
            raise ValueError("max_waiting_tasks must be at least 1")
        if self.sample_interval_seconds <= 0:
            raise ValueError("sample_interval_seconds must be positive")
        if not 0 <= self.additional_task_memory_reserve_ratio <= 1:
            raise ValueError("additional_task_memory_reserve_ratio must be in 0..1")

    @classmethod
    def from_file(cls, path: Path | str) -> "SchedulerConfig":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        resource = dict(payload.get("resource_gate") or {})
        backoff = dict(payload.get("ocr_backoff") or {})
        return cls(
            enabled=bool(payload.get("enabled", True)),
            max_active_tasks=int(payload.get("max_active_tasks", 1)),
            max_global_ocr_processes=int(payload.get("max_global_ocr_processes", 2)),
            max_waiting_tasks=int(payload.get("max_waiting_tasks", 100)),
            sample_interval_seconds=float(payload.get("sample_interval_seconds", 2)),
            resource_gate_enabled=bool(resource.get("enabled", True)),
            hard_min_available_memory_bytes=int(
                resource.get("hard_min_available_memory_bytes", 256 * 1024 * 1024)
            ),
            additional_task_memory_reserve_ratio=float(
                resource.get("additional_task_memory_reserve_ratio", 0.12)
            ),
            max_load_per_cpu=float(resource.get("max_load_per_cpu", 0.85)),
            unknown_resource_policy=str(
                resource.get("unknown_resource_policy", "conservative")
            ),
            timeout_retry_attempts=int(backoff.get("timeout_retry_attempts", 1)),
            timeout_backoff_seconds=tuple(
                float(value) for value in backoff.get("timeout_backoff_seconds", [15, 60])
            ),
            small_batch_max_targets=int(backoff.get("small_batch_max_targets", 2)),
            global_timeout_threshold=int(backoff.get("global_timeout_threshold", 2)),
            global_cooldown_seconds=float(backoff.get("global_cooldown_seconds", 30)),
        )


def load_scheduler_config(root: Path | str) -> SchedulerConfig:
    path = Path(root) / "config" / "processing_scheduler.json"
    return SchedulerConfig.from_file(path)


@dataclass(frozen=True)
class ResourceSnapshot:
    available_memory_bytes: int | None
    total_memory_bytes: int | None
    cpu_load_per_cpu: float | None
    tesseract_processes: int | None
    sampled_at: float


@dataclass(frozen=True)
class AdmissionDecision:
    admitted: bool
    state: str
    reason: str = ""
    snapshot: ResourceSnapshot | None = None


@dataclass(frozen=True)
class ScheduledTask:
    task_id: str
    stage: str
    submitted_at: str
    enqueue_seq: int
    terminology: Any = field(default=None, compare=False)
    priority: int = 0


@dataclass(frozen=True)
class SchedulerSnapshot:
    running: bool
    active_task_ids: tuple[str, ...]
    queued_task_ids: tuple[str, ...]
    max_active_tasks: int
    max_global_ocr_processes: int
    available_memory_bytes: int | None
    cpu_load_per_cpu: float | None
    tesseract_processes: int | None
    admission_state: str
    admission_reason: str
    ocr_budget: dict[str, Any]
    backpressure: dict[str, Any]
    updated_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "activeTaskIds": list(self.active_task_ids),
            "queuedTaskIds": list(self.queued_task_ids),
            "activeTaskCount": len(self.active_task_ids),
            "queuedTaskCount": len(self.queued_task_ids),
            "maxActiveTasks": self.max_active_tasks,
            "maxGlobalOcrProcesses": self.max_global_ocr_processes,
            "availableMemoryBytes": self.available_memory_bytes,
            "cpuLoadPerCpu": self.cpu_load_per_cpu,
            "tesseractProcesses": self.tesseract_processes,
            "admissionState": self.admission_state,
            "admissionReason": self.admission_reason,
            "ocrBudget": dict(self.ocr_budget),
            "backpressure": dict(self.backpressure),
            "updatedAt": self.updated_at,
        }


def _resource_snapshot(path: Path) -> ResourceSnapshot:
    raw = sample_resources(path)
    available = int(raw.get("available_memory_bytes") or 0)
    total = int(raw.get("total_memory_bytes") or 0)
    tesseract = int(raw.get("tesseract_processes") or 0)
    load_milli = int(raw.get("cpu_load_1m_milli") or 0)
    cpu_count = int(raw.get("cpu_count") or 0)
    cpu_load = (
        load_milli / 1000 / cpu_count
        if load_milli > 0 and cpu_count > 0 else None
    )
    return ResourceSnapshot(
        available_memory_bytes=available or None,
        total_memory_bytes=total or None,
        cpu_load_per_cpu=cpu_load,
        tesseract_processes=tesseract,
        sampled_at=time.monotonic(),
    )


class ProcessingScheduler:
    """Run at most the configured number of queued tasks."""

    def __init__(
        self,
        *,
        task_service: Any,
        tasks_dir: Path | str,
        run_item: Callable[[str, Any], None],
        terminology_loader: Callable[[], Any],
        config: SchedulerConfig | None = None,
        process_budget: Any | None = None,
        backpressure: OcrBackpressureState | None = None,
        resource_sampler: Callable[[Path], ResourceSnapshot] | None = None,
        now_fn: Callable[[], str] | None = None,
    ) -> None:
        self.task_service = task_service
        self.tasks_dir = Path(tasks_dir)
        self.run_item = run_item
        self.terminology_loader = terminology_loader
        self.config = config or SchedulerConfig()
        self.process_budget = process_budget
        self.backpressure = backpressure or OcrBackpressureState()
        self._sample = resource_sampler or _resource_snapshot
        self._now = now_fn or task_service._now
        self._condition = threading.Condition(threading.RLock())
        self._heap: list[tuple[int, int, str]] = []
        self._items: dict[str, ScheduledTask] = {}
        self._active: dict[str, ScheduledTask] = {}
        self._sequence = 0
        self._running = False
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._admission_state = "READY"
        self._admission_reason = ""
        self._last_snapshot: ResourceSnapshot | None = None

    def start(self) -> None:
        with self._condition:
            if self._running:
                return
            self._running = True
            self._stopping = False
            self._thread = threading.Thread(
                target=self._dispatch_loop, daemon=True,
                name="processing-task-dispatcher",
            )
            self._thread.start()
            self._condition.notify_all()

    def stop(self, *, wait: bool = True, timeout: float = 5.0) -> None:
        """Stop admission and optionally wait for the dispatcher and workers.

        Waiting is the safe default for tests and embedding callers: an active
        worker may still be updating task sidecars when shutdown returns.  The
        application can opt into a non-blocking shutdown with ``wait=False``.
        """
        with self._condition:
            self._stopping = True
            self._condition.notify_all()
            thread = self._thread
        if wait and thread is not None:
            thread.join(timeout)
        if wait:
            deadline = time.monotonic() + max(0.0, timeout)
            with self._condition:
                while self._active:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._condition.wait(remaining)
        with self._condition:
            self._running = False
            self._thread = None

    def submit(self, task_id: str, terminology: Any, *, priority: int = 0) -> bool:
        task = self.task_service.get(task_id)
        with self._condition:
            if task_id in self._items or task_id in self._active:
                return False
            if len(self._items) >= self.config.max_waiting_tasks:
                raise SchedulerQueueFull("处理队列已满，请等待现有任务完成")
            self._sequence += 1
            item = ScheduledTask(
                task_id=task_id,
                stage=str(task.get("stage") or "reconciliation"),
                submitted_at=str(task.get("created") or self._now()),
                enqueue_seq=self._sequence,
                terminology=terminology,
                priority=int(priority),
            )
            heapq.heappush(self._heap, (item.priority, item.enqueue_seq, task_id))
            self._items[task_id] = item
            self._refresh_queue_metadata_locked()
            self._condition.notify_all()
        self.start()
        return True

    def cancel(self, task_id: str) -> bool:
        with self._condition:
            if task_id in self._active:
                return False
            if task_id not in self._items:
                return False
            self._items.pop(task_id, None)
            self._heap = [
                entry for entry in self._heap
                if entry[2] != task_id
            ]
            heapq.heapify(self._heap)
            self._refresh_queue_metadata_locked()
            self._condition.notify_all()
            return True

    def active_ids(self) -> set[str]:
        with self._condition:
            return set(self._active)

    def queued_ids(self) -> list[str]:
        with self._condition:
            return [entry[2] for entry in sorted(self._heap)]

    def recover(self) -> int:
        recovered = 0
        for task in self.task_service.recoverable_tasks():
            task_id = str(task.get("id") or "")
            if not task_id:
                continue
            recovered_task = self.task_service.mark_queued_for_recovery(task_id)
            try:
                terminology = self.terminology_loader()
                if self.submit(task_id, terminology):
                    recovered += 1
            except Exception:
                self.task_service.mark_scheduler_failed(
                    task_id, "恢复排队失败，请重新运行任务",
                )
        return recovered

    def snapshot(self) -> SchedulerSnapshot:
        with self._condition:
            snapshot = self._last_snapshot
            active_ids = tuple(sorted(self._active))
            queued_ids = tuple(entry[2] for entry in sorted(self._heap))
            running = self._running
            state = self._admission_state
            reason = self._admission_reason
        budget = (
            self.process_budget.snapshot() if self.process_budget is not None
            else {"capacity": self.config.max_global_ocr_processes,
                  "active_processes": 0, "waiting_processes": 0}
        )
        return SchedulerSnapshot(
            running=running,
            active_task_ids=active_ids,
            queued_task_ids=queued_ids,
            max_active_tasks=self.config.max_active_tasks,
            max_global_ocr_processes=self.config.max_global_ocr_processes,
            available_memory_bytes=(
                snapshot.available_memory_bytes if snapshot is not None else None
            ),
            cpu_load_per_cpu=(
                snapshot.cpu_load_per_cpu if snapshot is not None else None
            ),
            tesseract_processes=(
                snapshot.tesseract_processes if snapshot is not None else None
            ),
            admission_state=state,
            admission_reason=reason,
            ocr_budget=dict(budget),
            backpressure=self.backpressure.snapshot(),
            updated_at=time.monotonic(),
        )

    def wait_idle(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._condition:
            while self._active or self._items:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True

    def _dispatch_loop(self) -> None:
        while True:
            with self._condition:
                if self._stopping:
                    return
            try:
                self._dispatch_available()
            except Exception as exc:
                with self._condition:
                    self._admission_state = "ERROR"
                    self._admission_reason = str(exc)[:200]
            with self._condition:
                if self._stopping:
                    return
                self._condition.wait(self.config.sample_interval_seconds)

    def _dispatch_available(self) -> None:
        while True:
            with self._condition:
                if self._stopping or not self._heap:
                    return
                if len(self._active) >= self.config.max_active_tasks:
                    self._admission_state = "ACTIVE_LIMIT"
                    self._admission_reason = ""
                    return
                decision = self._admission_decision_locked()
                self._last_snapshot = decision.snapshot
                self._admission_state = decision.state
                self._admission_reason = decision.reason
                if not decision.admitted:
                    return
                _, _, task_id = heapq.heappop(self._heap)
                item = self._items.pop(task_id)
                self._active[task_id] = item
                self._refresh_queue_metadata_locked()
            try:
                self.task_service.mark_processing(task_id)
            except Exception as exc:
                with self._condition:
                    self._active.pop(task_id, None)
                    self._condition.notify_all()
                self.task_service.mark_scheduler_failed(task_id, str(exc))
                continue
            threading.Thread(
                target=self._execute, args=(item,), daemon=True,
                name=f"processing-task-{task_id[:8]}",
            ).start()

    def _admission_decision_locked(self) -> AdmissionDecision:
        snapshot = self._sample(self.tasks_dir)
        self._last_snapshot = snapshot
        if self.backpressure.cooldown_remaining() > 0:
            return AdmissionDecision(
                False, "OCR_BUDGET_COOLDOWN", "OCR 超时冷却中", snapshot,
            )
        if not self.config.resource_gate_enabled:
            return AdmissionDecision(True, "READY", "", snapshot)
        active_count = len(self._active)
        available = snapshot.available_memory_bytes
        total = snapshot.total_memory_bytes
        if active_count == 0:
            if available is not None and available < self.config.hard_min_available_memory_bytes:
                return AdmissionDecision(
                    False, "MEMORY_LOW", "可用内存低于首任务硬下限", snapshot,
                )
            return AdmissionDecision(True, "READY", "", snapshot)
        if self.config.unknown_resource_policy == "conservative" and (
            available is None or total is None
        ):
            return AdmissionDecision(
                False, "RESOURCE_UNKNOWN", "资源状态不可用，保守等待", snapshot,
            )
        required = (
            int(total * self.config.additional_task_memory_reserve_ratio)
            if total is not None else 0
        )
        if available is not None and available < required:
            return AdmissionDecision(
                False, "MEMORY_LOW", "可用内存不满足额外任务保留比例", snapshot,
            )
        load = snapshot.cpu_load_per_cpu
        if load is not None and load > self.config.max_load_per_cpu:
            return AdmissionDecision(
                False, "CPU_BUSY", "CPU 负载超过准入阈值", snapshot,
            )
        return AdmissionDecision(True, "READY", "", snapshot)

    def _execute(self, item: ScheduledTask) -> None:
        try:
            terminology = item.terminology or self.terminology_loader()
            self.run_item(item.task_id, terminology)
        except Exception as exc:
            self.task_service.mark_scheduler_failed(item.task_id, str(exc))
        finally:
            try:
                self.task_service.update_queue_metadata(
                    item.task_id, state="finished", position=0,
                )
            except (OSError, ValueError, FileNotFoundError):
                pass
            with self._condition:
                self._active.pop(item.task_id, None)
                self._condition.notify_all()

    def _refresh_queue_metadata_locked(self) -> None:
        for position, (_, _, task_id) in enumerate(sorted(self._heap), start=1):
            try:
                self.task_service.update_queue_metadata(
                    task_id, state="waiting", position=position,
                    reason=self._admission_reason,
                )
            except (OSError, ValueError, FileNotFoundError):
                continue


__all__ = [
    "AdmissionDecision",
    "ProcessingScheduler",
    "ResourceSnapshot",
    "ScheduledTask",
    "SchedulerConfig",
    "SchedulerQueueFull",
    "SchedulerSnapshot",
    "load_scheduler_config",
]
