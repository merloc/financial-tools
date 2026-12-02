"""Stream canonical run results to JSON without materializing one large dict.

The public result contract still owns the on-disk schema.  This module only
provides an atomic writer that serializes the run header, one file result at a
time, then the small run-level sections.  A failed write leaves the previous
valid result in place and keeps the temporary file for diagnosis.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from audit_core.contracts.audit_api import ReconciliationRunResult


_JSON_OPTIONS = {
    "ensure_ascii": False,
    "default": str,
}
_INDENT = "  "


def _dump(value: Any, *, level: int = 0) -> str:
    text = json.dumps(value, indent=2, **_JSON_OPTIONS)
    if not level:
        return text
    prefix = _INDENT * level
    lines = text.splitlines()
    if len(lines) == 1:
        return text
    return lines[0] + "\n" + "\n".join(
        prefix + line if line else line for line in lines[1:]
    )


def _write_key(stream: Any, key: str, value: Any, *, last: bool = False) -> None:
    stream.write(f"{_INDENT}{json.dumps(key, ensure_ascii=False)}: {_dump(value, level=1)}")
    stream.write("\n" if last else ",\n")


def write_reconciliation_result_json(
    result: ReconciliationRunResult,
    target: str | Path,
) -> Path:
    """Write ``result`` as valid canonical JSON using an atomic replacement."""
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write("{\n")
            header: list[tuple[str, Any]] = [
                ("schema_version", result.schema_version),
                ("run_id", result.run_id),
                ("status", result.status),
                ("app_version", result.app_version),
                ("api_version", result.api_version),
                ("pipeline_version", result.pipeline_version),
                ("started_at", result.started_at),
                ("finished_at", result.finished_at),
                ("duration_seconds", result.duration_seconds),
                ("input_root", result.input_root),
                ("output_dir", result.output_dir),
            ]
            for key, value in header:
                _write_key(stream, key, value)
            stream.write(f'{_INDENT}"files": [')
            for index, item in enumerate(result.files):
                stream.write("\n" if index == 0 else ",\n")
                stream.write(_INDENT * 2)
                stream.write(json.dumps(
                    item.to_dict(),
                    ensure_ascii=False,
                    separators=(",", ":"),
                    default=str,
                ))
            if result.files:
                stream.write("\n")
            stream.write(f"{_INDENT}],\n")
            tail: list[tuple[str, Any]] = [
                ("metrics", {name: metric.to_dict() for name, metric in result.metrics.items()}),
                ("acceptance", result.acceptance.to_dict()),
                ("comparison", result.comparison.to_dict() if result.comparison else None),
                ("artifacts", dict(result.artifacts)),
            ]
            for index, (key, value) in enumerate(tail):
                _write_key(stream, key, value, last=index == len(tail) - 1)
            stream.write("}\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        # Deliberately retain the temporary file; the previous valid result
        # remains untouched and the partial output can be inspected.
        raise
    return path


__all__ = ["write_reconciliation_result_json"]
