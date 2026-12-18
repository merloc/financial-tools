"""Project recovered table cells into AmountFact or explicit pending evidence."""
from __future__ import annotations

import re
from collections import Counter

from audit_core.facts import (
    AmountFact,
    FactReadiness,
    MAIN_STATEMENTS,
    Period,
    READINESS_OBSERVED,
    READINESS_RULE,
    READINESS_SEMANTIC,
    READINESS_STRUCTURE,
)
from audit_core.semantics.terminology import TerminologyStore

from audit_core.contracts.document import (
    AmountCell,
    NoteReferenceEvidence,
    PendingAmount,
    TableGrid,
)
from audit_core.extractor.context_rules import default_context_engine
from audit_core.note_refs import (
    combine_reference,
    has_explicit_reference_marker,
    leading_reference,
    looks_like_inline_note_text,
    looks_like_non_reference_amount_text,
    parse_reference,
    parse_references,
)

LOW_CONFIDENCE_THRESHOLD = 0.75


def _period_object(period):
    year = str((period or {}).get("year") or "")
    kind = str((period or {}).get("kind") or "unknown")
    restatement = str((period or {}).get("restatement") or "unknown")
    if kind == "as_of" and str((period or {}).get("as_of") or "").strip():
        return Period(
            "as_of",
            as_of=str(period["as_of"]).strip(),
            restatement=restatement,
        )
    if kind == "flow" and (
        str((period or {}).get("start_date") or "").strip()
        or str((period or {}).get("end_date") or "").strip()
    ):
        return Period(
            "flow",
            start_date=str(period.get("start_date") or "").strip(),
            end_date=str(period.get("end_date") or "").strip(),
            restatement=restatement,
        )
    if kind == "as_of" and year:
        return Period("as_of", as_of=f"{year}-12-31", restatement=restatement)
    if kind == "flow" and year:
        return Period("flow", start_date=f"{year}-01-01", end_date=f"{year}-12-31",
                      restatement=restatement)
    return Period("unknown", restatement=restatement)


_CASH_ENDING_LABELS = {
    "期末现金及现金等价物余额",
    "现金及现金等价物期末余额",
    "现金及现金等价物的期末余额",
}
_CASH_BEGINNING_LABELS = {
    "期初现金及现金等价物余额",
    "现金及现金等价物期初余额",
    "年初现金及现金等价物余额",
    "现金及现金等价物的年初余额",
}


def _adjust_cash_balance_period(period, label):
    data = dict(period or {})
    if not data.get("year"):
        return data
    compact = _normalize_label(label)
    compact = re.sub(r"^(?:加|减|減)\s*[:：]\s*", "", compact)
    try:
        year = int(data["year"])
    except (TypeError, ValueError):
        return data
    if compact in _CASH_ENDING_LABELS:
        data["kind"] = "as_of"
        return data
    if compact in _CASH_BEGINNING_LABELS:
        data["year"] = str(year - 1)
        data["kind"] = "as_of"
        return data
    return data


def _table_note_reference(table: TableGrid) -> str:
    text = str(table.title or "")
    parent, _ = leading_reference(text)
    if not parent:
        parent, _ = parse_reference(text)
    return parent


def _row_reference_text(value: object, *, label_suffix: bool = False) -> str:
    references = _row_reference_list(value, label_suffix=label_suffix)
    return references[0] if references else ""


def _row_reference_list(value: object, *, label_suffix: bool = False) -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    if not label_suffix and re.fullmatch(r"\d{1,2}", text):
        return [text]
    explicit_marker = has_explicit_reference_marker(text)
    if not explicit_marker and looks_like_non_reference_amount_text(text):
        return []
    if label_suffix:
        # A business label such as "一、营业总收入", "一般风险准备" or
        # "31 December 2024" is not a note reference.  Only explicit prose
        # markers may turn a row label into a note reference.
        if not explicit_marker or looks_like_inline_note_text(text):
            return []
        label_match = re.search(
            r"(?:附注|附註|注|註|Notes?)\s*([一二三四五六七八九十\d]{1,3})"
            r"\s*[、.．]\s*([一二三四五六七八九十\dA-Za-z]{1,4})",
            text,
            re.IGNORECASE,
        )
        if label_match:
            combined = combine_reference(
                label_match.group(1), label_match.group(2),
            )
            if combined:
                return [combined]
    references = []
    for parent, child in parse_references(text):
        combined = combine_reference(parent, child)
        if combined:
            references.append(combined)
    if not references and not explicit_marker:
        separator = re.search(
            r"([一二三四五六七八九十\d]{1,3})"
            r"\s*[、.．]\s*([一二三四五六七八九十\dA-Za-z]{1,4})",
            text,
        )
        if separator:
            references.append(combine_reference(separator.group(1), separator.group(2)))
    return list(dict.fromkeys(item for item in references if item))


