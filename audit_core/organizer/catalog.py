"""Build a statement catalog exclusively from AmountFact groups."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable

from audit_core.facts import AmountFact

from .fact_book import period_sort_value

STATEMENT_ORDER = {
    "资产负债表": 0,
    "利润表": 1,
    "收入表": 2,
    "全面收入表": 3,
    "现金流量表": 4,
    "股东权益变动表": 5,
    "附注": 6,
    "未识别表格": 7,
}


def _sort_statement(name: str) -> tuple[int, str]:
    return STATEMENT_ORDER.get(name, 8), name


def build_catalog(facts: Iterable[AmountFact], *, checks: Iterable[object] = ()) -> list[dict]:
    groups: dict[tuple[str, str, str, str], list[AmountFact]] = defaultdict(list)
    for fact in facts:
        statement = str(fact.evidence.get("statement_type") or "未识别表格")
        groups[(statement, fact.scope or "unknown", fact.currency or "", fact.unit or "")].append(fact)

    checks_by_category: Counter[str] = Counter()
    for check in checks:
        category = str(getattr(check, "category", "") or "")
        if category:
            checks_by_category[category] += 1

    catalog: list[dict] = []
    for (statement, scope, currency, unit), group in groups.items():
        periods = sorted({period_sort_value(fact.period) for fact in group if period_sort_value(fact.period)})
        years = sorted({period[:4] for period in periods})
        pages = sorted({fact.page for fact in group if fact.page is not None})
        titles = [str(fact.evidence.get("table_title") or "") for fact in group]
        title = next((item for item in titles if item), statement)
        columns = [
            {"period": period, "scope": scope, "currency": currency, "unit": unit}
            for period in periods
        ]
        check_count = checks_by_category.get(statement, 0)
        catalog.append({
            "name": statement,
            "raw_title": title,
            "pages": pages,
            "years": years,
            "periods": periods,
            "scopes": [scope],
            "columns": columns,
            "currency": currency,
            "unit": unit,
            "confidence": round(max((fact.confidence for fact in group), default=0.0), 3),
            "facts_count": len(group),
            "executable_rules": check_count,
            "auto": check_count > 0,
            "coverage_status": "covered" if check_count else "facts_only",
            "evidence": [{
                "fact_id": fact.id,
                "page": fact.page,
                "table_id": fact.evidence.get("table_id"),
                "table_title": fact.evidence.get("table_title"),
            } for fact in group[:3]],
        })
    return sorted(catalog, key=lambda item: (_sort_statement(item["name"]), item["scopes"][0],
                                              item["currency"], item["unit"]))

