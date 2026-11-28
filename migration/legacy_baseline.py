"""Legacy issuer-analysis baseline and compatibility helpers.

None of these functions participate in the production DataOrganizer chain.
They are retained only for historical regression comparisons and old task
projection tests.
"""
from __future__ import annotations

import ast
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from analysis_engine import analyze
from report_adapters import MOVEMENT_ENGINE, analyze as analyze_adapted
from report_profiles import analyzer_for_company, money_defaults_for_company, profile_for_company

from audit_core.contracts.results import ProcessingContext
from audit_core.extraction.models import Table
from audit_core.extraction.note_tree import NoteNode
from audit_core.facts import AmountFact, CandidateDecision
from audit_core.reconciliation import build_acquisition_result, build_reconciliation_result
from migration.legacy_result_adapter import LegacyIssuerResultProducer


def number(value):
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("，", "").replace(" ", "")
    if text in ("", "—", "-", "–", "不适用"):
        return None
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def arithmetic(expression):
    """Only evaluate a literal numeric expression, never spreadsheet text or names."""
    text = str(expression or "").replace("，", ",").replace("−", "-").strip()
    text = re.sub(r"(?<![\d.])\((\d[\d,]*(?:\.\d+)?)\)", r"(-\1)", text)
    text = text.replace(",", "")
    if not re.fullmatch(r"[\d\s.()+\-*/]+", text) or not text:
        return None
    try:
        tree = ast.parse(text, mode="eval")

        def calc(node):
            if isinstance(node, ast.Expression):
                return calc(node.body)
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                return Decimal(str(node.value))
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                value = calc(node.operand)
                return value if isinstance(node.op, ast.UAdd) else -value
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                left, right = calc(node.left), calc(node.right)
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                return left / right
            raise ValueError("unsupported expression")

        return calc(tree)
    except (SyntaxError, ValueError, ZeroDivisionError, InvalidOperation):
        return None


def engine_for_company(company):
    return analyzer_for_company(company)


def evidence_index(pages):
    index = defaultdict(list)
    pattern = re.compile(
        r"(?<![\d.])\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?|(?<![\d.])-?\d+(?:\.\d+)?"
    )
    for page in pages:
        for line in page["text"].splitlines():
            line = line.strip()
            if not line:
                continue
            for match in pattern.finditer(line):
                value = number(match.group())
                if value is None:
                    continue
                key = str(value.normalize())
                if len(index[key]) < 30:
                    index[key].append({
                        "page": page["page"],
                        "text": line[:300],
                        "value": match.group(),
                        "confidence": page["confidence"],
                        "method": page["method"],
                    })
    return index


def evaluate(rule, index, source, meta):
    expected = number(rule["expected_disclosed"])
    calculated = arithmetic(rule["formula"])
    expected_calc = number(rule["expected_calculated"])
    arithmetic_difference = (
        str(calculated - expected_calc)
        if calculated is not None and expected_calc is not None
        else None
    )
    hits = index.get(str(expected.normalize()), []) if expected is not None else []
    confidence = max((hit["confidence"] for hit in hits), default=0)
    status = "待人工复核" if hits else "无法提取"
    profile = profile_for_company(meta.get("company", ""))
    rule_years = re.findall(r"20\d{2}", str(rule.get("scope", "")))
    if not profile or profile.engine != "xinhua_legacy":
        status = "不适用"
    elif rule_years and meta.get("year") and meta["year"] not in rule_years:
        status = "不适用"
    return {
        "id": rule["id"], "category": rule["category"], "scope": rule["scope"],
        "description": rule["description"], "formula": rule["formula"],
        "template_calculated": rule["expected_calculated"],
        "template_disclosed": rule["expected_disclosed"],
        "template_status": rule["expected_status"], "template_note": rule["note"],
        "severity": rule["severity"],
        "calculated": str(calculated) if calculated is not None else None,
        "arithmetic_difference": arithmetic_difference, "status": status,
        "source_id": source["id"], "source_name": source["name"],
        "evidence": hits[:5], "evidence_count": len(hits),
        "confidence": confidence, "review": None,
    }


def analysis_section(result):
    return "reasonableness" if result.get("engine") == MOVEMENT_ENGINE else "reconciliation"


def filtered(task, query):
    results = [result for source in task["files"] for result in source.get("results", [])]
    section = query.get("section", [""])[0]
    if section:
        results = [result for result in results if analysis_section(result) == section]
    for field in ("status", "category", "severity", "source_id", "scope"):
        selected = query.get(field, [""])[0]
        if selected:
            results = [
                result for result in results
                if str(result.get(field, "")) == selected
            ]
    search = query.get("q", [""])[0].strip().lower()
    if search:
        results = [
            result for result in results
            if search in " ".join(str(result.get(key, "")) for key in (
                "id", "description", "scope", "source_name", "template_note",
            )).lower()
        ]
    return results