def _rejected_label_reference_list(value: object) -> list[str]:
    """Return legacy false-positive references from ordinary row labels.

    The values are retained only so an old check can be reclassified as
    ``REFERENCE_NOT_APPLICABLE`` instead of silently disappearing.
    """
    text = str(value or "").strip()
    if (
        not text
        or has_explicit_reference_marker(text)
        or looks_like_non_reference_amount_text(text)
    ):
        return []
    references: list[str] = []
    for parent, child in parse_references(text):
        combined = combine_reference(parent, child)
        if combined:
            references.append(combined)
    if not references:
        separator = re.search(
            r"([一二三四五六七八九十\d]{1,3})"
            r"\s*[、.．]\s*([一二三四五六七八九十\dA-Za-z]{1,4})",
            text,
        )
        if separator:
            references.append(
                combine_reference(separator.group(1), separator.group(2))
            )
    return list(dict.fromkeys(item for item in references if item))


def row_note_reference(table: TableGrid, row_index: int) -> NoteReferenceEvidence:
    """Return table/row note-reference provenance for one physical row."""
    table_reference = str(table.note_reference or "") or _table_note_reference(table)
    table_parent, table_child = parse_reference(table_reference)
    table_reference = (
        combine_reference(table_parent, table_child)
        if table_parent else table_reference
    )
    note_columns = {column.index for column in table.columns if column.role == "note_reference"}
    row_references: list[str] = []
    row_source = ""
    row_confidence = "none"
    source_text = ""
    parse_basis = ""
    rejected_references: list[str] = []
    for row in table.rows:
        if row.index != row_index:
            continue
        for cell in row.cells:
            if cell.column not in note_columns:
                continue
            text = str(cell.raw_text or "").strip()
            if not text:
                continue
            parsed = _row_reference_list(text)
            if parsed:
                row_references = parsed
                row_source = "row_cell"
                row_confidence = "explicit"
                source_text = text
                parse_basis = "composite_cell" if "/" in text or "," in text or "，" in text else "cell"
                break
        if not row_references:
            row_reference = _row_reference_text(row.label, label_suffix=True)
            if row_reference:
                row_references = [row_reference]
                row_source = "row_suffix"
                row_confidence = "explicit"
                source_text = str(row.label or "")
                parse_basis = "label_suffix"
        if not row_references and table.statement_type in MAIN_STATEMENTS:
            rejected_references = _rejected_label_reference_list(row.label)
        break
    if row_references:
        resolved = []
        for row_reference in row_references:
            resolved_reference = row_reference
            if table_reference and not table_child:
                resolved_reference = combine_reference(
                    table_parent or table_reference,
                    row_reference,
                )
            if resolved_reference:
                resolved.append(resolved_reference)
        resolved = list(dict.fromkeys(resolved))
        return NoteReferenceEvidence(
            table_reference=table_reference,
            row_reference=row_references[0] if len(row_references) == 1 else "|".join(row_references),
            resolved_reference=resolved[0] if resolved else "",
            source=row_source or "row_cell",
            confidence=row_confidence,
            references=tuple(resolved),
            source_text=source_text,
            parse_basis=parse_basis,
        )
    resolved_rejected: list[str] = []
    for rejected_reference in rejected_references:
        resolved_reference = rejected_reference
        if table_reference and not table_child:
            resolved_reference = combine_reference(
                table_parent or table_reference,
                rejected_reference,
            )
        if resolved_reference:
            resolved_rejected.append(resolved_reference)
    resolved_rejected = list(dict.fromkeys(resolved_rejected))
    if table_reference:
        if (
            table.context_kind in {"note", "note_continuation"}
            or table.statement_type == "附注"
        ):
            return NoteReferenceEvidence(
                table_reference=table_reference,
                resolved_reference=table_reference,
                source="note_context",
                confidence="contextual",
                references=(table_reference,) if table_reference else (),
                source_text=table_reference,
                parse_basis="table_context",
            )
        return NoteReferenceEvidence(
            table_reference=table_reference,
            source="table_header",
            confidence="context_only",
            source_text=(
                str(next(
                    (
                        row.label for row in table.rows
                        if row.index == row_index
                    ),
                    "",
                ))
                if resolved_rejected else ""
            ),
            parse_basis=(
                "numeric_label_prefix_rejected" if resolved_rejected else ""
            ),
            rejected_references=tuple(resolved_rejected),
        )
    return NoteReferenceEvidence(
        source_text=(
            str(next(
                (
                    row.label for row in table.rows
                    if row.index == row_index
                ),
                "",
            ))
            if resolved_rejected else ""
        ),
        parse_basis=(
            "numeric_label_prefix_rejected" if resolved_rejected else ""
        ),
        rejected_references=tuple(resolved_rejected),
    )


