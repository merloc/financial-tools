"""Coverage state derived from facts, catalog and produced checks."""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from audit_core.contracts.results import CheckResult, NOTE_RECONCILIATION, NUMERIC_RECONCILIATION
from audit_core.facts import (
    FactCollection,
    MAIN_STATEMENTS,
    summarize_fact_readiness,
)


def build_coverage(collection: FactCollection, catalog: list[dict[str, Any]],
                   checks: Iterable[CheckResult]) -> dict[str, Any]:
    checks = list(checks)
    checked = sum(check.kind in {NUMERIC_RECONCILIATION, NOTE_RECONCILIATION} for check in checks)
    pending_checks = sum(check.conclusion in {"待人工复核", "无法核对"} for check in checks)
    unresolved_catalog = [item["name"] for item in catalog if not item.get("auto")]
    statement_counts = Counter(
        str(fact.evidence.get("statement_type") or "未识别表格") for fact in collection.facts
    )
    references: dict[str, dict[str, Any]] = {}
    for fact in collection.facts:
        reference = str(fact.evidence.get("note_reference") or "").strip()
        if not reference:
            continue
        item = references.setdefault(reference, {
            "note_reference": reference,
            "status": "linked",
            "reason": "",
            "pages": [],
            "fact_ids": [],
        })
        if fact.page is not None and fact.page not in item["pages"]:
            item["pages"].append(fact.page)
        item["fact_ids"].append(fact.id)
    for item in references.values():
        item["pages"] = sorted(item["pages"])
        item["fact_count"] = len(item["fact_ids"])
    note_tables = int((collection.diagnostics.get("statement_coverage") or {}).get("附注") or 0)
    note_checks = sum(check.kind == NOTE_RECONCILIATION for check in checks)
    unsupported = []
    readiness = summarize_fact_readiness(collection.facts)
    if note_tables and not note_checks:
        unsupported.append({
            "name": "附注主表核对",
            "reason": "通用提取器已发现附注表格，但注号级事实绑定和附注合计行尚未完成接管",
            "note_tables": note_tables,
        })
    if not checks:
        reason = "已提取事实，但没有足够的唯一事实组合可执行通用关系"
    elif unsupported:
        reason = "主表关系和同比已由 AmountFact 执行；附注核对尚未接入通用生产链"
    elif pending_checks:
        reason = "仅对语义绑定完整且唯一的事实运行规则；未唯一项保留在候选决策中"
    else:
        reason = "规则、同比和附注检查均只消费 AmountFact"
    return {
        "status": "COVERED" if checks else "FACTS_ONLY",
        "catalog_count": len(catalog),
        "check_count": len(checks),
        "checked_count": checked,
        "pending_count": len(collection.pending) + pending_checks,
        "uncovered": [name for name in unresolved_catalog if name] + [item["name"] for item in unsupported],
        "reason": reason,
        "fact_count": len(collection.facts),
        **readiness,
        "fact_readiness": readiness,
        "pending_fact_count": len(collection.pending),
        "statement_fact_counts": dict(sorted(statement_counts.items())),
        "main_statement_fact_count": sum(
            count for statement, count in statement_counts.items() if statement in MAIN_STATEMENTS
        ),
        "note_table_count": note_tables,
        "note_check_count": note_checks,
        "unsupported": unsupported,
        "observed_statements": [
            {key: item.get(key) for key in ("name", "pages", "years", "periods", "scopes",
                                             "currency", "unit", "facts_count", "auto")}
            for item in catalog
        ],
        "note_coverage": {
            "references": sorted(references.values(), key=lambda item: item["note_reference"]),
        },
        "references": sorted(references.values(), key=lambda item: item["note_reference"]),
    }

