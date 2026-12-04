"""Validated loader for the 161-item reconciliation reference catalog."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from audit_core.config import load_config

from .models import RuleApplicability, RuleDefinition, RuleRole


DEFAULT_ITEMS_PATH = Path(__file__).resolve().parents[3] / "config" / "reconciliation_items.json"


def load_reconciliation_items(path: str | Path | None = None) -> tuple[list[RuleDefinition], dict]:
    if path:
        source = Path(path)
        payload = json.loads(source.read_text(encoding="utf-8"))
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
    else:
        artifact = load_config("reconciliation_items")
        source = artifact.path
        payload = artifact.payload
        digest = artifact.sha256
    if payload.get("schema_version") != 1 or not isinstance(payload.get("items"), list):
        raise ValueError("reconciliation_items schema_version 必须为 1，且 items 必须是列表")
    definitions = []
    seen = set()
    for index, item in enumerate(payload["items"]):
        if not isinstance(item, dict):
            raise ValueError(f"reconciliation item {index + 1} 不是对象")
        reference_id = str(item.get("reference_id") or "").strip()
        if not reference_id or reference_id in seen:
            raise ValueError(f"reconciliation item {index + 1} reference_id 为空或重复")
        seen.add(reference_id)
        applicability = item.get("applicability") or {}
        implementation = item.get("implementation") or {}
        roles = []
        for role in item.get("roles") or []:
            concepts = tuple(str(value) for value in role.get("concepts") or ())
            if not role.get("role") or not concepts:
                raise ValueError(f"reconciliation item {reference_id} 存在无效角色")
            roles.append(RuleRole(
                role=str(role["role"]),
                concepts=concepts,
                required=bool(role.get("required", True)),
            ))
        status = str(implementation.get("status") or "planned")
        if status not in {"implemented", "planned", "unsupported"}:
            raise ValueError(f"reconciliation item {reference_id} implementation status 无效")
        definitions.append(RuleDefinition(
            reference_id=reference_id,
            category=str(item.get("category") or ""),
            title=str(item.get("title") or reference_id),
            applicability=RuleApplicability(
                statement=str(applicability.get("statement") or ""),
                scope_policy=str(applicability.get("scope_policy") or "same"),
                period_policy=str(applicability.get("period_policy") or "same"),
                currency_policy=str(applicability.get("currency_policy") or "same"),
                unit_policy=str(applicability.get("unit_policy") or "same"),
            ),
            roles=tuple(roles),
            implementation_status=status,
            implementation_family=str(implementation.get("family") or "reference_template"),
            legacy_rule_ids=tuple(
                str(value) for value in implementation.get("legacy_rule_ids") or ()
            ),
            variants=tuple(
                dict(value) for value in implementation.get("variants") or ()
                if isinstance(value, dict)
            ),
        ))
    if len(definitions) != 161:
        raise ValueError(f"reconciliation_items 必须包含 161 项，实际 {len(definitions)}")
    legacy_owners = {}
    for definition in definitions:
        for legacy_id in definition.legacy_rule_ids:
            if legacy_id in legacy_owners:
                raise ValueError(f"legacy rule {legacy_id} 存在多个执行所有者")
            legacy_owners[legacy_id] = definition.reference_id
    metadata = {
        "path": str(source),
        "sha256": digest,
        "catalog_version": str(payload.get("catalog_version") or ""),
        "count": len(definitions),
        "implemented_count": sum(
            item.implementation_status == "implemented" for item in definitions
        ),
        "planned_count": sum(item.implementation_status == "planned" for item in definitions),
        "legacy_rule_owners": dict(sorted(legacy_owners.items())),
    }
    return definitions, metadata


def _normalized_operands(operands: Iterable[dict[str, Any]]) -> tuple:
    return tuple((
        str(item.get("concept") or ""),
        str(Decimal(str(item.get("sign", 1)))),
        bool(item.get("optional")),
    ) for item in operands)


def _variant_signature(data: dict[str, Any]) -> tuple:
    return (
        str(data.get("target") or ""),
        _normalized_operands(data.get("operands") or []),
        str(Decimal(str(data.get("tolerance", 0)))),
        tuple(sorted(str(value) for value in data.get("scopes") or ())),
        str(data.get("formula_display") or ""),
    )


def validate_executable_rules(definitions: Iterable[RuleDefinition],
                              rules: Iterable[dict[str, Any]]) -> None:
    by_reference = {definition.reference_id: definition for definition in definitions}
    by_rule_id = {str(rule.get("id") or ""): rule for rule in rules}
    expected_rule_ids = set()
    for definition in definitions:
        for variant in definition.variants:
            rule_id = str(variant.get("rule_id") or "")
            if not rule_id:
                raise ValueError(f"{definition.reference_id} 存在空 variant rule_id")
            expected_rule_ids.add(rule_id)
            rule = by_rule_id.get(rule_id)
            if rule is None:
                raise ValueError(f"{definition.reference_id} 的 variant 缺少可执行规则：{rule_id}")
            if str(rule.get("reference_id") or "") != definition.reference_id:
                raise ValueError(f"规则 {rule_id} 的 reference_id 与 catalog 不一致")
            if _variant_signature(variant) != _variant_signature(rule):
                raise ValueError(f"规则 {rule_id} 与 reconciliation_items 的角色/公式不一致")
    missing = set(by_rule_id) - expected_rule_ids
    if missing:
        raise ValueError("可执行规则未登记到 reconciliation_items：" + ", ".join(sorted(missing)))
    for rule_id, rule in by_rule_id.items():
        reference_id = str(rule.get("reference_id") or "")
        definition = by_reference.get(reference_id)
        if definition is None or definition.implementation_status != "implemented":
            raise ValueError(f"规则 {rule_id} 指向未实现或不存在的 reference_id：{reference_id}")


def executable_rules_from_catalog(definitions: Iterable[RuleDefinition]) -> list[dict[str, Any]]:
    rules = []
    for definition in definitions:
        if definition.implementation_status != "implemented":
            continue
        for variant in definition.variants:
            rules.append({
                "id": str(variant.get("rule_id") or ""),
                "reference_id": definition.reference_id,
                "statement": definition.applicability.statement,
                "target": str(variant.get("target") or ""),
                "operands": [
                    {
                        **dict(item),
                        "sign": Decimal(str(item.get("sign", 1))),
                        "optional": bool(item.get("optional")),
                    }
                    for item in variant.get("operands") or []
                ],
                "description": definition.title,
                "formula_display": str(variant.get("formula_display") or ""),
                "tolerance": Decimal(str(variant.get("tolerance", 0))),
                "scopes": [str(value) for value in variant.get("scopes") or []],
            })
    return rules


__all__ = [
    "DEFAULT_ITEMS_PATH",
    "load_reconciliation_items",
    "validate_executable_rules",
    "executable_rules_from_catalog",
]