def _normalize_label(value):
    text = re.sub(r"\s+", "", str(value or ""))
    text = text.replace("（", "(").replace("）", ")").replace("：", ":")
    text = re.sub(r"(?:附注|附註|注|註)\s*[:：]?\s*[一二三四五六七八九十百\d]+(?:\s*/\s*\d+)?(?:\(\d+\))?", "", text)
    text = re.sub(r"^(?:[一二三四五六七八九十百\d]+[、.．]|[（(][一二三四五六七八九十百\d]+[）)])", "", text)
    return text.strip(" |:：-—_")


def _concept_candidates(label):
    """Generate ordered matching views without changing the disclosure label."""
    raw = str(label or "").strip()
    if not raw:
        return []
    normalized = TerminologyStore.normalize_label(raw)
    core = TerminologyStore.normalize_core(raw)
    values = [("full", raw)]
    if normalized and normalized != raw:
        values.append(("normalized_full", normalized))
    if core and core not in {raw, normalized}:
        values.append(("normalized_core", core))
    for segment in TerminologyStore.cjk_segments(raw):
        values.append(("cjk", segment))
    if not TerminologyStore.cjk_segments(raw) and normalized:
        for segment in TerminologyStore.cjk_segments(normalized):
            values.append(("cjk", segment))
    for segment in TerminologyStore.latin_segments(raw):
        values.append(("latin", segment))
    candidates = []
    seen = set()
    for kind, text in values:
        key = (kind, TerminologyStore.normalize_label(text))
        if not key[1] or key in seen:
            continue
        seen.add(key)
        candidates.append({"kind": kind, "text": text})
    return candidates


def _profile_hint(profile_hints, label, statement):
    """Return one explicitly declared profile hint, never a fuzzy guess."""
    if not profile_hints or not label:
        return None
    normalized = _normalize_label(label)
    selected = {}
    for key in (statement, "default", "*"):
        value = profile_hints.get(key)
        if isinstance(value, dict):
            selected.update(value)
    for text, hint in selected.items():
        if _normalize_label(text) != normalized:
            continue
        if isinstance(hint, str):
            return {"id": hint, "standard_name": hint, "match_basis": "profile_hint"}
        if isinstance(hint, dict) and hint.get("id"):
            return {
                "id": str(hint["id"]),
                "standard_name": str(hint.get("standard_name") or hint.get("name") or hint["id"]),
                "match_basis": "profile_hint",
            }
    return None


