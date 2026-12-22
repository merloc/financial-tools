"""Read-only template rule catalog used by API metadata and Excel labels."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import load_workbook


def load_rules(template: Path) -> list[dict[str, Any]]:
    if not template or not Path(template).is_file():
        return []
    workbook = load_workbook(template, read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        result = []
        for row in list(sheet.values)[1:]:
            if not row[0]:
                continue
            result.append(dict(zip(
                (
                    "id", "category", "scope", "description", "formula",
                    "expected_calculated", "expected_disclosed", "expected_difference",
                    "expected_status", "severity", "note",
                ),
                (str(value) if value is not None else "" for value in row[:11]),
            )))
        return result
    finally:
        workbook.close()


__all__ = ["load_rules"]
