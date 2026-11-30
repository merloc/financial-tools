"""Task lifecycle and persisted read-model management.

HTTP concerns stay outside this module.  The service owns task IDs, task
files, compact index/view sidecars, close/reopen state and cleanup eligibility.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from application.view_snapshot import TASK_INDEX_DIR, VIEW_CACHE_DIR, task_summary, view_snapshot


TASK_ID_PATTERN = re.compile(r"[0-9a-f]{32}")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def task_metadata(task: dict[str, Any], current_version: str) -> dict[str, Any]:
    return {
        "generated_version": task.get("generated_version") or "未知",
        "current_version": current_version,
        "created": task.get("created"),
        "historical": bool(
            task.get("generated_version") and task["generated_version"] != current_version
        ),
        "parent_task_id": task.get("parent_task_id"),
    }


def default_progress(*, percent: int = 0, stage: str = "queued",
                     label: str = "等待解析", updated: str = "") -> dict[str, Any]:
    return {
        "percent": max(0, min(100, int(percent))),
        "stage": str(stage),
        "label": str(label),
        "updated": str(updated),
    }


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    temp.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def compact_task_storage(task: dict[str, Any]) -> None:
    """Upgrade legacy tasks that stored a second full generic-extraction copy."""
    for source in task.get("files") or []:
        manifest = source.get("generic_extraction")
        if not isinstance(manifest, dict) or "tables" not in manifest:
            continue
        source["generic_extraction"] = {
            "pipeline_version": manifest.get("pipeline_version"),
            "diagnostics": manifest.get("diagnostics", {}),
            "counts": {
                "tables": len(manifest.get("tables") or []),
                "sections": len(manifest.get("sections") or []),
                "amount_cells": len(manifest.get("amount_cells") or []),
                "facts": len(manifest.get("facts") or []),
                "pending_items": len(manifest.get("pending_items") or []),
            },
        }


class TaskService:
    """Persistence boundary for task JSON plus compact read models."""

    def __init__(
        self,
        tasks_dir: Path | str,
        *,
        current_version: str = "",
        lock: threading.RLock | None = None,
        timestamp: str | None = None,
    ) -> None:
        self.tasks_dir = Path(tasks_dir)
        self.current_version = current_version
        self.lock = lock or threading.RLock()
        self.timestamp = timestamp

    def _now(self) -> str:
        return self.timestamp or now()

    def _sidecar(self, directory: str, task_id: str, suffix: str = ".json") -> Path:
        return self.tasks_dir / directory / (task_id + suffix)

    def save(self, task: dict[str, Any]) -> dict[str, Any]:
        self.tasks_dir.mkdir(parents=True, exist_ok=True)
        task_id = str(task["id"])
        compact_task_storage(task)
        path = self.tasks_dir / (task_id + ".json")
        with self.lock:
            _atomic_json(path, task)
            _atomic_json(self._sidecar(TASK_INDEX_DIR, task_id), task_summary(task))
            snapshot = view_snapshot(task)
            snapshot_path = self._sidecar(VIEW_CACHE_DIR, task_id)
            if snapshot is not None:
                _atomic_json(snapshot_path, snapshot)
            elif snapshot_path.exists():
                snapshot_path.unlink()
        return task

    def get(self, task_id: str) -> dict[str, Any]:
        if not TASK_ID_PATTERN.fullmatch(task_id):
            raise ValueError("无效任务编号")
        path = self.tasks_dir / (task_id + ".json")
        if not path.exists():
            raise FileNotFoundError("任务不存在")
        with self.lock:
            return read_json(path)

    def get_view(self, task_id: str) -> dict[str, Any]:
        """Load the compact /view snapshot, rebuilding stale or legacy caches once."""
        if not TASK_ID_PATTERN.fullmatch(task_id):
            raise ValueError("无效任务编号")
        task_path = self.tasks_dir / (task_id + ".json")
        cache_path = self._sidecar(VIEW_CACHE_DIR, task_id)
        if not task_path.exists():
            raise FileNotFoundError("任务不存在")
        try:
            if cache_path.is_file() and cache_path.stat().st_mtime >= task_path.stat().st_mtime:
                return read_json(cache_path)
        except OSError:
            pass
        task = self.get(task_id)
        snapshot = view_snapshot(task)
        if snapshot is None:
            return task
        with self.lock:
            _atomic_json(cache_path, snapshot)
        return snapshot

    def list_summaries(self) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        with self.lock:
            for task_path in self.tasks_dir.glob("*.json"):
                task_id = task_path.stem
                summary_path = self._sidecar(TASK_INDEX_DIR, task_id)
                try:
                    if summary_path.is_file() and summary_path.stat().st_mtime >= task_path.stat().st_mtime:
                        summary = read_json(summary_path)
                    else:
                        task = read_json(task_path)
                        compact_task_storage(task)
                        summary = task_summary(task)
                        _atomic_json(task_path, task)
                        _atomic_json(summary_path, summary)
                        snapshot = view_snapshot(task)
                        if snapshot is not None:
                            _atomic_json(self._sidecar(VIEW_CACHE_DIR, task_id), snapshot)
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
                summaries.append(summary)
        return summaries

    def set_closed(self, task_id: str, closed: bool) -> dict[str, Any]:
        task = self.get(task_id)
        if closed and task.get("status") == "processing":
            raise ValueError("分析仍在处理中，完成后再关闭")
        task["closed"] = bool(closed)
        task["updated"] = self._now()
        self.save(task)
        return task

    def delete(self, task_ids: Any) -> dict[str, Any]:
        """Delete only completed task JSON files; never touch uploaded sources."""
        if not isinstance(task_ids, list) or len(task_ids) > 10000 or any(
            not isinstance(item, str) for item in task_ids
        ):
            raise ValueError("任务编号列表无效")
        report: dict[str, list[Any]] = {"deleted": [], "skipped": [], "failed": []}
        with self.lock:
            for task_id in dict.fromkeys(task_ids):
                if not TASK_ID_PATTERN.fullmatch(task_id):
                    report["failed"].append({"id": task_id, "reason": "无效任务编号"})
                    continue
                path = self.tasks_dir / (task_id + ".json")
                try:
                    if not path.is_file():
                        report["skipped"].append({"id": task_id, "reason": "任务不存在"})
                        continue
                    task = read_json(path)
                    if task.get("status") in ("queued", "processing") or any(
                        source.get("status") in ("queued", "processing")
                        for source in task.get("files", [])
                    ):
                        report["skipped"].append({"id": task_id, "reason": "任务仍在处理"})
                        continue
                    path.unlink()
                    for directory in (TASK_INDEX_DIR, VIEW_CACHE_DIR):
                        self._sidecar(directory, task_id).unlink(missing_ok=True)
                    report["deleted"].append(task_id)
                except OSError as exc:
                    report["failed"].append({"id": task_id, "reason": str(exc)})
        return report

    def all_ids(self) -> list[str]:
        return [path.stem for path in self.tasks_dir.glob("*.json")]

    def create(
        self,
        files: list[dict[str, Any]],
        *,
        stage: str,
        terminology: Any,
        parent_task_id: str | None = None,
        previous_task_id: str | None = None,
        pipeline_version: str = "",
    ) -> dict[str, Any]:
        timestamp = self._now()
        for source in files:
            source.setdefault("progress", default_progress(updated=timestamp))
        task = {
            "id": uuid.uuid4().hex,
            "created": timestamp,
            "updated": timestamp,
            "status": "processing",
            "stage": stage,
            "files": list(files),
            "generated_version": self.current_version,
            "terminology_version": getattr(terminology, "schema_version", ""),
            "terminology_schema_version": getattr(terminology, "schema_version", ""),
            "vocabulary_version": getattr(terminology, "vocabulary_version", ""),
            "terminology_digest": getattr(terminology, "digest", ""),
            "terminology_path": getattr(terminology, "path", ""),
            "warnings": [terminology.warning] if getattr(terminology, "warning", "") else [],
        }
        if parent_task_id:
            task["parent_task_id"] = parent_task_id
        if previous_task_id:
            task["previous_task_id"] = previous_task_id
        if pipeline_version:
            task["pipeline_version"] = pipeline_version
        self.save(task)
        return task

    def create_rerun(self, original: dict[str, Any], *, stage: str, pipeline_version: str = "") -> dict[str, Any]:
        """Create a clean rerun while preserving only independent review decisions."""
        from application.review_service import ReviewService

        files = []
        for source in original.get("files", []):
            files.append({
                "id": source["id"],
                "name": source["name"],
                "stored": source["stored"],
                "status": "queued",
                "sha256": source.get("sha256")
                or source.get("diagnostics", {}).get("input", {}).get("sha256"),
                "review_decisions": [
                    review.to_dict() for review in ReviewService().legacy_reviews(source)
                ],
            })
        terminology = self._load_terminology()
        return self.create(
            files,
            stage=stage,
            terminology=terminology,
            parent_task_id=original["id"],
            previous_task_id=original["id"] if stage == "extraction" else None,
            pipeline_version=pipeline_version,
        )

    def _load_terminology(self) -> Any:
        # The application shell injects the modern loader by setting this hook.
        loader = getattr(self, "terminology_loader", None)
        if loader is None:
            raise RuntimeError("任务服务未配置术语库加载器")
        return loader()


__all__ = [
    "TaskService",
    "compact_task_storage",
    "now",
    "read_json",
    "task_metadata",
]