def _match_concept(terminology, label, statement, industry, profile_hints=None):
    if not label:
        return "", "", "", ["concept_unknown"]
    if TerminologyStore.is_structural_label(label):
        return "", "", "", ["concept_unknown"]
    candidates = {}
    if terminology is not None:
        for candidate_label in _concept_candidates(label):
            try:
                matched = terminology.match(
                    candidate_label["text"],
                    statement if statement not in {"未知表格", "附注"} else None,
                    industry,
                    candidate_kind=candidate_label["kind"],
                )
            except TypeError:
                try:
                    matched = terminology.match(
                        candidate_label["text"],
                        statement if statement not in {"未知表格", "附注"} else None,
                        industry,
                    )
                except (AttributeError, TypeError, ValueError):
                    matched = []
            except (AttributeError, ValueError):
                matched = []
            for item in matched:
                concept_id = str(item.get("id") or "")
                if not concept_id:
                    continue
                item = dict(item)
                if candidate_label["kind"] == "normalized_full" and item.get("match_basis") == "exact":
                    item["match_basis"] = "normalized"
                    item["match_score"] = min(float(item.get("match_score") or 0), 0.98)
                elif candidate_label["kind"] == "normalized_core" and item.get("match_basis") == "exact":
                    item["match_basis"] = "normalized_core"
                    item["match_score"] = min(float(item.get("match_score") or 0), 0.96)
                elif candidate_label["kind"] == "cjk" and item.get("match_basis") == "exact":
                    item["match_basis"] = "cjk_exact"
                    item["match_score"] = min(float(item.get("match_score") or 0), 0.96)
                elif candidate_label["kind"] == "latin" and item.get("match_basis") == "exact":
                    item["match_basis"] = "latin_exact"
                    item["match_score"] = min(float(item.get("match_score") or 0), 0.96)
                previous = candidates.get(concept_id)
                if previous is None or float(item.get("match_score") or 0) > float(
                    previous.get("match_score") or 0
                ):
                    candidates[concept_id] = item
    ordered = sorted(
        candidates.values(),
        key=lambda item: (-float(item.get("match_score") or 0), str(item.get("id") or "")),
    )
    if len(ordered) > 1:
        return "", "", f"ambiguous:{len(candidates)}", ["concept_ambiguous"]
    if len(ordered) == 1:
        winner = ordered[0]
        score = float(winner.get("match_score") or 0)
        if winner.get("requires_review") or score < 0.94:
            return (
                "", "",
                f"{winner.get('match_basis') or 'candidate'}:{score:.3f}",
                ["concept_candidate_review"],
            )
        return (
            str(winner.get("id") or ""),
            str(winner.get("standard_name") or ""),
            str(winner.get("match_basis") or "terminology"),
            [],
        )
    hint = _profile_hint(profile_hints, label, statement)
    if hint is not None:
        return hint["id"], hint["standard_name"], "profile_hint", []
    return "", "", "", ["concept_unknown"]


def _contextual_note_concept(table, row, duplicate_labels, parent_label=""):
    """Compatibility wrapper around the declarative context-rule engine."""
    binding = default_context_engine().binding(
        table, row, duplicate_labels, parent_label,
    )
    if binding is None:
        return None
    return {
        "id": binding.concept_id,
        "name": binding.concept_name,
        "basis": binding.basis,
        "concept_kind": binding.concept_kind,
    }


def _statement_inference(table, terminology, industry):
    """Infer a missing statement type only from repeated exact row semantics."""
    return default_context_engine().infer_statement(table, terminology, industry)


def _apply_statement_inference(table, inference):
    if not inference:
        return
    table.statement_type = str(inference["statement_type"])
    table.reasons = [reason for reason in table.reasons if reason != "statement_title_unbound"]
    table.evidence[0]["statement_inference"] = inference
    for column in table.columns:
        period = dict(column.period or {})
        if period.get("year"):
            period["kind"] = "as_of" if table.statement_type == "资产负债表" else "flow"
            column.period = period
            column.role = period["kind"]


def _binding_detail(*, label, amount, concept, concept_basis, period, scope,
                    currency, unit, label_source, amount_source, column,
                    currency_source="", unit_source=""):
    def item(status, **extra):
        return {"status": status, **extra}

    return {
        "label": item("bound" if label else "missing", source=label_source),
        "amount": item("bound" if amount is not None else "missing", source=amount_source),
        "concept": item(
            "bound" if concept else "pending",
            basis=concept_basis,
        ),
        "period": item(
            "bound" if period.get("year") else "missing",
            source="column_header" if column is not None else "column_unbound",
            value=dict(period),
        ),
        "scope": item(
            "bound" if scope not in ("", "unknown") else "missing",
            source="column_header" if column is not None else "column_unbound",
            value=scope,
        ),
        "currency": item(
            "bound" if currency else "missing",
            source=currency_source,
            value=currency,
        ),
        "unit": item(
            "bound" if unit else "missing",
            source=unit_source,
            value=unit,
        ),
    }


