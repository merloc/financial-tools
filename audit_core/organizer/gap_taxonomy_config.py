"""Manifest-gated loading and validation for gap taxonomy priorities."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from audit_core.config import load_config

from .gap_taxonomy import (
    CELL_BINDING_SUBREASONS,
    GapTaxonomyPolicy,
    INTERNAL_SUBREASONS,
    TARGET_FACT_SUBREASONS,
)


def _tuple_of_unique_strings(
    payload: Mapping[str, Any],
    field: str,
    *,
    allowed: Iterable[str],
) -> tuple[str, ...]:
    values = payload.get(field)
    if not isinstance(values, list) or not values:
        raise ValueError(f"gap_taxonomy.{field} 必须是非空列表")
    normalized = tuple(str(value or "").strip() for value in values)
    if any(not value for value in normalized):
        raise ValueError(f"gap_taxonomy.{field} 不允许空值")
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"gap_taxonomy.{field} 不允许重复项")
    unknown = sorted(set(normalized) - set(allowed))
    if unknown:
        raise ValueError(
            f"gap_taxonomy.{field} 包含未登记原因：" + ", ".join(unknown)
        )
    return normalized


def _alias_mapping(payload: Mapping[str, Any]) -> Mapping[str, str]:
    values = payload.get("cell_binding_reason_aliases")
    if not isinstance(values, dict):
        raise ValueError("gap_taxonomy.cell_binding_reason_aliases 必须是对象")
    aliases = {
        str(key or "").strip(): str(value or "").strip()
        for key, value in values.items()
    }
    if any(not key or not value for key, value in aliases.items()):
        raise ValueError("gap_taxonomy.cell_binding_reason_aliases 不允许空值")
    unknown = sorted(set(aliases.values()) - set(CELL_BINDING_SUBREASONS))
    if unknown:
        raise ValueError(
            "gap_taxonomy.cell_binding_reason_aliases 指向未登记子原因："
            + ", ".join(unknown)
        )
    return MappingProxyType(aliases)


def _read_payload(path: str | Path | None) -> tuple[dict[str, Any], str, str]:
    if path is not None:
        target = Path(path)
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"无法读取缺口诊断配置：{exc}") from exc
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        return payload, digest, str(target)
    artifact = load_config("gap_taxonomy")
    return artifact.payload, artifact.sha256, str(artifact.path)


def load_gap_taxonomy_policy(
    path: str | Path | None = None,
) -> GapTaxonomyPolicy:
    payload, digest, source_path = _read_payload(path)
    if payload.get("schema_version") != 1:
        raise ValueError("gap_taxonomy schema_version 必须为 1")
    taxonomy_version = str(payload.get("taxonomy_version") or "").strip()
    if not taxonomy_version:
        raise ValueError("gap_taxonomy.taxonomy_version 不能为空")
    return GapTaxonomyPolicy(
        taxonomy_version=taxonomy_version,
        cell_binding_subreason_priority=_tuple_of_unique_strings(
            payload,
            "cell_binding_subreason_priority",
            allowed=CELL_BINDING_SUBREASONS,
        ),
        cell_binding_reason_aliases=_alias_mapping(payload),
        target_fact_subreason_priority=_tuple_of_unique_strings(
            payload,
            "target_fact_subreason_priority",
            allowed=TARGET_FACT_SUBREASONS,
        ),
        internal_subreason_priority=_tuple_of_unique_strings(
            payload,
            "internal_subreason_priority",
            allowed=INTERNAL_SUBREASONS,
        ),
        sha256=digest,
        source_path=source_path,
    )


__all__ = ["load_gap_taxonomy_policy"]