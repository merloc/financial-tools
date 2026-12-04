"""Validated loader for the issuer-neutral financial-table grammar."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from audit_core.config import load_config

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GRAMMAR_PATH = ROOT / "config" / "generic_table_grammar.json"
SUPPORTED_SCHEMA_VERSIONS = {1}


class GrammarError(ValueError):
    pass


def _require_string_list(value, field):
    if not isinstance(value, list) or not value or not all(isinstance(item, str) and item.strip() for item in value):
        raise GrammarError(f"{field} 必须为非空字符串数组")


def validate_grammar(data):
    if not isinstance(data, dict):
        raise GrammarError("通用表格语法必须为 JSON 对象")
    if type(data.get("schema_version")) is not int or data["schema_version"] not in SUPPORTED_SCHEMA_VERSIONS:
        raise GrammarError("generic_table_grammar.schema_version 不受支持")
    signals = data.get("table_signals")
    if not isinstance(signals, dict):
        raise GrammarError("table_signals 必须为对象")
    for field in ("min_rows", "min_data_columns", "min_aligned_columns", "min_row_support"):
        if type(signals.get(field)) is not int or signals[field] < 1:
            raise GrammarError(f"table_signals.{field} 必须为正整数")
    ratio = signals.get("min_numeric_ratio")
    if not isinstance(ratio, (int, float)) or not 0 < float(ratio) <= 1:
        raise GrammarError("table_signals.min_numeric_ratio 必须在 (0, 1] 内")
    geometry = data.get("geometry", {})
    if not isinstance(geometry, dict):
        raise GrammarError("geometry 必须为对象")
    for field in ("line_y_tolerance_ratio", "column_x_tolerance_ratio", "label_merge_line_ratio"):
        if not isinstance(geometry.get(field), (int, float)) or float(geometry[field]) <= 0:
            raise GrammarError(f"geometry.{field} 必须为正数")
    for group in ("title_terms", "header_patterns", "row_markers"):
        section = data.get(group)
        if not isinstance(section, dict) or not section:
            raise GrammarError(f"{group} 必须为非空对象")
        for key, values in section.items():
            _require_string_list(values, f"{group}.{key}")
    for group in ("header_patterns",):
        for key, values in data[group].items():
            for value in values:
                try:
                    re.compile(value)
                except re.error as exc:
                    raise GrammarError(f"{group}.{key} 含无效正则：{value} ({exc})") from exc
    reasons = data.get("status_reason_codes")
    if not isinstance(reasons, dict) or not reasons:
        raise GrammarError("status_reason_codes 必须为非空对象")
    return data


def load_grammar(path: Path | str | None = None):
    if path:
        selected = Path(path)
        raw = selected.read_bytes()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GrammarError(f"通用表格语法无法读取：{exc}") from exc
        digest = hashlib.sha256(raw).hexdigest()
    else:
        artifact = load_config("generic_table_grammar")
        selected = artifact.path
        data = artifact.payload
        digest = artifact.sha256
    validated = validate_grammar(data)
    return validated, {"path": str(selected), "sha256": digest,
                       "schema_version": validated["schema_version"]}


@lru_cache(maxsize=4)
def compiled_header_pattern(group: str, name: str, path: str | None = None):
    grammar, _ = load_grammar(path)
    return tuple(re.compile(item) for item in grammar["header_patterns"][name])


def header_value_matches(group: str, name: str, value: str, grammar, path=None):
    patterns = compiled_header_pattern(group, name, path)
    return any(pattern.search(value or "") for pattern in patterns)