def amount_cells_from_table(table, terminology=None, industry="", profile_hints=None,
                            default_currency="", default_unit=""):
    if table.context_kind not in {"note", "note_continuation"} and table.statement_type != "附注":
        _apply_statement_inference(table, _statement_inference(table, terminology, industry))
    parent_table_id = str(table.continuation_of or "")
    context_basis = str(
        (table.evidence[0].get("context", {}) if table.evidence else {}).get("context_basis")
        or ""
    )
    cells, pending = [], []
    row_by_index = {row.index: row for row in table.rows}
    label_counts = Counter(_normalize_label(row.label) for row in table.rows)
    duplicate_labels = {
        label for label, count in label_counts.items()
        if count > 1
    }
    for row in table.rows:
        if default_context_engine().is_non_concept_label(row.label):
            # A date-looking row is normally noise, but in matrix-style notes
            # it often labels a real balance row (for example
            # "2025年12月31日 | 1,234 | 1,100").  Keep it only when it carries
            # an actual numeric amount rather than an embedded YYYYMMDD date.
            measurable = [
                cell for cell in row.cells
                if cell.amount_kind != "note_reference"
                and cell.normalized_value is not None
                and not re.fullmatch(
                    r"20\d{6}", re.sub(r"[\s,，]", "", str(cell.raw_text or ""))
                )
            ]
            if not measurable:
                continue
        parent = row_by_index.get(row.parent_row)
        parent_label = parent.label if parent is not None else ""
        for grid_cell in row.cells:
            column = table.columns[grid_cell.column] if 0 <= grid_cell.column < len(table.columns) else None
            # Explicit note-reference columns contain citation numbers, not
            # economic amounts.  Keep their cells on the table for row binding,
            # but never emit them as AmountCell/PendingAmount entries.
            if column is not None and column.role == "note_reference":
                continue
            concept_id, concept_name, concept_match_basis, concept_reasons = _match_concept(
                terminology, row.label, table.statement_type, industry, profile_hints
            )
            concept_kind = "canonical" if concept_id else "unresolved"
            if not concept_id and not any(
                reason in {"concept_ambiguous", "concept_candidate_review"}
                for reason in concept_reasons
            ):
                contextual = _contextual_note_concept(
                    table, row, duplicate_labels, parent_label,
                )
                if contextual is not None:
                    concept_id = contextual["id"]
                    concept_name = contextual["name"]
                    concept_match_basis = contextual["basis"]
                    concept_kind = contextual.get("concept_kind") or "contextual_role"
                    concept_reasons = []
            reasons = list(grid_cell.reasons)
            if table.statement_type == "未知表格":
                reasons.append("statement_title_unbound")
            reasons.extend(concept_reasons)
            currency_source = "unbound"
            unit_source = "unbound"
            if column is None:
                reasons.append("column_alignment_uncertain")
            else:
                currency_source = "table_header" if column.currency else (
                    "profile_fallback" if default_currency else "unbound"
                )
                unit_source = "table_header" if column.unit else (
                    "profile_fallback" if default_unit else "unbound"
                )
                column.currency = column.currency or default_currency
                column.unit = column.unit or default_unit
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
            binding_kind = (
                "complete" if status == "bound" and concept_kind == "canonical"
                else "contextual_only" if concept_kind == "contextual_role"
                else "pending"
            )
            binding = _binding_detail(
                label=row.label,
                amount=value,
                concept=concept_id,
                concept_basis=concept_match_basis,
                period=dict(column.period) if column else {},
                scope=column.scope if column else "unknown",
                currency=column.currency if column else "",
                unit=column.unit if column else "",
                label_source=grid_cell.label_source,
                amount_source=grid_cell.amount_source,
                column=column,
                currency_source=currency_source,
                unit_source=unit_source,
            )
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
                concept_match_basis=concept_match_basis,
                concept_kind=concept_kind,
                binding_kind=binding_kind,
                row_role=row.role,
                row_level=row.level, parent_row=row.parent_row,
                parent_label=parent_label,
                method=grid_cell.method or table.source_method,
                confidence=grid_cell.confidence or table.confidence,
                status=status, reasons=reasons,
                label_source=grid_cell.label_source,
                amount_source=grid_cell.amount_source,
                region_id=grid_cell.region_id,
                context_kind=table.context_kind,
                context_path=list(table.context_path),
                document_node_id=table.node_id,
                parent_table_id=parent_table_id,
                note_reference=table.note_reference,
                note_title=table.note_title,
                context_confidence=table.context_confidence,
                context_basis=context_basis,
                binding=binding,
                source_row=(
                    getattr(grid_cell, "source_row", None)
                    if getattr(grid_cell, "source_row", None) is not None
                    else row.index
                ),
                source_column=(
                    getattr(grid_cell, "source_column", None)
                    if getattr(grid_cell, "source_column", None) is not None
                    else grid_cell.column
                ),
                source_span=max(1, int(getattr(grid_cell, "source_span", 1) or 1)),
            )
            cells.append(cell)
            if status != "bound" and not _fact_eligible(cell):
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
                        "concept_match_basis": concept_match_basis,
                        "concept_kind": concept_kind,
                        "binding_kind": binding_kind,
                        "row_role": cell.row_role,
                        "row_level": row.level,
                        "parent_row": row.parent_row,
                        "parent_label": parent_label,
                        "row_index": row.index,
                        "source_row": cell.source_row,
                        "source_column": cell.source_column,
                        "source_span": max(
                            1, int(getattr(cell, "source_span", 1) or 1)
                        ),
                        "label_source": grid_cell.label_source,
                        "amount_source": grid_cell.amount_source,
                        "region_id": grid_cell.region_id,
                        "context_kind": table.context_kind,
                        "context_path": list(table.context_path),
                        "document_node_id": table.node_id,
                        "parent_table_id": parent_table_id,
                        "note_reference": table.note_reference,
                        "note_title": table.note_title,
                        "context_confidence": table.context_confidence,
                        "context_basis": context_basis,
                        "binding": binding,
                    },
                    region_id=grid_cell.region_id,
                    label_source=grid_cell.label_source,
                    amount_source=grid_cell.amount_source,
                ))
    return cells, pending


