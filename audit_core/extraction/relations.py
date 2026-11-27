"""Evidence-gated generic checks over the shared extraction result."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from .methods import OCR_METHODS


BALANCE_CONCEPTS = ("资产总计", "负债合计", "股东权益合计")

RELATIONS = (
    {
        "rule_id": "BS01", "category": "资产负债表", "statement": "资产负债表",
        "relation": "资产=负债+权益", "target": "资产总计",
        "inputs": (("负债合计", 1), ("股东权益合计", 1)),
        "formula": "资产总计 - 负债合计 - 股东权益合计",
    },
    {
        "rule_id": "BS02", "category": "资产负债表", "statement": "资产负债表",
        "relation": "资产总计=负债及股东权益总计", "target": "资产总计",
        "inputs": (("负债及股东权益总计", 1),),
        "formula": "资产总计 - 负债及股东权益总计",
    },
    {
        "rule_id": "PL01", "category": "利润表", "statement": "利润表",
        "relation": "净利润=利润总额-所得税费用", "target": "五、净利润",
        "inputs": (("利润总额", 1), ("所得税费用", -1)),
        "formula": "五、净利润 - 利润总额 + 所得税费用",
    },
    {
        "rule_id": "CF05", "category": "现金流量表", "statement": "现金流量表",
        "relation": "年末现金=年初现金+现金净增加额", "target": "六、年末现金及现金等价物余额",
        "inputs": (("加：年初现金及现金等价物余额", 1), ("五、现金及现金等价物净增加额", 1)),
        "formula": "期末现金 - 期初现金 - 现金净增加额",
    },
)


def _precision(value):
    return max(0, -value.as_tuple().exponent)


def _group_records(records, pending, rule):
    concepts = {rule["target"], *(name for name, _sign in rule["inputs"])}
    groups = defaultdict(lambda: defaultdict(list))
    pending_keys = set()
    for record in pending:
        if record.get("statement") != rule["statement"] or record.get("standard_concept") not in concepts:
            continue
        pending_keys.add((record.get("period"), record.get("scope"), record.get("currency"), record.get("unit")))
    for record in records:
        if record.get("statement") != rule["statement"] or record.get("standard_concept") not in concepts:
            continue
        key = (record.get("period"), record.get("scope"), record.get("currency"), record.get("unit"))
        groups[key][record["standard_concept"]].append(record)
    for key in pending_keys:
        groups[key]
    return groups


def _missing_reasons(groups, key, rule):
    concepts = groups.get(key, {})
    missing = [concept for concept in [rule["target"], *(name for name, _sign in rule["inputs"])]
               if len(concepts.get(concept, [])) != 1]
    period, scope, currency, unit = key
    if not period:
        missing.append("期间未绑定")
    if scope in ("", "未知"):
        missing.append("口径未绑定")
    if not currency:
        missing.append("币种未绑定")
    if not unit:
        missing.append("金额单位未绑定")
    return missing


def evaluate_relations(records, pending, catalog=None):
    catalog_names = {section.get("name") for section in catalog or []}
    results = []
    for rule in RELATIONS:
        groups = _group_records(records, pending, rule)
        if not groups:
            if rule["statement"] in catalog_names:
                results.append({
                    "rule_id": rule["rule_id"], "category": rule["category"],
                    "relation": rule["relation"], "formula": rule["formula"],
                    "period": "", "scope": "", "currency": "", "unit": "",
                    "status": "not_applicable", "reasons": [rule["target"], *(name for name, _sign in rule["inputs"])],
                    "evidence": [],
                })
            continue
        for key, concepts in groups.items():
            period, scope, currency, unit = key
            missing = _missing_reasons(groups, key, rule)
            if missing:
                results.append({
                    "rule_id": rule["rule_id"], "category": rule["category"],
                    "relation": rule["relation"], "formula": rule["formula"],
                    "period": period or "", "scope": scope or "",
                    "currency": currency or "", "unit": unit or "",
                    "status": "not_applicable", "reasons": missing, "evidence": [],
                })
                continue
            evidence = [concepts[rule["target"]][0]]
            evidence.extend(concepts[name][0] for name, _sign in rule["inputs"])
            target_value = Decimal(evidence[0]["normalized_value"])
            operand_value = sum((sign * Decimal(item["normalized_value"])
                                 for item, (_name, sign) in zip(evidence[1:], rule["inputs"])),
                                Decimal(0))
            difference = target_value - operand_value
            precisions = [_precision(Decimal(item["normalized_value"])) for item in evidence]
            tolerance = Decimal("1.5") * (Decimal(10) ** -min(precisions))
            status = "consistent" if abs(difference) <= tolerance else "inconsistent"
            reasons = []
            # OCR can lose parentheses or read a thousands separator as a
            # decimal point.  A discrepancy therefore remains pending unless
            # the source is a trustworthy text-layer record.
            ocr_source = any(item.get("method") in OCR_METHODS
                             or float(item.get("confidence") or 0) < 0.8 for item in evidence)
            if status == "inconsistent" and ocr_source:
                status = "not_applicable"
                reasons = ["OCR识别结果与关系式不一致，需人工复核原文符号和小数位"]
            results.append({
                "rule_id": rule["rule_id"], "category": rule["category"],
                "relation": rule["relation"], "formula": rule["formula"],
                "period": period, "scope": scope, "currency": currency, "unit": unit,
                "status": status, "difference": str(difference), "tolerance": str(tolerance),
                "reasons": reasons,
                "evidence": [{"id": item["id"], "page": item.get("page"),
                              "raw_amount": item["raw_amount"], "concept": item["standard_concept"],
                              "method": item.get("method", ""), "confidence": item.get("confidence", 0)}
                             for item in evidence],
            })
    return results
