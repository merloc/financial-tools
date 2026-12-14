"""Manifest-gated policy for incomplete-fact verification."""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from audit_core.config import load_config


@dataclass(frozen=True)
class VerificationPolicy:
    allow_incomplete_facts: bool = True
    require_value_for_fact: bool = True
    allow_numeric_closure: bool = True
    min_components: int = 2
    default_tolerance: Decimal = Decimal("1")
    require_physical_column: bool = True
    dimension_unknown_policy: str = "allow_with_review"
    allow_raw_label_exact: bool = True
    allow_title_exact: bool = True
    amount_only_match: bool = False
    emit_unresolved_checks: bool = True
    retain_unresolved_gaps: bool = True
    allow_inline_note_markers: bool = False
    policy_version: str = ""
    sha256: str = ""
    source_path: str = ""


def _payload(path: str | Path | None) -> tuple[dict[str, Any], str, str]:
    if path is None:
        artifact = load_config("verification_policy")
        return artifact.payload, artifact.sha256, str(artifact.path)
    target = Path(path)
    try:
        value = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取 verification_policy：{exc}") from exc
    return value, "", str(target)


def load_verification_policy(
    path: str | Path | None = None,
) -> VerificationPolicy:
    payload, digest, source_path = _payload(path)
    if payload.get("schema_version") != 1:
        raise ValueError("verification_policy schema_version 必须为 1")
    facts = dict(payload.get("facts") or {})
    l1_l3 = dict(payload.get("l1_l3") or {})
    l2 = dict(payload.get("l2") or {})
    try:
        tolerance = Decimal(str(l1_l3.get("default_tolerance", "1")))
    except InvalidOperation as exc:
        raise ValueError("verification_policy l1_l3.default_tolerance 无效") from exc
    min_components = int(l1_l3.get("min_components", 2))
    if min_components < 2:
        raise ValueError("verification_policy l1_l3.min_components 不能小于 2")
    unknown_policy = str(
        l1_l3.get("dimension_unknown_policy") or "allow_with_review"
    )
    if unknown_policy not in {"allow_with_review", "reject"}:
        raise ValueError(
            "verification_policy l1_l3.dimension_unknown_policy 无效"
        )
    return VerificationPolicy(
        allow_incomplete_facts=bool(facts.get("allow_incomplete", True)),
        require_value_for_fact=bool(facts.get("require_value_for_fact", True)),
        allow_numeric_closure=bool(l1_l3.get("allow_numeric_closure", True)),
        min_components=min_components,
        default_tolerance=tolerance,
        require_physical_column=bool(l1_l3.get("require_physical_column", True)),
        dimension_unknown_policy=unknown_policy,
        allow_raw_label_exact=bool(l2.get("allow_raw_label_exact", True)),
        allow_title_exact=bool(l2.get("allow_title_exact", True)),
        amount_only_match=bool(l2.get("amount_only_match", False)),
        emit_unresolved_checks=bool(l2.get("emit_unresolved_checks", True)),
        retain_unresolved_gaps=bool(l2.get("retain_unresolved_gaps", True)),
        allow_inline_note_markers=bool(l2.get("allow_inline_note_markers", False)),
        policy_version=str(payload.get("policy_version") or ""),
        sha256=digest,
        source_path=source_path,
    )


__all__ = ["VerificationPolicy", "load_verification_policy"]