def binding_diagnostics(cells, pending, tables=None):
    table_by_id = {table.id: table for table in (tables or [])}
    reason_counts = Counter(
        str(reason) for cell in cells for reason in cell.reasons
    )
    field_counts = Counter()
    candidate_worklist = []
    for cell in cells:
        binding = dict(cell.binding or {})
        for field, detail in binding.items():
            status = str((detail or {}).get("status") or "missing")
            field_counts[f"{field}:{status}"] += 1
        if cell.status == "bound":
            continue
        concept = dict(binding.get("concept") or {})
        if concept.get("status") == "bound" and "concept_unknown" not in cell.reasons \
                and "concept_ambiguous" not in cell.reasons:
            continue
        candidate_worklist.append({
            "table_id": cell.table_id,
            "page": cell.page,
            "row": cell.row,
            "column": cell.column,
            "raw_label": cell.label,
            "table_title": str(
                getattr(table_by_id.get(cell.table_id), "title", "") or ""
            ),
            "concept_id": cell.concept_id,
            "concept_match_basis": cell.concept_match_basis,
            "reason": ", ".join(reason for reason in cell.reasons if reason.startswith("concept_")),
            "binding": binding,
        })
    pending_reason_counts = Counter(
        str(reason) for item in pending for reason in item.reasons
    )
    return {
        "status_counts": dict(sorted(Counter(cell.status for cell in cells).items())),
        "reason_counts": dict(reason_counts.most_common()),
        "pending_reason_counts": dict(pending_reason_counts.most_common()),
        "field_status_counts": dict(sorted(field_counts.items())),
        "top_reasons": [
            {"reason": reason, "count": count}
            for reason, count in reason_counts.most_common(10)
        ],
        "candidate_worklist": candidate_worklist[:100],
        "candidate_worklist_count": len(candidate_worklist),
    }


def _fact_eligible(cell, document_sha256: str | None = None) -> bool:
    if cell.value is None or not str(cell.raw_amount or "").strip():
        return False
    if (
        {"invalid_amount", "source_conflict", "column_alignment_uncertain"}
        .intersection(cell.reasons)
    ):
        return False
    if document_sha256 is not None and not document_sha256:
        return False
    return bool(cell.table_id and cell.row is not None and cell.column is not None)


