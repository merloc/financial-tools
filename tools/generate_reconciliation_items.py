#!/usr/bin/env python3
"""Generate the issuer-neutral reconciliation reference catalog.

The workbook is only a development source.  Runtime consumes the generated
JSON and never reads sample amounts, expected values or issuer-specific cells.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from presentation.rule_catalog import load_rules


TEMPLATE = ROOT / "样板" / "新华保险_2025年度_勾稽底稿.xlsx"
OUTPUT = ROOT / "config" / "reconciliation_items.json"
LEGACY_RULES = ROOT / "config" / "generic_relation_rules.json"

REFERENCE_BY_LEGACY = {
    "GEN-BS01": "A11",
    "GEN-BS02": "A11",
    "GEN-BS03": "A11",
    "GEN-BS06-合并": "A10",
    "GEN-BS06-母公司": "A13",
    "GEN-PL01": "B7",
    "GEN-PL02": "B8",
    "GEN-PL03": "B9",
    "GEN-PL04": "B14",
    "GEN-PL05": "B10",
    "GEN-PL07": "B13",
    "GEN-PL08": "B15",
    "GEN-CF01": "C3",
    "GEN-CF02": "C6",
    "GEN-CF03": "C9",
    "GEN-CF05": "C11",
    "GEN-CF06": "C11",
}

FAMILY_BY_CATEGORY = {
    "股东权益变动表": "equity_movement",
    "管理层讨论与分析": "management_discussion",
    "附注内部": "note_internal",
    "附注↔主表": "note_crosscheck",
    "现金流量表↔资产负债表": "cross_statement",
    "现金流间接法": "indirect_cash_flow",
}


def _statement(category: str) -> str:
    return str(category or "").strip()


def build_catalog() -> dict:
    legacy = json.loads(LEGACY_RULES.read_text(encoding="utf-8"))
    rules_by_id = {item["id"]: item for item in legacy["rules"]}
    by_reference: dict[str, list[dict]] = {}
    for rule_id, reference_id in REFERENCE_BY_LEGACY.items():
        if rule_id not in rules_by_id:
            raise ValueError(f"legacy rule missing: {rule_id}")
        by_reference.setdefault(reference_id, []).append(rules_by_id[rule_id])
    if set(REFERENCE_BY_LEGACY) != set(rules_by_id):
        raise ValueError("every legacy rule must map to one reference item")

    items = []
    for row in load_rules(TEMPLATE):
        reference_id = str(row.get("id") or "").strip()
        category = str(row.get("category") or "").strip()
        implementations = by_reference.get(reference_id, [])
        implementation_status = "implemented" if implementations else "planned"
        roles = []
        legacy_ids = []
        if implementations:
            first = implementations[0]
            roles.append({
                "role": "target",
                "concepts": [str(first["target"])],
                "required": True,
            })
            for index, operand in enumerate(first["operands"], start=1):
                roles.append({
                    "role": f"operand_{index}",
                    "concepts": [str(operand["concept"])],
                    "required": not bool(operand.get("optional")),
                })
            legacy_ids = [str(item["id"]) for item in implementations]
        variants = [{
            "rule_id": str(item["id"]),
            "target": str(item["target"]),
            "operands": [
                {
                    "concept": str(operand["concept"]),
                    "sign": str(operand.get("sign", 1)),
                    "optional": bool(operand.get("optional")),
                }
                for operand in item.get("operands") or []
            ],
            "scopes": [str(value) for value in item.get("scopes") or []],
            "tolerance": str(item.get("tolerance", 0)),
            "formula_display": str(item.get("formula_display") or ""),
        } for item in implementations]
        items.append({
            "reference_id": reference_id,
            "category": category,
            "title": str(row.get("description") or reference_id),
            "applicability": {
                "statement": _statement(category),
                "scope_policy": "same",
                "period_policy": "same",
                "currency_policy": "same",
                "unit_policy": "same",
            },
            "roles": roles,
            "implementation": {
                "status": implementation_status,
                "family": (
                    "legacy_relation" if implementations
                    else FAMILY_BY_CATEGORY.get(category, "main_statement")
                ),
                "legacy_rule_ids": legacy_ids,
                "variants": variants,
            },
        })
    ids = [item["reference_id"] for item in items]
    if len(ids) != 161 or len(set(ids)) != 161:
        raise ValueError(f"expected 161 unique reference ids, got {len(ids)} / {len(set(ids))}")
    return {
        "schema_version": 1,
        "catalog_version": "2026.12.04",
        "description": "161 项范表参考目录；不含样本金额、固定页码或发行人分支",
        "items": items,
    }


def main() -> int:
    payload = build_catalog()
    OUTPUT.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(payload['items'])} items to {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
