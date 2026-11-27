"""Conservative row and cell reconstruction with explicit uncertainty."""
from __future__ import annotations

import re

from .amounts import amount_tokens, parse_amount
from .models import SourceCell, Table, TableCell, TableColumn


def reconstruct_rows(candidate, page):
    if page.get("cells"):
        rows = [page["cells"]]
    else:
        lines = [line.strip() for line in (page.get("raw") or page.get("text") or "").splitlines() if line.strip()]
        rows = []
        current = None
        for line in lines:
            tokens = amount_tokens(line)
            has_label = bool(re.search(r"[\u3400-\u9fffA-Za-z]", line))
            if has_label:
                if current:
                    rows.append(current)
                current = [line]
            elif current and tokens:
                current.extend(tokens)
            elif current and not tokens and len(line) < 40:
                current[0] += line
        if current:
            rows.append(current)
    result = []
    for row_index, values in enumerate(rows):
        if not values:
            continue
        cells = []
        for column_index, raw in enumerate(values):
            parsed, kind = parse_amount(raw) if column_index else (None, "label")
            cells.append(SourceCell(
                row=row_index, column=column_index, raw_text=raw,
                page=page.get("page"), location=page.get("location", f"第{page.get('page')}页第{row_index + 1}行"),
                bbox=_unique_bbox(page.get("words", []), raw),
                method=page.get("method", ""), source_version=page.get("source_version", ""),
                normalized_value=str(parsed) if parsed is not None else None,
                status="field_pending" if column_index and kind in ("invalid", "missing") else "structure_recovered",
                pending_reasons=["column_header_unbound"] if column_index and not candidate.title else [],
            ).to_dict())
        result.append({"row": row_index, "label": values[0], "cells": cells,
                       "status": "structure_recovered" if len(values) > 1 else "field_pending"})
    candidate.table_rows = result
    return result


def _unique_bbox(words, text):
    matches = [word.get("bbox") for word in words
               if word.get("bbox") and text.strip() and text.strip() in word.get("text", "")]
    return list(matches[0]) if len(matches) == 1 else None

def table_from_rows(head, rows):
    """Adapt parsed note rows into inspectable Table, TableColumn and TableCell objects."""
    import hashlib

    parent, child = head["ref"]
    path = [str(parent)] + ([str(child)] if child is not None else [])
    table_id = hashlib.sha256(
        f"{head['scope']}:{'/'.join(path)}:{head['page_number']}:{head['start']}:{head['title']}".encode("utf-8")
    ).hexdigest()[:16]
    table = Table(table_id, path, head["page_number"], head["title"],
                  source_method=head["page"].get("method", ""),
                  quality="readable" if head["page"].get("confidence", 0) >= 0.8 else "review_required")
    column_index = {}
    for row_number, row in enumerate(rows):
        for value_index, year in enumerate(row.get("years", [])):
            if value_index >= len(row.get("values", [])):
                continue
            physical = row.get("columns", [value_index])
            physical = physical[value_index] if value_index < len(physical) else value_index
            key = (str(year), str(row.get("period_types", [None] * len(row["years"]))[value_index]),
                   str(physical), row.get("role", ""))
            if key not in column_index:
                index = len(table.columns)
                column_index[key] = index
                table.columns.append(TableColumn(index, list(row.get("header", [])),
                                                 {"year": str(year), "type": key[1]}, head["scope"],
                                                 row.get("role", "unknown"),
                                                 header_page=row.get("header_page", head["page_number"])))
            bbox = row.get("bboxes", [None] * len(row["years"]))
            table.cells.append(TableCell(row_number, column_index[key], row["tokens"][value_index],
                                         row.get("label", ""), row["values"][value_index], row.get("page"),
                                         bbox[value_index] if value_index < len(bbox) else None,
                                         row.get("method", ""), row.get("confidence", 0)))
    return table