def _cell_readiness(cell, table, document_sha256: str) -> FactReadiness:
    statement_type = str(table.statement_type if table else "").strip()
    canonical_concept = (
        bool(cell.concept_id)
        and cell.concept_kind not in {"contextual_role", "unresolved"}
    )
    conflict = "dimension_conflict" in cell.reasons

    def status(present: bool, *, optional: bool = False,
               conflicted: bool = False) -> str:
        if conflicted:
            return "conflict"
        if present:
            return "bound"
        return "optional_missing" if optional else "missing"

    field_status = {
        "raw_amount": status(bool(cell.raw_amount)),
        "value": status(cell.value is not None),
        "document_sha256": status(bool(document_sha256)),
        "location": status(cell.page is not None or bool(cell.table_id)),
        "source_type": "bound",
        "table_id": status(bool(cell.table_id)),
        "row_index": status(cell.row is not None),
        "column_index": status(cell.column is not None),
        "bbox": status(bool(cell.bbox), optional=True),
        "row_role": status(bool(cell.row_role), optional=True),
        "parent_row": status(cell.parent_row is not None, optional=True),
        "period": status(bool((cell.period or {}).get("year")), conflicted=conflict),
        "scope": status(
            bool(cell.scope and cell.scope != "unknown"), conflicted=conflict,
        ),
        "currency": status(bool(cell.currency), conflicted=conflict),
        "unit": status(bool(cell.unit), conflicted=conflict),
        "statement_type": status(
            bool(statement_type and statement_type != "未知表格"),
        ),
        "concept_id": status(canonical_concept),
        "measure_role": status(
            bool(cell.role and cell.role != "unknown"),
            conflicted=conflict,
        ),
        "note_reference": status(bool(cell.note_reference), optional=True),
    }
    missing_fields = tuple(
        name for name, value in field_status.items() if value == "missing"
    )
    structure_ready = (
        field_status["value"] == "bound"
        and field_status["location"] == "bound"
        and field_status["source_type"] == "bound"
        and field_status["table_id"] == "bound"
        and field_status["row_index"] == "bound"
        and field_status["column_index"] == "bound"
    )
    core_ready = (
        field_status["value"] == "bound"
        and field_status["document_sha256"] == "bound"
        and field_status["location"] == "bound"
        and field_status["source_type"] == "bound"
    )
    dimensions_ready = all(
        field_status[name] == "bound"
        for name in ("period", "scope", "currency", "unit")
    )
    semantic_ready = (
        core_ready
        and dimensions_ready
        and field_status["statement_type"] == "bound"
        and field_status["concept_id"] == "bound"
    )
    rule_ready = semantic_ready and field_status["measure_role"] == "bound"
    level = (
        READINESS_RULE if rule_ready
        else READINESS_SEMANTIC if semantic_ready
        else READINESS_STRUCTURE if structure_ready
        else READINESS_OBSERVED
    )
    return FactReadiness(
        level=level,
        field_status=field_status,
        missing_fields=missing_fields,
        structure_ready=structure_ready,
        semantic_ready=semantic_ready,
        rule_ready=rule_ready,
    )


