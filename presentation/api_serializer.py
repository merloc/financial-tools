"""Serialize ViewModels for HTTP responses without leaking producer objects."""
from __future__ import annotations

import json
from typing import Any


def serialize_view(view: Any) -> Any:
    if hasattr(view, "to_dict"):
        return view.to_dict()
    if isinstance(view, list):
        return [serialize_view(item) for item in view]
    return view


def json_bytes(view: Any) -> bytes:
    return json.dumps(serialize_view(view), ensure_ascii=False, indent=2).encode("utf-8")
