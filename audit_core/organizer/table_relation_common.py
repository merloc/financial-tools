"""Shared pure helpers for table-relation diagnostics."""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal
from typing import Any, Iterable

from audit_core.facts import MAIN_STATEMENTS, AmountFact

from .fact_book import period_key, period_label


TOTAL_LABELS = {"合计", "合計", "总计", "總計", "总额", "總額"}
SUBTOTAL_LABELS = {"小计", "小計"}
NOTE_STATEMENT = "附注"
DEFAULT_TOLERANCE = Decimal("1")


def compact(value: Any) -> str:
    return re.sub(r"[\s\u1160\uffa0\ufff0\u200b]+", "", str(value or ""))

def decimal_value(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None

def decimal_text(value: Decimal | None) -> str:
    if value is None:
        return ""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"

def stable_id(prefix: str, payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return prefix + "-" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]

def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

def fact_evidence(fact: AmountFact) -> dict[str, Any]:
    return dict(fact.evidence or {})

def fact_statement(fact: AmountFact) -> str:
    return str(fact_evidence(fact).get("statement_type") or "")

def fact_table_id(fact: AmountFact) -> str:
    table_id = str(fact_evidence(fact).get("table_id") or "")
    if table_id:
        return table_id
    return str(fact.source_path[0]) if fact.source_path else ""

def fact_row_index(fact: AmountFact) -> int:
    return to_int(fact_evidence(fact).get("row_index"), 10**9)

def fact_column_index(fact: AmountFact) -> int:
    return to_int(fact_evidence(fact).get("column_index"), -1)

def fact_row_role(fact: AmountFact) -> str:
    evidence = fact_evidence(fact)
    role = str(evidence.get("row_role") or "")
    if role:
        return role
    if fact.measure_role == "note_total":
        return "total"
    if fact.measure_role == "note_subtotal":
        return "subtotal"
    label = compact(evidence.get("raw_label") or fact.concept_id)
    if label in TOTAL_LABELS:
        return "total"
    if label in SUBTOTAL_LABELS:
        return "subtotal"
    return "item"

def is_note_fact(fact: AmountFact) -> bool:
    evidence = fact_evidence(fact)
    context_kind = str(evidence.get("context_kind") or "")
    return (
        fact.source_type == "CITED_NOTE"
        or fact_statement(fact) == NOTE_STATEMENT
        or context_kind in {"note", "note_continuation"}
        or bool(evidence.get("note_title"))
    )

def fact_period_label(fact: AmountFact) -> str:
    return period_label(fact.period)

def fact_period_sort(fact: AmountFact) -> str:
    return period_key(fact.period)

def page_ranges(pages: Iterable[int]) -> list[list[int]]:
    numbers = sorted({int(page) for page in pages if page is not None})
    if not numbers:
        return []
    ranges = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        ranges.append([start, previous])
        start = previous = number
    ranges.append([start, previous])
    return ranges

def ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6) if denominator else 0.0


__all__ = [
    "DEFAULT_TOLERANCE",
    "NOTE_STATEMENT",
    "SUBTOTAL_LABELS",
    "TOTAL_LABELS",
    "compact",
    "decimal_value",
    "decimal_text",
    "stable_id",
    "to_int",
    "fact_evidence",
    "statement_type",
    "table_id",
    "row_index",
    "column_index",
    "row_role",
    "is_note_fact",
    "fact_period_label",
    "fact_period_sort",
    "page_ranges",
    "ratio",
]