def generic_relation_result(relation, extracted, source):
    by_id = {
        record["id"]: record
        for record in extracted["extractions"] + extracted["pending_items"]
    }
    evidence = []
    for item in relation.get("evidence", []):
        record = by_id.get(item["id"])
        if record:
            evidence.append({
                "page": record.get("page"),
                "text": record.get("evidence", {}).get("text", ""),
                "method": record.get("method", ""),
                "confidence": record.get("confidence", 0),
                "label": record.get("standard_concept", ""),
                "value": record.get("raw_amount", ""),
                "period": record.get("period", ""),
                "table": record.get("statement", ""),
            })
    status = {"consistent": "一致", "inconsistent": "不一致", "not_applicable": "无法提取"}.get(
        relation["status"], "待人工复核"
    )
    rule_id = relation.get("rule_id") or "GEN-BALANCE"
    return {
        "id": rule_id + "-" + "-".join(
            str(relation.get(key) or "unknown")
            for key in ("period", "scope", "currency", "unit")
        ),
        "engine": "通用结构关系",
        "category": relation.get("category", "资产负债表"),
        "scope": relation.get("scope", ""),
        "description": relation["relation"],
        "formula": relation.get("formula", "资产总计 - 负债合计 - 股东权益合计"),
        "calculated": relation.get("difference"),
        "disclosed": "0" if relation.get("difference") is not None else None,
        "arithmetic_difference": relation.get("difference"),
        "template_calculated": None, "template_disclosed": None,
        "template_status": "",
        "template_note": "；".join(relation.get("reasons", []))
        or ("容差：" + str(relation.get("tolerance", "")) if relation.get("tolerance") else ""),
        "status": status, "severity": "中" if status == "不一致" else "—",
        "source_id": source["id"], "source_name": source["name"],
        "currency": relation.get("currency", ""), "unit": relation.get("unit", ""),
        "period": relation.get("period", ""), "evidence": evidence,
        "evidence_count": len(evidence), "review": None,
    }


def source_money_defaults(source, category=""):
    items = source.get("catalog", [])
    matching = [item for item in items if not category or item.get("name") == category]
    for item in matching + [item for item in items if item not in matching]:
        currency = item.get("currency") or ""
        unit = item.get("unit") or ""
        if currency or unit:
            profile_currency, profile_unit = money_defaults_for_company(source.get("company", ""))
            return currency or profile_currency, unit or profile_unit
    return money_defaults_for_company(source.get("company", ""))


def domain_objects(source):
    facts = [AmountFact.from_dict(item) for item in source.get("amount_facts", source.get("facts", []))]
    decisions = []
    for item in source.get("candidate_decisions", []):
        if "fact_id" in item:
            decisions.append(CandidateDecision.from_dict(item))
        else:
            decisions.append(CandidateDecision(
                str(item.get("candidate_id") or item.get("fact_id") or ""),
                dict(item.get("constraints") or {}),
                tuple(item.get("reasons") or ()),
                bool(item.get("selected") or item.get("status") == "complete"),
            ))
    nodes = [NoteNode.from_dict(item) for item in source.get("note_tree", [])]
    tables = [Table.from_dict(item) for item in source.get("note_tables", [])]
    return facts, decisions, nodes, tables


def attach_reconciliation_result(
    source,
    checks,
    *,
    acquisition=False,
    catalog=None,
    note_catalog=None,
    note_checks=None,
    previous_reviews=None,
    application_version="",
):
    canonical_checks: list[dict[str, Any]] = [] if acquisition else list(checks or [])
    facts, decisions, nodes, tables = domain_objects(source)
    envelope = LegacyIssuerResultProducer().produce(
        ProcessingContext(
            task_id=str(source.get("task_id") or ""),
            source=source,
            stage=str(source.get("stage") or "reconciliation"),
            catalog=list(catalog if catalog is not None else source.get("catalog") or []),
            checks=canonical_checks,
            note_catalog=list(note_catalog or []),
            note_checks=list(note_checks or []),
            facts=[fact.to_dict() for fact in facts],
            coverage={},
            diagnostics=dict(source.get("diagnostics") or {}),
            metadata={"application_version": application_version},
            previous_reviews=previous_reviews or (),
        )
    )
    source["result_envelope"] = envelope.to_dict()
    source["review_decisions"] = [review.to_dict() for review in envelope.reviews]
    source["catalog"] = list(envelope.catalog)
    source["results"] = envelope.compatibility_results()
    facts = [AmountFact.from_dict(item) for item in envelope.facts]
    if acquisition:
        result = build_acquisition_result(
            source, facts=facts, candidate_decisions=decisions,
            note_nodes=nodes, tables=tables, generated_version=application_version,
        )
    else:
        result = build_reconciliation_result(
            source, source["results"], facts=facts,
            candidate_decisions=decisions, note_nodes=nodes, tables=tables,
            generated_version=application_version,
        )
    source["reconciliation_result"] = result.to_dict()
    return result


__all__ = [
    "analysis_section",
    "analyze",
    "analyze_adapted",
    "arithmetic",
    "attach_reconciliation_result",
    "engine_for_company",
    "evaluate",
    "evidence_index",
    "filtered",
    "generic_relation_result",
    "number",
    "source_money_defaults",
]
