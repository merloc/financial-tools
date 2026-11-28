"""Group recovered table grids into statement sections without audit logic."""
from __future__ import annotations

from collections import Counter

from audit_core.contracts.document import StatementSection, TableGrid


def _dominant(values, default="unknown"):
    present = [value for value in values if value and value != "unknown"]
    return Counter(present).most_common(1)[0][0] if present else default


def build_sections(tables):
    sections = []
    current = None
    for table in tables:
        page = table.page
        can_append = (
            current is not None
            and page is not None
            and current.pages
            and current.pages[-1] is not None
            and page == current.pages[-1] + 1
            and table.statement_type == current.statement_type
        )
        if can_append:
            current.pages.append(page)
            current.table_ids.append(table.id)
            current.periods.extend(item for item in _table_periods(table) if item not in current.periods)
            current.scopes.extend(item for item in _table_scopes(table) if item not in current.scopes)
            current.currency = current.currency or table.currency
            current.unit = current.unit or table.unit
            current.confidence = round((current.confidence + table.confidence) / 2, 3)
            current.evidence.append({"page": page, "table_id": table.id})
            continue
        current = StatementSection(
            statement_type=table.statement_type,
            title=table.title,
            pages=[page] if page is not None else [],
            table_ids=[table.id],
            periods=_table_periods(table),
            scopes=_table_scopes(table),
            currency=table.currency,
            unit=table.unit,
            confidence=table.confidence,
            status="structure_recovered" if table.status == "structure_recovered" else "field_pending",
            reasons=list(table.reasons),
            evidence=[{"page": page, "table_id": table.id, "title": table.title}],
        )
        sections.append(current)
    if sections:
        currency = _dominant([section.currency for section in sections], "")
        unit = _dominant([section.unit for section in sections], "")
        for section in sections:
            section.currency = section.currency or currency
            section.unit = section.unit or unit
    return sections


def _table_periods(table):
    return list(dict.fromkeys(
        str(column.period.get("year"))
        for column in table.columns
        if column.period.get("year")
    ))


def _table_scopes(table):
    return list(dict.fromkeys(
        column.scope for column in table.columns
        if column.scope and column.scope != "unknown"
    ))
