"""Compatibility entry for batch runtime assembly."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from application.bootstrap import AuditRuntime, assemble_runtime
from application.task_service import now


def build_runtime(*, work_dir: str | Path, terminology_overlay_path: str | Path | None = None,
                  ocr_enabled: bool = True, root: str | Path | None = None,
                  application_version: str | None = None,
                  now_fn: Callable[[], str] = now) -> AuditRuntime:
    return assemble_runtime(work_dir=work_dir, terminology_overlay_path=terminology_overlay_path,
                            ocr_enabled=ocr_enabled, root=root,
                            application_version=application_version, now_fn=now_fn)


__all__ = ["AuditRuntime", "build_runtime"]
