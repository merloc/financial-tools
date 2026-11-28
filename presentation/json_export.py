"""JSON export derived from the same TaskView consumed by the GUI/API."""
from __future__ import annotations

from .api_serializer import json_bytes
from .view_models import TaskView


def export_task_view(view: TaskView) -> bytes:
    payload = view.to_dict()
    payload["exportSchemaVersion"] = 1
    return json_bytes(payload)
