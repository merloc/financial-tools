"""Project recovered table cells into AmountFact or explicit pending evidence."""
from __future__ import annotations

from audit_core.facts import AmountFact, Period

from audit_core.contracts.document import AmountCell, PendingAmount, TableGrid

LOW_CONFIDENCE_THRESHOLD = 0.75


def _period_object(period):
    year = str((period or {}).get("year") or "")
    kind = str((period or {}).get("kind") or "unknown")
    restatement = str((period or {}).get("restatement") or "unknown")
    if kind == "as_of" and year:
        return Period("as_of", as_of=f"{year}-12-31", restatement=restatement)
    if kind == "flow" and year:
        return Period("flow", start_date=f"{year}-01-01", end_date=f"{year}-12-31",
                      restatement=restatement)
    return Period("unknown", restatement=restatement)


def _match_concept(terminology, label, statement, industry):
    if terminology is None or not label:
        return "", "", ["concept_unknown"]
    try:
        candidates = terminology.match(label, statement if statement != "未知表格" else None, industry)
    except (AttributeError, TypeError, ValueError):
        return "", "", ["concept_unknown"]
    if not candidates:
        return "", "", ["concept_unknown"]
    if len(candidates) > 1:
        return "", "", ["concept_ambiguous"]
    winner = candidates[0]
    return str(winner.get("id") or ""), str(winner.get("standard_name") or ""), []


def amount_cells_from_table(table, terminology=None, industry=""):
    cells, pending = [], []
    for row in table.rows:
        for grid_cell in row.cells:
            column = table.columns[grid_cell.column] if 0 <= grid_cell.column < len(table.columns) else None
            concept_id, concept_name, concept_reasons = _match_concept(
                terminology, row.label, table.statement_type, industry
            )
            reasons = list(grid_cell.reasons)
            if table.statement_type == "未知表格":
                reasons.append("statement_title_unbound")
            reasons.extend(concept_reasons)
            if column is None:
                reasons.append("column_alignment_uncertain")
            else:
                if not column.period.get("year"):
                    reasons.append("period_unbound")
                if column.scope in ("", "unknown"):
                    reasons.append("scope_unbound")
                if not column.currency:
                    reasons.append("currency_unbound")
                if not column.unit:
                    reasons.append("unit_unbound")
            if grid_cell.amount_kind in ("invalid", "missing", "dash"):
                reasons.append("invalid_amount")
            if grid_cell.confidence and grid_cell.confidence < LOW_CONFIDENCE_THRESHOLD:
                reasons.append("low_confidence")
            if table.evidence and table.evidence[0].get("source_conflict"):
                reasons.append("source_conflict")
            reasons = list(dict.fromkeys(reasons))
            value = grid_cell.normalized_value
            status = "bound" if not reasons else "review_required"
            cell = AmountCell(
                table_id=table.id, row=row.index, column=grid_cell.column,
                label=row.label, raw_amount=grid_cell.raw_text, value=value,
                page=grid_cell.page if grid_cell.page is not None else table.page,
                bbox=grid_cell.bbox,
                period=dict(column.period) if column else {},
                scope=column.scope if column else "unknown",
                currency=column.currency if column else "",
                unit=column.unit if column else "",
                role=(column.role if column and column.role.startswith("equity_component:") else "reported_amount"),
                concept_id=concept_id, concept_name=concept_name,
                method=grid_cell.method or table.source_method,
                confidence=grid_cell.confidence or table.confidence,
                status=status, reasons=reasons,
            )
            cells.append(cell)
            if status != "bound":
                pending.append(PendingAmount(
                    table_id=table.id, page=cell.page, row=row.index, column=cell.column,
                    label=row.label, raw_amount=grid_cell.raw_text, reasons=reasons,
                    bbox=grid_cell.bbox, method=cell.method, confidence=cell.confidence,
                    evidence={
                        "table_title": table.title, "statement_type": table.statement_type,
                        "column_headers": list(column.header_texts) if column else [],
                        "period": dict(column.period) if column else {},
                        "scope": column.scope if column else "unknown",
                        "header_status": column.status if column else "column_unbound",
                    },
                ))
    return cells, pending


def facts_from_cells(cells, document_sha256, entity=""):
    facts = []
    for cell in cells:
        if cell.status != "bound" or cell.value is None:
            continue
        period = _period_object(cell.period)
        facts.append(AmountFact(
            id=f"GFACT-{cell.table_id}-{cell.row}-{cell.column}",
            document_sha256=document_sha256,
            raw_amount=cell.raw_amount,
            value=cell.value,
            page=cell.page,
            location=f"generic-table:{cell.table_id}:row:{cell.row}:column:{cell.column}",
            entity=entity or "unknown",
            scope=cell.scope,
            concept_id=cell.concept_id or cell.concept_name,
            period=period,
            measure_role=cell.role,
            currency=cell.currency,
            unit=cell.unit,
            source_type="GENERIC_TABLE",
            source_path=(cell.table_id, f"row:{cell.row}", f"column:{cell.column}"),
            method=cell.method,
            confidence=cell.confidence,
            evidence={
                "label": cell.label, "bbox": cell.bbox,
                "period": cell.period, "concept_name": cell.concept_name,
            },
        ))
    return facts


def extract_table_facts(tables, terminology, document_sha256, entity="", industry=""):
    amount_cells, pending = [], []
    for table in tables:
        table_cells, table_pending = amount_cells_from_table(table, terminology, industry)
        table.status = "structure_recovered" if any(cell.status == "bound" for cell in table_cells) else (
            "field_pending" if table.rows else table.status
        )
        amount_cells.extend(table_cells)
        pending.extend(table_pending)
    facts = facts_from_cells(amount_cells, document_sha256, entity)
    return amount_cells, facts, pending