def facts_from_cells(cells, document_sha256, entity="", tables=None):
    table_by_id = {table.id: table for table in (tables or [])}
    facts = []
    for cell in cells:
        if not _fact_eligible(cell, document_sha256):
            continue
        table = table_by_id.get(cell.table_id)
        period = _period_object(_adjust_cash_balance_period(
            cell.period,
            cell.label,
        ))
        statement_type = table.statement_type if table else "未识别表格"
        reference = row_note_reference(table, cell.row) if table else NoteReferenceEvidence()
        note_reference = reference.resolved_reference
        reference_parent, reference_child = parse_reference(note_reference)
        facts.append(AmountFact(
            id=f"GFACT-{cell.table_id}-{cell.row}-{cell.column}",
            document_sha256=document_sha256,
            raw_amount=cell.raw_amount,
            value=cell.value,
            page=cell.page,
            location=f"generic-table:{cell.table_id}:row:{cell.row}:column:{cell.column}",
            entity=entity or "unknown",
            scope=cell.scope,
            concept_id=cell.concept_id or "",
            period=period,
            measure_role=cell.role,
            currency=cell.currency,
            unit=cell.unit,
            source_type="GENERIC_TABLE",
            source_path=(cell.table_id, f"row:{cell.row}", f"column:{cell.column}"),
            method=cell.method,
            confidence=cell.confidence,
            readiness=_cell_readiness(cell, table, document_sha256),
            evidence={
                "raw_label": cell.label,
                "standard_label": cell.concept_name,
                "applicable_scopes": list(
                    table.evidence[0].get("applicable_scopes") or []
                ) if table and table.evidence else [],
                "statement_type": statement_type,
                "table_id": cell.table_id,
                "table_title": table.title if table else "",
                "row_index": cell.row,
                "source_row": cell.source_row,
                "source_column": cell.source_column,
                "source_span": cell.source_span,
                "grid_columns": (
                    int(table.evidence[0].get("grid_columns") or 0)
                    if table and table.evidence else 0
                ),
                "column_index": cell.column,
                "column_headers": list(table.columns[cell.column].header_texts)
                if table and 0 <= cell.column < len(table.columns) else [],
                "column_role": table.columns[cell.column].role
                if table and 0 <= cell.column < len(table.columns) else "",
                "restatement": str((cell.period or {}).get("restatement") or "unknown"),
                "note_reference": note_reference,
                "note_references": list(reference.references or (
                    (note_reference,) if note_reference else ()
                )),
                "table_note_reference": reference.table_reference,
                "row_note_reference": reference.row_reference,
                "note_reference_source": reference.source,
                "note_reference_confidence": reference.confidence,
                "note_reference_source_text": reference.source_text,
                "note_reference_parse_basis": reference.parse_basis,
                "rejected_note_references": list(
                    reference.rejected_references
                ),
                "note_reference_parent": reference_parent,
                "note_reference_child": reference_child,
                "note_child_reference": reference_child,
                "bbox": cell.bbox,
                "source_text": f"{cell.label} {cell.raw_amount}".strip(),
                "page_method": table.source_method if table else cell.method,
                "region_id": cell.region_id,
                "label_source": cell.label_source,
                "amount_source": cell.amount_source,
                "label": cell.label,
                "period": cell.period,
                "concept_name": cell.concept_name,
                "concept_match_basis": cell.concept_match_basis,
                "concept_kind": cell.concept_kind,
                "binding_kind": cell.binding_kind,
                "binding_status": cell.status,
                "binding_reasons": list(cell.reasons),
                "row_role": cell.row_role,
                "row_level": cell.row_level,
                "parent_row": cell.parent_row,
                "parent_label": cell.parent_label,
                "context_kind": cell.context_kind,
                "context_path": list(cell.context_path),
                "document_node_id": cell.document_node_id,
                "parent_table_id": cell.parent_table_id,
                "note_reference": note_reference,
                "note_title": cell.note_title,
                "context_confidence": cell.context_confidence,
                "context_basis": cell.context_basis,
            },
        ))
    grouped = {}
    for fact in facts:
        evidence = fact.evidence
        key = (
            fact.document_sha256,
            fact.scope,
            fact.concept_id,
            fact.period,
            fact.currency,
            fact.unit,
            str(evidence.get("raw_label") or ""),
            fact.raw_amount,
            str(fact.value),
        )
        grouped.setdefault(key, []).append(fact)
    unique = []
    for group in grouped.values():
        table_ids = {
            str(fact.evidence.get("table_id") or "") for fact in group
        }
        if len(table_ids) <= 1:
            unique.extend(group)
            continue
        # Native DOCX tables have distinct positional identities even when
        # they repeat a label and amount.  PDF tables can overlap because of
        # region recovery, so retain the existing overlap de-duplication for
        # those inputs only.
        if any(
            str(getattr(table_by_id.get(table_id), "source_format", "") or "") == "docx"
            for table_id in table_ids
        ):
            unique.extend(group)
            continue
        titled_table_ids = {
            table_id for table_id in table_ids
            if str(getattr(table_by_id.get(table_id), "title", "") or "").strip()
        }
        pages = {fact.page for fact in group}
        should_deduplicate = len(pages) == 1 or len(titled_table_ids) == 1
        if not should_deduplicate:
            unique.extend(group)
            continue
        selected_table_id = max(table_ids, key=lambda table_id: (
            bool(getattr(table_by_id.get(table_id), "title", "")),
            getattr(table_by_id.get(table_id), "statement_type", "未知表格") != "未知表格",
            float(getattr(table_by_id.get(table_id), "confidence", 0) or 0),
            table_id,
        ))
        unique.extend(
            fact for fact in group
            if str(fact.evidence.get("table_id") or "") == selected_table_id
        )
    return unique


def extract_table_facts(tables, terminology, document_sha256, entity="", industry="",
                        profile_hints=None, default_currency="", default_unit=""):
    amount_cells, pending = [], []
    for table in tables:
        table_cells, table_pending = amount_cells_from_table(
            table, terminology, industry, profile_hints=profile_hints,
            default_currency=default_currency, default_unit=default_unit,
        )
        table.status = "structure_recovered" if any(cell.status == "bound" for cell in table_cells) else (
            "field_pending" if table.rows else table.status
        )
        amount_cells.extend(table_cells)
        pending.extend(table_pending)
    facts = facts_from_cells(amount_cells, document_sha256, entity, tables)
    return amount_cells, facts, pending, binding_diagnostics(amount_cells, pending, tables)
