"""Evidence-based presentation and unit conversion after source selection."""
from __future__ import annotations

import re
import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .facts import AmountFact, CONFLICT, MATCH, UNKNOWN, _constraint
from .units import UNIT_FACTORS, units_convertible


def load_presentation_rules(path: Path):
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    if data.get("schema_version") != 1 or not isinstance(data.get("rules"), list):
        raise ValueError("列示规则 schema 无效")
    ids = set()
    for rule in data["rules"]:
        required = {"id", "version", "statement", "main_label_pattern", "note_title_pattern",
                    "source_role", "target_role", "source_multiplier", "evidence"}
        if set(rule) != required or rule["id"] in ids or not rule["statement"] or not rule["evidence"]:
            raise ValueError("列示规则存在重复或缺失字段")
        ids.add(rule["id"])
        if Decimal(rule["source_multiplier"]) not in (Decimal(-1), Decimal(1)):
            raise ValueError("列示方向仅支持 1 或 -1")
        re.compile(rule["main_label_pattern"])
        re.compile(rule["note_title_pattern"])
    return data["rules"], {"version": data["rules_version"], "sha256": hashlib.sha256(raw).hexdigest(),
                           "path": str(path)}


def select_presentation_rule(rules, statement, main_label, note_title):
    if re.match(r"^(?:减|減)[：:]?", main_label):
        return None
    matched = [rule for rule in rules if statement in rule["statement"]
               and re.fullmatch(rule["main_label_pattern"], main_label)
               and re.fullmatch(rule["note_title_pattern"], note_title)]
    if len(matched) > 1:
        raise ValueError("列示规则条件冲突：" + ", ".join(rule["id"] for rule in matched))
    return matched[0] if matched else None


@dataclass(frozen=True)
class PresentationRule:
    id: str
    version: str
    concept_id: str
    source_role: str
    target_role: str
    source_multiplier: Decimal
    evidence_key: str
    evidence_value: str

    def applicable(self, main: AmountFact, source: AmountFact) -> bool:
        return (main.concept_id == source.concept_id == self.concept_id
                and main.measure_role == self.target_role and source.measure_role == self.source_role
                and source.evidence.get(self.evidence_key) == self.evidence_value)


def _rounding_step(fact: AmountFact) -> Decimal | None:
    token = fact.raw_amount.strip().replace(",", "")
    if token.startswith("(") and token.endswith(")"):
        token = token[1:-1]
    token = token.lstrip("+-−")
    if not re.fullmatch(r"\d+(?:\.\d+)?", token):
        return None
    places = len(token.partition(".")[2]) if "." in token else 0
    factor = UNIT_FACTORS.get(fact.unit)
    return factor * Decimal(10) ** -places if factor is not None else None


def compare_facts(main: AmountFact, source: AmountFact, rules: list[PresentationRule] = ()) -> dict:
    checks = {"document": _constraint(main.document_sha256, source.document_sha256),
              "entity": _constraint(main.entity, source.entity),
              "scope": _constraint(main.scope, source.scope),
              "concept": _constraint(main.concept_id, source.concept_id),
              "period": main.period.compatible(source.period),
              "currency": _constraint(main.currency, source.currency)}
    raw_difference = main.value - source.value
    trace = {"main_fact_id": main.id, "source_fact_id": source.id,
             "main_raw": main.raw_amount, "source_raw": source.raw_amount,
             "main_value": str(main.value), "source_value": str(source.value),
             "raw_difference": str(raw_difference), "comparability": checks,
             "rule_id": None, "source_multiplier": "1", "unit_factor": None,
             "normalized_main": None, "normalized_source": None,
             "normalized_difference": None, "tolerance": None,
             "status": "NOT_COMPARABLE", "reason": None}
    if CONFLICT in checks.values() or UNKNOWN in checks.values():
        trace["reason"] = "COMPARABILITY_CONFLICT" if CONFLICT in checks.values() else "COMPARABILITY_UNBOUND"
        return trace
    main_factor, source_factor = UNIT_FACTORS.get(main.unit), UNIT_FACTORS.get(source.unit)
    if main_factor is None or source_factor is None or not units_convertible(main.unit, source.unit):
        trace["reason"] = "UNIT_NOT_BOUND"
        return trace
    applicable = [rule for rule in rules if rule.applicable(main, source)]
    if len(applicable) > 1:
        trace["reason"] = "PRESENTATION_RULE_CONFLICT"
        return trace
    rule = applicable[0] if applicable else None
    multiplier = rule.source_multiplier if rule else Decimal(1)
    left, right = main.value * main_factor, source.value * source_factor * multiplier
    difference = left - right
    step_left, step_right = _rounding_step(main), _rounding_step(source)
    if step_left is None or step_right is None:
        trace["reason"] = "PRECISION_NOT_BOUND"
        return trace
    tolerance = (step_left + step_right) / 2
    trace.update({"rule_id": rule.id if rule else None, "source_multiplier": str(multiplier),
                  "unit_factor": str(source_factor / main_factor),
                  "normalized_main": str(left), "normalized_source": str(right),
                  "normalized_difference": str(difference), "tolerance": str(tolerance)})
    if abs(difference) <= tolerance:
        trace["status"] = "MATCHED_AFTER_PRESENTATION_MAPPING" if rule and multiplier != 1 else "MATCHED"
    elif not rule and left * right < 0 and abs(left + right) <= tolerance:
        trace["status"] = "SIGN_CONVENTION_DIFFERENCE"
    else:
        trace["status"] = "DIFFERENT"
    return trace
