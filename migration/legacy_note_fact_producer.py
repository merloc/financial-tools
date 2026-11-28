"""Temporary note-fact producer backed by the legacy note analyzer.

Only note tables are consumed from ``note_reconciliation.analyze``.  Its
CheckResult dictionaries are intentionally discarded.  DataOrganizer receives
AmountFacts exclusively and performs all selection and checking through
FactBook.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal
from typing import Any

from audit_core.extraction.models import Table, TableCell, TableColumn
from audit_core.facts import AmountFact, Period
from note_reconciliation import analyze as analyze_notes

TOTAL_LABELS = {"合计", "总计", "汇总合计"}
SUBTOTAL_LABELS = {"小计", "其中小计"}
NOTE_STATEMENT = "附注"


def _compact(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).replace("（", "(").replace("）", ")").replace("：", ":")


def _period(column: TableColumn | None) -> Period:
    period = dict(column.period if column else {})
    year = str(period.get("year") or "")
    kind = str(period.get("type") or "")
    restatement = str(period.get("restatement") or "unknown")
    if year and kind == "balance":
        return Period("as_of", as_of=f"{year}-12-31", restatement=restatement)
    if year and kind == "flow":
        return Period("flow", start_date=f"{year}-01-01", end_date=f"{year}-12-31", restatement=restatement)
    return Period("unknown", restatement=restatement)


def _scope(value: str) -> str:
    return {"公司": "母公司", "本公司": "母公司", "合併": "合并"}.get(str(value or ""), str(value or "unknown"))


def _term(terminology, label: str, statement: str | None = None) -> tuple[str, str]:
    if terminology is None or not label:
        return "", ""
    matches = terminology.match(label, statement)
    if len(matches) != 1:
        return "", ""
    return str(matches[0].get("id") or ""), str(matches[0].get("standard_name") or "")


def _role(label: str) -> str:
    compact = _compact(label)
    if compact in TOTAL_LABELS:
        return "note_total"
    if compact in SUBTOTAL_LABELS:
        return "note_subtotal"
    return "note_detail"


def _table_concept(terminology, title: str) -> tuple[str, str]:
    return _term(terminology, title)


def _main_concept_fallback(main_facts: list[AmountFact], note_reference: str,
                           scope: str) -> tuple[str, str]:
    candidates = {
        (fact.concept_id, str(fact.evidence.get("standard_label") or ""))
        for fact in main_facts
        if str(fact.evidence.get("note_reference") or "") == note_reference
        and _scope(fact.scope) == scope
        and fact.concept_id
    }
    return next(iter(candidates)) if len(candidates) == 1 else ("", "")


def _note_tables(source: dict[str, Any]) -> list[Table]:
    return [Table.from_dict(item) for item in source.get("note_tables") or [] if isinstance(item, dict)]


def _fact_from_cell(table: Table, cell: TableCell, *, title_concept: tuple[str, str],
                    note_reference: str, entity: str, document_sha256: str,
                    currency: str, unit: str, terminology) -> AmountFact | None:
    if cell.value is None:
        return None
    column = table.columns[cell.column] if 0 <= cell.column < len(table.columns) else None
    role = _role(cell.label)
    label_concept = _term(terminology, cell.label)
    if role in {"note_total", "note_subtotal"} and title_concept[0]:
        concept_id, standard_label = title_concept
    elif label_concept[0]:
        concept_id, standard_label = label_concept
    else:
        concept_id, standard_label = f"note_raw:{_compact(cell.label)}", ""
    headers = list(column.headers) if column else []
    return AmountFact(
        id=f"NFACT-{table.id}-{cell.row}-{cell.column}",
        document_sha256=document_sha256,
        raw_amount=cell.raw_text,
        value=cell.value,
        page=cell.page or table.page,
        location=f"note-table:{table.id}:row:{cell.row}:column:{cell.column}",
        entity=entity or "unknown",
        scope=_scope(column.scope if column else "unknown"),
        concept_id=concept_id,
        period=_period(column),
        measure_role=role,
        currency=column.currency if column and column.currency else currency,
        unit=column.unit if column and column.unit else unit,
        source_type="CITED_NOTE",
        source_path=tuple(table.note_path),
        method=cell.method or table.source_method,
        confidence=cell.confidence,
        evidence={
            "raw_label": cell.label,
            "standard_label": standard_label,
            "statement_type": NOTE_STATEMENT,
            "table_id": table.id,
            "table_title": table.title,
            "row_index": cell.row,
            "column_index": cell.column,
            "column_headers": headers,
            "restatement": str((column.period if column else {}).get("restatement") or "unknown"),
            "note_reference": note_reference,
            "bbox": list(cell.bbox) if cell.bbox else None,
            "source_text": f"{cell.label} {cell.raw_text}".strip(),
            "page_method": table.source_method,
            "note_path": list(table.note_path),
        },
    )


def _link_components(facts: list[AmountFact]) -> None:
    """Attach structural component groups to subtotal/total facts.

    Grouping uses table id, value column, row order and explicit total/subtotal
    labels only.  It never compares amounts.
    """
    by_table_column: dict[tuple[str, int], list[AmountFact]] = defaultdict(list)
    for fact in facts:
        if fact.measure_role in {"note_total", "note_subtotal", "note_detail"}:
            by_table_column[(str(fact.evidence.get("table_id") or ""), int(fact.evidence.get("column_index") or 0))].append(fact)
    for group in by_table_column.values():
        group.sort(key=lambda fact: int(fact.evidence.get("row_index") or 0))
        detail_pool: list[AmountFact] = []
        subtotal_pool: list[AmountFact] = []
        for fact in group:
            if fact.measure_role == "note_detail":
                detail_pool.append(fact)
                continue
            if fact.measure_role == "note_subtotal":
                fact.evidence["component_fact_ids"] = [item.id for item in detail_pool]
                subtotal_pool.append(fact)
                detail_pool = []
                continue
            if fact.measure_role == "note_total":
                has_adjustment = any(
                    _compact(item.evidence.get("raw_label")).startswith(("减:", "加:"))
                    for item in detail_pool
                )
                components = subtotal_pool if len(subtotal_pool) >= 2 and not has_adjustment else detail_pool
                fact.evidence["component_fact_ids"] = [item.id for item in components]
                detail_pool = []
                subtotal_pool = []


def _bbox_distance(fact: AmountFact, evidence: dict[str, Any]) -> float | None:
    if fact.page != evidence.get("page"):
        return None
    left = fact.evidence.get("bbox")
    right = evidence.get("bbox")
    if not left or not right:
        return None
    try:
        return sum(abs(float(a) - float(b)) for a, b in zip(left, right))
    except (TypeError, ValueError):
        return None


def _find_fact(facts: list[AmountFact], evidence: dict[str, Any]) -> AmountFact | None:
    found = _find_facts(facts, evidence)
    return found[0] if len(found) == 1 else None


def _find_facts(facts: list[AmountFact], evidence: dict[str, Any]) -> list[AmountFact]:
    candidates = [(distance, fact) for fact in facts
                  if (distance := _bbox_distance(fact, evidence)) is not None]
    if candidates:
        nearby = [fact for distance, fact in candidates if distance <= 3.0]
        text = str(evidence.get("value") or evidence.get("text") or "")
        value_matches = [fact for fact in nearby if fact.raw_amount in text]
        if value_matches:
            return value_matches
        if nearby:
            return [min(candidates, key=lambda item: item[0])[1]]
    page = evidence.get("page")
    label = _compact(evidence.get("label"))
    text = str(evidence.get("value") or evidence.get("text") or "")
    return [fact for fact in facts
            if fact.page == page
            and _compact(fact.evidence.get("raw_label")) == label
            and fact.raw_amount in text]


def _find_main_fact(main_facts: list[AmountFact], evidence: dict[str, Any],
                    note_reference: str) -> AmountFact | None:
    exact = _find_fact(main_facts, evidence)
    if exact is not None:
        return exact
    text = str(evidence.get("value") or evidence.get("text") or "")
    scope = _scope(str(evidence.get("scope") or "unknown"))
    year_match = re.search(r"20\d{2}", str(evidence.get("period") or ""))
    year = year_match.group(0) if year_match else ""
    candidates = [
        fact for fact in main_facts
        if str(fact.evidence.get("note_reference") or "") == note_reference
        and _scope(fact.scope) == scope
        and fact.raw_amount in text
        and (not year or str(fact.period.as_of or fact.period.end_date or fact.period.start_date)[:4] == year)
    ]
    if len(candidates) == 1:
        return candidates[0]
    page = evidence.get("page")
    page_candidates = [
        fact for fact in main_facts
        if fact.page == page
        and _scope(fact.scope) == scope
        and fact.raw_amount in text
        and (not year or str(fact.period.as_of or fact.period.end_date or fact.period.start_date)[:4] == year)
    ]
    if len(page_candidates) == 1:
        return page_candidates[0]
    reference_candidates = [
        fact for fact in main_facts
        if str(fact.evidence.get("note_reference") or "") == note_reference
        and fact.raw_amount in text
    ]
    return reference_candidates[0] if len(reference_candidates) == 1 else None


def _promote_selected_facts(facts: list[AmountFact], main_facts: list[AmountFact],
                            note_results: list[dict[str, Any]]) -> tuple[list[AmountFact], int, int]:
    """Use legacy note-row locations as fact metadata, never as conclusions."""
    by_id = {fact.id: fact for fact in facts}
    note_links = 0
    note_sums = 0
    for result in note_results:
        engine = str(result.get("engine") or "")
        evidence = list(result.get("evidence") or [])
        if engine == "附注主表核对" and evidence:
            note_fact = _find_fact(facts, evidence[-1])
            if note_fact is None:
                continue
            note_reference = str(note_fact.evidence.get("note_reference") or "")
            main_fact = (_find_main_fact(main_facts, evidence[0], note_reference)
                         if len(evidence) > 1 else None)
            current_note = by_id.get(note_fact.id, note_fact)
            concept_id = main_fact.concept_id if main_fact else current_note.concept_id
            evidence_data = dict(current_note.evidence)
            evidence_data["legacy_note_selection"] = "main_link"
            trace = dict(result.get("comparison_trace") or {})
            if main_fact is not None:
                links = list(evidence_data.get("note_links") or [])
                links.append({
                    "result_id": str(result.get("id") or ""),
                    "main_fact_id": main_fact.id,
                    "source_multiplier": str(trace.get("source_multiplier") or "1"),
                    "presentation_rule": str(trace.get("presentation_rule") or ""),
                })
                evidence_data["note_links"] = links
            by_id[note_fact.id] = replace(
                current_note,
                concept_id=concept_id,
                scope=main_fact.scope if main_fact else current_note.scope,
                period=main_fact.period if main_fact else current_note.period,
                currency=main_fact.currency if main_fact else current_note.currency,
                unit=main_fact.unit if main_fact else current_note.unit,
                measure_role="note_total",
                evidence=evidence_data,
            )
            note_links += 1
        elif engine == "附注内部勾稽" and len(evidence) >= 3:
            total_facts = _find_facts(facts, evidence[-1])
            component_candidates = [_find_facts(facts, item) for item in evidence[:-1]]
            if not total_facts or any(not items for items in component_candidates):
                continue
            for total_fact in total_facts:
                column_index = int(total_fact.evidence.get("column_index") or 0)
                component_facts = [fact for items in component_candidates for fact in items
                                   if int(fact.evidence.get("column_index") or 0) == column_index]
                if len(component_facts) < 2:
                    continue
                for component in component_facts:
                    current_component = by_id.get(component.id, component)
                    data = dict(current_component.evidence)
                    data["legacy_note_selection"] = "internal_component"
                    by_id[component.id] = replace(current_component, measure_role="note_subtotal", evidence=data)
                current_total = by_id.get(total_fact.id, total_fact)
                total_data = dict(current_total.evidence)
                total_data["legacy_note_selection"] = "internal_total"
                total_data["component_fact_ids"] = [item.id for item in component_facts]
                by_id[total_fact.id] = replace(current_total, measure_role="note_total", evidence=total_data)
                note_sums += 1
    return [by_id[fact.id] for fact in facts], note_links, note_sums


def produce_note_facts(*, pages, source, meta, terminology, main_facts=(), note_rules=None,
                       presentation_rules=None) -> tuple[list[AmountFact], dict[str, Any]]:
    """Run the legacy note analyzer and project only its note tables to facts."""
    note_catalog, note_results = analyze_notes(
        pages, source, meta, terminology, note_rules, presentation_rules,
    )
    tables = _note_tables(source)
    currency = str(meta.get("profile_currency") or "")
    unit = str(meta.get("profile_unit") or "")
    entity = str(meta.get("company") or source.get("company") or "unknown")
    document_sha256 = str(source.get("sha256") or (source.get("diagnostics") or {}).get("input", {}).get("sha256") or "")
    main_facts = list(main_facts)
    facts: list[AmountFact] = []
    for table in tables:
        note_reference = str(table.note_path[0]) if table.note_path else ""
        title_concept = _table_concept(terminology, table.title)
        table_scope = next((_scope(column.scope) for column in table.columns
                            if column.scope not in {"", "unknown"}), "unknown")
        if not title_concept[0]:
            title_concept = _main_concept_fallback(main_facts, note_reference, table_scope)
        table_facts: list[AmountFact] = []
        for cell in table.cells:
            fact = _fact_from_cell(
                table, cell, title_concept=title_concept, note_reference=note_reference,
                entity=entity, document_sha256=document_sha256,
                currency=currency, unit=unit, terminology=terminology,
            )
            if fact is not None:
                table_facts.append(fact)
        by_column: dict[int, list[AmountFact]] = defaultdict(list)
        for fact in table_facts:
            if fact.measure_role == "note_total":
                by_column[int(fact.evidence.get("column_index") or 0)].append(fact)
        for totals in by_column.values():
            totals.sort(key=lambda fact: int(fact.evidence.get("row_index") or 0))
            for total in totals[:-1]:
                index = table_facts.index(total)
                table_facts[index] = replace(total, measure_role="note_subtotal")
        facts.extend(table_facts)
    # Start from physical note cells, then promote only rows selected by the
    # legacy locator into explicit note totals/subtotals.  The legacy status,
    # difference and conclusion are never copied.
    facts = [replace(fact, measure_role="note_detail") for fact in facts]
    facts, selected_links, selected_sums = _promote_selected_facts(facts, main_facts, note_results)
    selected_total_groups: dict[tuple[Any, ...], list[str]] = defaultdict(list)
    for fact in facts:
        if fact.evidence.get("legacy_note_selection") == "main_link":
            key = (fact.evidence.get("note_reference"), fact.scope, fact.period, fact.currency,
                   fact.unit, fact.concept_id)
            selected_total_groups[key].append(fact.id)
    duplicate_selected_keys = sum(1 for ids in selected_total_groups.values() if len(ids) > 1)
    linked_main_count = sum(len(fact.evidence.get("note_links") or [])
                            for fact in facts if fact.evidence.get("legacy_note_selection") == "main_link")
    diagnostics = {
        "producer": "legacy_note_fact_producer",
        "temporary": True,
        "note_catalog_count": len(note_catalog),
        "discarded_legacy_note_check_count": len(note_results),
        "note_table_count": len(tables),
        "note_fact_count": len(facts),
        "selected_note_link_fact_count": selected_links,
        "selected_note_internal_fact_count": selected_sums,
        "selected_note_total_count": sum(len(ids) for ids in selected_total_groups.values()),
        "selected_note_duplicate_key_count": duplicate_selected_keys,
        "linked_main_fact_count": linked_main_count,
        "unlinked_selected_note_link_count": max(0, selected_links - linked_main_count),
        "boundary": "LEGACY NOTE ANALYZER -> note AmountFact only; checks are regenerated by DataOrganizer",
    }
    return facts, diagnostics

