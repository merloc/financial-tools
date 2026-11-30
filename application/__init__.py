"""Application services orchestrate stable contracts without UI dependencies."""
from __future__ import annotations

__all__ = ["QueryService", "ReviewService", "task_summary", "view_snapshot"]


def __getattr__(name):
    if name in {"QueryService", "ReviewService"}:
        from .query_service import QueryService
        from .review_service import ReviewService
        return {"QueryService": QueryService, "ReviewService": ReviewService}[name]
    if name in {"task_summary", "view_snapshot"}:
        from .view_snapshot import task_summary, view_snapshot
        return {"task_summary": task_summary, "view_snapshot": view_snapshot}[name]
    raise AttributeError(name)
