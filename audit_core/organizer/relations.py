"""Execute issuer-neutral configured relations over FactBook selections."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from audit_core.config import load_config
from audit_core.contracts.results import CheckResult, NUMERIC_RECONCILIATION
from audit_core.facts import AmountFact, fact_is_rule_ready

from .fact_book import FactBook, FactKey, FactSelection, period_label

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[2] / "config" / "generic_relation_rules.json"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_relation_rules(path: Path | str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if path:
        rules_path = Path(path)
        try:
            payload = json.loads(rules_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"无法读取通用关系规则：{exc}") from exc
        digest = _digest(rules_path)
    else:
        artifact = load_config("generic_relation_rules")
        rules_path = artifact.path
        payload = artifact.payload
        digest = artifact.sha256
    if payload.get("schema_version") != 1 or not isinstance(payload.get("rules"), list):
        raise ValueError("通用关系规则 schema_version 必须为 1，且 rules 必须是列表")
    rules: list[dict[str, Any]] = []
    for index, item in enumerate(payload["rules"]):
        if not isinstance(item, dict):
            raise ValueError(f"通用关系规则第 {index + 1} 项不是对象")
        required = ("id", "statement", "target", "operands", "description")
        missing = [name for name in required if not item.get(name)]
        if missing:
            raise ValueError(f"通用关系规则第 {index + 1} 项缺少字段：{', '.join(missing)}")
        operands = item.get("operands")
        if not isinstance(operands, list) or not operands:
            raise ValueError(f"通用关系规则 {item['id']} 的 operands 必须非空")
        normalized_operands = []
        for operand in operands:
            if not isinstance(operand, dict) or not operand.get("concept"):
                raise ValueError(f"通用关系规则 {item['id']} 存在无效 operand")
            try:
                sign = Decimal(str(operand.get("sign", 1)))
            except InvalidOperation as exc:
                raise ValueError(f"通用关系规则 {item['id']} 的 operand sign 无效") from exc
            normalized_operands.append({**operand, "sign": sign, "optional": bool(operand.get("optional"))})
        try:
            tolerance = Decimal(str(item.get("tolerance", 0)))
        except InvalidOperation as exc:
            raise ValueError(f"通用关系规则 {item['id']} 的 tolerance 无效") from exc
        rule = dict(item)
        rule["operands"] = normalized_operands
        rule["tolerance"] = tolerance
        rules.append(rule)
    metadata = {
        "path": str(rules_path),
        "sha256": digest,
        "rules_version": str(payload.get("rules_version") or ""),
        "count": len(rules),
    }
    return rules, metadata


def _decimal(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _fact_evidence(fact: AmountFact, *, role: str, statement: str) -> dict[str, Any]:
    evidence = fact.evidence
    return {
        "fact_id": fact.id,
        "role": role,
        "page": fact.page,
        "text": str(evidence.get("source_text") or f"{evidence.get('raw_label', '')} {fact.raw_amount}").strip(),
        "value": fact.raw_amount,
        "normalized_value": _decimal(fact.value),
        "method": fact.method,
        "confidence": fact.confidence,
        "label": str(evidence.get("raw_label") or evidence.get("standard_label") or fact.concept_id),
        "period": period_label(fact.period),
        "table": str(evidence.get("table_title") or evidence.get("table_id") or ""),
        "statement": statement,
    }


def _result_key(source_id: str, display_id: str) -> str:
    return f"{source_id}:{display_id}" if source_id else display_id


def _candidate_dicts(selection: FactSelection) -> list[dict[str, Any]]:
    if selection.reason_code == "CONFIRMED":
        return []
    return [decision.to_dict() for decision in selection.decisions]


def _operand_selections(book: FactBook, rule: dict[str, Any], target_key: FactKey) -> list[FactSelection]:
    return [book.unique(FactKey(
        statement_type=target_key.statement_type,
        scope=target_key.scope,
        period=target_key.period,
        currency=target_key.currency,
        unit=target_key.unit,
        concept_id=str(operand["concept"]),
    ), rule_ready_only=True) for operand in rule["operands"]]


def _build_check(rule: dict[str, Any], target: FactSelection,
                 operands: list[FactSelection], *, source_id: str, source_name: str) -> CheckResult:
    target_fact = target.fact
    statement = str(rule["statement"])
    scope = target_fact.scope if target_fact else target.key.scope
    period = period_label(target_fact.period) if target_fact else "期间未知"
    display_id = f"{rule['id']}-{scope}-{target.key.period}-{target.key.currency}-{target.key.unit}"
    key = _result_key(source_id, display_id)
    formula = str(rule.get("formula_display") or " + ".join(
        str(operand["concept"]) for operand in rule["operands"]))
    missing = [selection.reason_code for selection in operands]
    ambiguous = target.reason_code != "CONFIRMED" or any(
        selection.reason_code == "MULTIPLE_AMOUNT_CANDIDATES" for selection in operands)
    evidence: list[dict[str, Any]] = []
    selected_facts: list[AmountFact] = []
    if target_fact is not None:
        evidence.append(_fact_evidence(target_fact, role="target", statement=statement))
        selected_facts.append(target_fact)
    else:
        for candidate in target.candidates:
            evidence.append(_fact_evidence(candidate, role="target_candidate", statement=statement))
            selected_facts.append(candidate)
    for operand_rule, selection in zip(rule["operands"], operands):
        if selection.fact is not None:
            evidence.append(_fact_evidence(selection.fact, role=f"operand:{operand_rule['concept']}",
                                           statement=statement))
            selected_facts.append(selection.fact)
        else:
            for candidate in selection.candidates:
                evidence.append(_fact_evidence(
                    candidate, role=f"operand_candidate:{operand_rule['concept']}", statement=statement,
                ))
                selected_facts.append(candidate)
    required_missing = any(
        operand.get("optional") is False and selection.fact is None
        for operand, selection in zip(rule["operands"], operands)
    )
    if target_fact is None or required_missing:
        calculated = None
        disclosed = target_fact.value if target_fact is not None else None
        difference = None
        conclusion = "无法核对"
        resolution_status = "MULTIPLE_AMOUNT_CANDIDATES" if ambiguous else "EVIDENCE_INCOMPLETE"
        severity = "—"
    else:
        calculated = sum((operand["sign"] * selection.fact.value
                          for operand, selection in zip(rule["operands"], operands)
                          if selection.fact is not None), Decimal(0))
        disclosed = target_fact.value
        difference = calculated - disclosed
        tolerance = Decimal(str(rule.get("tolerance") or 0))
        conclusion = "一致" if abs(difference) <= tolerance else "不一致"
        resolution_status = "CONFIRMED"
        severity = "中" if conclusion == "不一致" else "—"
    candidates = _candidate_dicts(target) + [item for selection in operands
                                             for item in _candidate_dicts(selection)]
    missing_reasons = [f"{operand['concept']}:{selection.reason_code}"
                       for operand, selection in zip(rule["operands"], operands)
                       if operand.get("optional") is False and selection.reason_code != "CONFIRMED"]
    evidence_facts = [fact.id for fact in selected_facts]
    metadata = {
        "rule_id": rule["id"],
        "reference_id": str(rule.get("reference_id") or ""),
        "calculation": " + ".join(f"{operand['sign']}*{operand['concept']}" for operand in rule["operands"]),
        "tolerance": _decimal(Decimal(str(rule.get("tolerance") or 0))),
        "missing_reasons": missing_reasons,
        "evidence_fact_ids": evidence_facts,
    }
    return CheckResult(
        key=key,
        kind=NUMERIC_RECONCILIATION,
        source_id=source_id,
        source_name=source_name,
        category=statement,
        scope=f"{scope} {period}",
        period=period,
        title=str(rule["description"]),
        description=str(rule["description"]),
        formula=formula,
        calculated=_decimal(calculated) if calculated is not None else None,
        disclosed=_decimal(disclosed) if disclosed is not None else None,
        difference=_decimal(difference) if difference is not None else None,
        conclusion=conclusion,
        severity=severity,
        confidence=min((fact.confidence for fact in selected_facts), default=0.0),
        evidence=evidence,
        section="reconciliation",
        currency=target.key.currency,
        unit=target.key.unit,
        candidates=candidates,
        resolution_status=resolution_status,
        display_id=display_id,
        metadata=metadata,
    )


def evaluate_relations(book: FactBook, rules: Iterable[dict[str, Any]], *,
                       source_id: str, source_name: str,
                       include_unresolved: bool = False
                       ) -> tuple[list[CheckResult], list[Any], list[dict[str, Any]]]:
    checks: list[CheckResult] = []
    gaps: list[dict[str, Any]] = []
    candidate_decisions = []
    seen: set[tuple[str, FactKey]] = set()
    for rule in rules:
        statement = str(rule["statement"])
        target_concept = str(rule["target"])
        for fact in book.facts:
            if not fact_is_rule_ready(fact):
                continue
            if str(fact.evidence.get("statement_type") or "") != statement:
                continue
            key = book.key_for(fact)
            if key.concept_id != target_concept:
                continue
            scopes = {str(scope) for scope in rule.get("scopes") or ()}
            if scopes and str(fact.scope or "unknown") not in scopes:
                continue
            marker = (str(rule["id"]), key)
            if marker in seen:
                continue
            seen.add(marker)
            target = book.unique(key, rule_ready_only=True)
            operands = _operand_selections(book, rule, key)
            candidate_decisions.extend(decision for selection in (target, *operands)
                                       for decision in selection.decisions)
            check = _build_check(rule, target, operands,
                                 source_id=source_id, source_name=source_name)
            if check.conclusion == "无法核对" and not include_unresolved:
                gaps.append({
                    "rule_id": str(rule["id"]),
                    "reference_id": str(rule.get("reference_id") or ""),
                    "scope": str(fact.scope or "unknown"),
                    "period": check.period,
                    "reasons": list(check.metadata.get("missing_reasons") or ()) or [check.resolution_status],
                    "candidate_fact_ids": [item["fact_id"] for item in check.evidence if item.get("fact_id")],
                })
                continue
            checks.append(check)
    return checks, candidate_decisions, gaps

