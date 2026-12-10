"""Issuer-neutral financial-note discovery and AmountFact generation.

This module reconstructs note tables from the same document/page contracts used
by the primary-statement extractor. It does not call an issuer-specific
analyser. Main-statement note references are matched only through fact
metadata: note number, concept, scope, period, currency and unit.
"""
from __future__ import annotations

import copy
import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Iterable

from audit_core.facts import AmountFact, MAIN_STATEMENTS, Period
from audit_core.extraction.amounts import amount_tokens, detect_currency_unit
from audit_core.extraction.coverage import load_extraction_policy
from audit_core.extraction.evidence import summarize_evidence, summarize_pending_reasons
from audit_core.extraction.regions import region_for_bbox, regions_for_page

from .facts import _match_concept, _period_object, row_note_reference
from .grid import _inherit_continuation_headers, _make_grid, visual_lines
from .grammar import load_grammar
from .headers import normalize_text
from .note_identity import NOTE_IDENTITY_STATUSES, NoteIdentity
from .note_targets import link_main_facts
from audit_core.note_refs import combine_reference, leading_reference, parse_reference
from .reader import coerce_pages

NOTE_STATEMENT = "附注"
TOTAL_LABELS = {"合计", "总计", "合計", "總計"}
SUBTOTAL_LABELS = {"小计", "小計"}
NET_VALUE_LABELS = {"净值", "淨值", "账面价值", "賬面價值"}
SCOPE_HEADING = re.compile(
    r"^(?:[一二三四五六七八九十百]+[、.．]|\d{1,2}[、.．])?\s*"
    r"(合并|合併|公司|母公司|本公司).{0,30}?(?:附注|附註|注释|註釋)(?:[（(]续[）)])?$"
)
PARENT_HEADING = re.compile(
    r"^(?:附注|附註)?\s*(\d{1,2})(?:\s*[.．、]\s*|\s+)(.+)$"
)
CHILD_HEADING = re.compile(r"^[（(](\d{1,2})[）)]\s*(.+)$")
NOTE_NUMBER_ONLY = re.compile(r"^(\d{1,2})\s*[.．、]?$")
CHINESE_NUMERALS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
    "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12, "十三": 13,
    "十四": 14, "十五": 15, "十六": 16, "十七": 17, "十八": 18,
    "十九": 19, "二十": 20,
}


@dataclass
class NoteHead:
    reference: str
    title: str
    scope: str
    page: int | None
    start: int
    lines: list[Any]
    parent_reference: str = ""
    parent_title: str = ""
    continuation: bool = False
    scope_basis: str = ""
    source_method: str = ""
    source_confidence: float = 0.0
    identity: NoteIdentity | None = None
    physical_reference: str = ""
    section_reference: str = ""
    section_title: str = ""
    child_reference: str = ""


def _compact(value):
    value = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"[\s\u1160\uffa0\ufff0\u200b]+", "", value)


def _normalized_scope(value):
    if value in {"公司", "母公司", "本公司"}:
        return "母公司"
    if value in {"合并", "合併"}:
        return "合并"
    return "unknown"


def _scope_from_line(line):
    text = _compact(line)
    match = SCOPE_HEADING.fullmatch(text)
    if not match:
        return ""
    return _normalized_scope(match.group(1))


def _heading(line):
    raw = unicodedata.normalize("NFKC", str(line or ""))
    raw = re.sub(r"\s+", " ", raw).strip()
    text = _compact(raw)
    if not text or "财务报表附注" in text or "財務報表附註" in text:
        return None
    if "年度" in text or "年报" in text or "年報" in text or "第十二节" in text:
        return None
    match = PARENT_HEADING.fullmatch(raw)
    if match is None:
        match = re.fullmatch(
            r"(?:附注|附註)?(\d{1,2})([\u3400-\u9fff].*)",
            text,
        )
    if match:
        title = match.group(2).strip("：: ")
        title = re.sub(r"[（(]\s*(?:续|續)\s*[）)]", "", title).strip()
        compact_title = _compact(title)
        if (
            compact_title
            and not compact_title.startswith(("注", "註"))
            and re.search(r"[\u3400-\u9fff]", compact_title)
            and len(compact_title) <= 60
            and not amount_tokens(compact_title)
        ):
            return int(match.group(1)), title, "parent"
    match = CHILD_HEADING.fullmatch(text)
    if match:
        title = match.group(2).strip("：: ")
        title = re.sub(r"[（(]\s*(?:续|續)\s*[）)]", "", title).strip()
        if title and re.search(r"[\u3400-\u9fffA-Za-z]", _compact(title)):
            return int(match.group(1)), title, "child"
    match = NOTE_NUMBER_ONLY.fullmatch(text)
    if match:
        return int(match.group(1)), "", "number_only"
    return None


def _unnumbered_title(line, following_lines) -> str:
    title = _compact(line.text)
    if not title or not 2 <= len(title) <= 40:
        return ""
    if re.match(r"^第[一二三四五六七八九十百\d]+[节章部分编]", title):
        return ""
    if title in {"财务报告", "财务报表", "經財務報表", "财务报表附注", "財務報表附註"}:
        return ""
    if "后附财务报表附注为本财务报表" in title or "後附財務報表附註為本財務報表" in title:
        return ""
    if not re.search(r"[\u3400-\u9fff]", title):
        return ""
    if re.search(r"20\d{2}|单位|單位|项目|項目|期末余额|期末餘額|期初余额|期初餘額", title):
        return ""
    if amount_tokens(title):
        return ""
    header_markers = (
        "期末余额", "期末餘額", "期初余额", "期初餘額", "本年", "上年",
        "金额", "金額", "账面价值", "賬面價值", "账面余额", "賬面餘額",
        "增减", "增減", "附注", "附註",
    )
    if any(marker in title for marker in header_markers):
        return ""
    numeric_following = sum(
        bool(amount_tokens(item.text))
        for item in following_lines
    )
    return title if numeric_following >= 2 else ""


def _unnumbered_heading(lines):
    for index, line in enumerate(lines[:-1]):
        title = _unnumbered_title(line, lines[index + 1:index + 7])
        if not title:
            continue
        identity = hashlib.sha256(normalize_text(title).encode("utf-8")).hexdigest()[:8]
        return index, f"AUTO-{identity}", title
    return None


def _physical_reference(page_number, start, title):
    identity = f"{page_number}:{start}:{normalize_text(title)}"
    return "AUTO-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]


def _is_running_header(line, page):
    text = _compact(line.text)
    if not text or _scope_from_line(line.text):
        return False
    raw = unicodedata.normalize("NFKC", str(line.text or "")).strip()
    if re.match(
        r"^(?:附注|附註)?\s*\d{1,2}(?:\s*[.．、]\s*|\s+).*[\u3400-\u9fff]",
        raw,
    ) or re.match(
        r"^(?:附注|附註)?\d{1,2}[\u3400-\u9fff]",
        text,
    ):
        return False
    if not any(marker in text for marker in (
        "财务报表附注", "財務報表附註", "财务报表项目附注",
    )):
        return False
    bbox = getattr(line, "bbox", None)
    height = float(getattr(page, "height", 0) or 0)
    top = float(bbox[1]) if bbox else height
    return not height or top <= height * 0.16


def _identity_record(kind, text, page, scope):
    return {
        "kind": kind,
        "text": str(text or ""),
        "page": page.page_number,
        "scope": scope,
        "method": page.method,
        "confidence": round(float(page.confidence or 0), 3),
    }


def _identity_status_counts(heads):
    counts = {status: 0 for status in NOTE_IDENTITY_STATUSES}
    for head in heads:
        if head.identity is not None:
            counts[head.identity.status] += 1
    return counts


def _main_scopes(main_facts):
    return {
        str(fact.scope) for fact in main_facts
        if str(fact.evidence.get("statement_type") or "") in MAIN_STATEMENTS
        and str(fact.scope or "unknown") != "unknown"
    }


def discover_note_heads(pages, note_page_numbers, *, fallback_scope="unknown") -> list[NoteHead]:
    """Split note pages at explicit note headings without company branching."""
    heads, _, _ = _discover_note_heads(
        pages, note_page_numbers, fallback_scope=fallback_scope,
    )
    return heads


def _discover_note_heads(pages, note_page_numbers, *, fallback_scope="unknown"):
    heads: list[NoteHead] = []
    scope = fallback_scope
    parent_reference = ""
    parent_title = ""
    section_reference = ""
    section_title = ""
    section_top_number: int | None = None
    section_top_title = ""
    pending_number = None
    previous_head: NoteHead | None = None
    notes_policy = load_extraction_policy().get("notes") or {}
    allow_unnumbered = bool(notes_policy.get("allow_unnumbered_headings", True))
    structure_records = []
    unresolved_records = []
    for number in sorted(note_page_numbers):
        page = next((item for item in pages if item.page_number == number), None)
        if page is None:
            continue
        lines = visual_lines(page, load_grammar()[0])
        if not lines:
            continue
        page_scope = scope
        heading_starts = []
        for index, line in enumerate(lines):
            if _is_running_header(line, page):
                structure_records.append(_identity_record(
                    "running_header", line.text, page, page_scope,
                ))
                continue
            is_major_section = bool(
                re.match(r"^\s*[一二三四五六七八九十百]+\s*、", line.text)
            )
            leading_section, leading_title = leading_reference(line.text)
            if is_major_section and leading_section:
                section_reference = leading_section
                section_title = leading_title
                section_top_number = None
                section_top_title = ""
                pending_number = None
                parent_reference = ""
                parent_title = ""
            parsed = _heading(line.text)
            if parsed is None and pending_number is not None:
                title = _compact(line.text)
                if title and not re.search(r"20\d{2}|单位|單位|项目|項目", title):
                    parsed = (pending_number, title, "parent")
                    pending_number = None
            if not parsed:
                explicit_scope = _scope_from_line(line.text)
                if explicit_scope:
                    structure_records.append(_identity_record(
                        "chapter_title", line.text, page, explicit_scope,
                    ))
                    page_scope = explicit_scope
                    pending_number = None
                    parent_reference = ""
                    parent_title = ""
                continue
            note_number, title, kind = parsed
            if kind == "number_only" or not title:
                if pending_number is not None:
                    unresolved_records.append(_identity_record(
                        "number_only", str(pending_number), page, page_scope,
                    ))
                pending_number = note_number
                continue
            continuation = any(marker in line.text for marker in ("续", "續"))
            physical_reference = _physical_reference(number, index, title)
            child_reference = ""
            if section_reference and kind == "child" and section_top_number is not None:
                reference = section_reference
                parent_label = section_top_title
                parent_reference = section_reference
                parent_title = section_top_title
                child_reference = str(section_top_number)
                identity = NoteIdentity(
                    chapter_scope=page_scope,
                    explicit_reference=section_reference,
                    sequence_reference=(
                        f"{section_reference}({section_top_number})({note_number})"
                    ),
                    title=title,
                    parent_title=section_top_title,
                    continuation=continuation,
                    status="continuation" if continuation else "explicit",
                    basis="child_heading_under_section_item",
                    source_page=number,
                    source_method=page.method,
                    confidence=float(page.confidence or 0),
                    physical_reference=physical_reference,
                    section_reference=section_reference,
                    section_title=section_title,
                    child_reference=child_reference,
                )
            elif kind == "child" and parent_reference:
                reference = parent_reference
                parent_label = parent_title
                child_reference = str(note_number)
                identity = NoteIdentity(
                    chapter_scope=page_scope,
                    explicit_reference=parent_reference,
                    sequence_reference=f"{parent_reference}({note_number})",
                    title=title,
                    parent_title=parent_title,
                    continuation=continuation,
                    status="continuation" if continuation else "explicit",
                    basis="child_heading_inherits_parent",
                    source_page=number,
                    source_method=page.method,
                    confidence=float(page.confidence or 0),
                    physical_reference=physical_reference,
                    section_reference=section_reference,
                    section_title=section_title,
                    child_reference=child_reference,
                )
            elif section_reference:
                is_new_section_item = (
                    section_top_number is None
                    or note_number > section_top_number
                )
                if is_new_section_item:
                    section_top_number = note_number
                    section_top_title = title
                    child_reference = str(note_number)
                    parent_reference = section_reference
                    parent_title = title
                    parent_label = section_title
                    sequence_reference = f"{section_reference}({note_number})"
                    basis = "numbered_heading_under_section"
                else:
                    child_reference = str(section_top_number)
                    parent_reference = section_reference
                    parent_title = section_top_title
                    parent_label = section_top_title
                    sequence_reference = (
                        f"{section_reference}({section_top_number})({note_number})"
                    )
                    basis = "nested_heading_under_section_item"
                reference = section_reference
                identity = NoteIdentity(
                    chapter_scope=page_scope,
                    explicit_reference=section_reference,
                    sequence_reference=sequence_reference,
                    title=title,
                    parent_title=parent_label,
                    continuation=continuation,
                    status="continuation" if continuation else "explicit",
                    basis=basis,
                    source_page=number,
                    source_method=page.method,
                    confidence=float(page.confidence or 0),
                    physical_reference=physical_reference,
                    section_reference=section_reference,
                    section_title=section_title,
                    child_reference=child_reference,
                )
            else:
                reference = str(note_number)
                parent_reference = reference
                parent_title = title
                parent_label = ""
                identity = NoteIdentity(
                    chapter_scope=page_scope,
                    explicit_reference=reference,
                    sequence_reference=reference,
                    title=title,
                    parent_title="",
                    continuation=continuation,
                    status="continuation" if continuation else "explicit",
                    basis="numbered_heading",
                    source_page=number,
                    source_method=page.method,
                    confidence=float(page.confidence or 0),
                    physical_reference=physical_reference,
                )
            structure_records.append(_identity_record(
                "body_title", line.text, page, page_scope,
            ))
            heading_starts.append((
                index, reference, title, parent_label, continuation,
                physical_reference, identity, section_reference,
                section_title, child_reference,
            ))
        if pending_number is not None:
            unresolved_records.append(_identity_record(
                "number_only", str(pending_number), page, page_scope,
            ))
            pending_number = None
        if not heading_starts and allow_unnumbered:
            unnumbered = _unnumbered_heading(lines)
            if unnumbered is not None:
                start, physical_reference, title = unnumbered
                identity = NoteIdentity(
                    chapter_scope=page_scope,
                    explicit_reference="",
                    sequence_reference="",
                    title=title,
                    parent_title="",
                    continuation=False,
                    status="candidate",
                    basis="unnumbered_title",
                    source_page=number,
                    source_method=page.method,
                    confidence=float(page.confidence or 0),
                    candidate_references=(physical_reference,),
                    physical_reference=physical_reference,
                )
                structure_records.append(_identity_record(
                    "body_title", title, page, page_scope,
                ))
                heading_starts.append((
                    start, "", title, "", False, physical_reference, identity,
                    section_reference, section_title, "",
                ))
        if not heading_starts:
            if previous_head is not None and previous_head.page is not None and number == previous_head.page + 1:
                previous_identity = previous_head.identity
                identity = NoteIdentity(
                    chapter_scope=page_scope,
                    explicit_reference=(
                        previous_identity.explicit_reference if previous_identity else previous_head.reference
                    ),
                    sequence_reference=(
                        previous_identity.sequence_reference if previous_identity else ""
                    ),
                    title=previous_head.title,
                    parent_title=previous_head.parent_title,
                    continuation=True,
                    status="continuation",
                    basis="page_continuation",
                    source_page=number,
                    source_method=page.method,
                    confidence=float(page.confidence or 0),
                    candidate_references=(
                        previous_identity.candidate_references if previous_identity else ()
                    ),
                    physical_reference=previous_head.physical_reference,
                    section_reference=previous_head.section_reference,
                    section_title=previous_head.section_title,
                    child_reference=previous_head.child_reference,
                )
                structure_records.append(_identity_record(
                    "page_continuation", previous_head.title, page, page_scope,
                ))
                heads.append(NoteHead(
                    reference=previous_head.reference, title=previous_head.title,
                    scope=page_scope, page=number, start=0, lines=list(lines),
                    parent_reference=previous_head.parent_reference,
                    parent_title=previous_head.parent_title, continuation=True,
                    scope_basis="page_continuation", source_method=page.method,
                    source_confidence=float(page.confidence or 0),
                    identity=identity, physical_reference=previous_head.physical_reference,
                    section_reference=previous_head.section_reference,
                    section_title=previous_head.section_title,
                    child_reference=previous_head.child_reference,
                ))
            continue
        for offset, (
            start, reference, title, parent_label, continuation,
            physical_reference, identity, section_ref,
            section_name, child_ref,
        ) in enumerate(heading_starts):
            end = heading_starts[offset + 1][0] if offset + 1 < len(heading_starts) else len(lines)
            head = NoteHead(
                reference=reference, title=title, scope=page_scope,
                page=number, start=start, lines=list(lines[start:end]),
                parent_reference=reference if parent_label else "",
                parent_title=parent_label,
                continuation=continuation,
                scope_basis=(identity.basis
                             if identity.status in {"candidate", "continuation"}
                             else "explicit_scope_heading" if page_scope != "unknown" else "fallback"),
                source_method=page.method, source_confidence=float(page.confidence or 0),
                identity=identity, physical_reference=physical_reference,
                section_reference=section_ref,
                section_title=section_name,
                child_reference=child_ref,
            )
            heads.append(head)
            previous_head = head
    return heads, structure_records, unresolved_records


def _relaxed_note_grammar(grammar):
    relaxed = copy.deepcopy(grammar)
    relaxed["table_signals"].update({
        "min_rows": 1,
        "min_data_columns": 1,
        "min_aligned_columns": 1,
        "min_row_support": 1,
        "min_numeric_ratio": 0.08,
    })
    return relaxed


def _note_table_from_head(
    head: NoteHead,
    page,
    grammar,
    default_currency="",
    default_unit="",
    default_currency_source="",
    default_unit_source="",
):
    relaxed = _relaxed_note_grammar(grammar)
    page_text = page.raw or page.text or ""
    context = "\n".join([page_text[:220], head.title])
    table, reason = _make_grid(
        head.lines, head.page, head.source_method or page.method, relaxed,
        supplied_title=head.title, supplied_statement=NOTE_STATEMENT,
        context_text=context, width=page.width,
    )
    if table is None:
        return None, reason
    identity = f"{head.scope}:{head.physical_reference}:{head.page}:{head.start}:{head.title}"
    table.id = "GNOTE-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    region = region_for_bbox(regions_for_page(page), table.bbox)
    region_id = region.id if region is not None else (
        "NRG-" + hashlib.sha256(f"{table.id}:{table.bbox}".encode("utf-8")).hexdigest()[:12]
    )
    region_method = region.method if region is not None else "table_bbox"
    table.evidence[0]["region_id"] = region_id
    table.evidence[0]["region_method"] = region_method
    for row in table.rows:
        for cell in row.cells:
            cell.region_id = region_id
    table.title = head.title
    table.statement_type = NOTE_STATEMENT
    table.scope = head.scope if head.scope != "unknown" else table.scope
    context_currency, context_unit = detect_currency_unit(context)
    detected_table_currency = table.currency or context_currency
    detected_table_unit = table.unit or context_unit
    table.currency = detected_table_currency or default_currency
    table.unit = detected_table_unit or default_unit
    currency_source = (
        "cell_or_table_header" if detected_table_currency
        else default_currency_source or "unbound"
    )
    unit_source = (
        "cell_or_table_header" if detected_table_unit
        else default_unit_source or "unbound"
    )
    column_currency_sources: dict[str, str] = {}
    column_unit_sources: dict[str, str] = {}
    for column in table.columns:
        column_currency_source = (
            "cell_or_table_header"
            if column.currency or detected_table_currency
            else default_currency_source or "unbound"
        )
        column_unit_source = (
            "cell_or_table_header"
            if column.unit or detected_table_unit
            else default_unit_source or "unbound"
        )
        if table.scope != "unknown":
            column.scope = table.scope
        column.currency = column.currency or table.currency
        column.unit = column.unit or table.unit
        column_currency_sources[str(column.index)] = column_currency_source
        column_unit_sources[str(column.index)] = column_unit_source
        column.reasons = [
            reason for reason in column.reasons
            if not (reason == "scope_unbound" and column.scope != "unknown")
            and not (reason == "currency_unbound" and column.currency)
            and not (reason == "unit_unbound" and column.unit)
        ]
        if column.period.get("year"):
            column.status = "header_bound" if not column.reasons else "header_pending"
    table.evidence[0].update({
        "note_reference": head.reference,
        "note_section_reference": head.section_reference,
        "note_section_title": head.section_title,
        "note_physical_reference": head.physical_reference,
        "note_identity": head.identity.to_dict() if head.identity else {},
        "note_child_reference": head.child_reference,
        "note_title": head.title,
        "scope_basis": head.scope_basis,
        "continuation": head.continuation,
        "default_currency": default_currency,
        "default_currency_source": default_currency_source,
        "default_unit": default_unit,
        "default_unit_source": default_unit_source,
        "currency_source": currency_source,
        "unit_source": unit_source,
        "column_currency_sources": column_currency_sources,
        "column_unit_sources": column_unit_sources,
        "table_signature": normalize_text(f"{head.scope}:{head.reference}:{head.title}"),
        "label_source": next(
            (cell.label_source for row in table.rows for cell in row.cells if cell.label_source),
            head.source_method,
        ),
        "amount_source": next(
            (cell.amount_source for row in table.rows for cell in row.cells if cell.amount_source),
            head.source_method,
        ),
        "page_method": head.source_method,
    })
    return table, ""


def _note_structure_index(document_structure) -> dict[str, list[Any]]:
    index: dict[str, list[Any]] = defaultdict(list)
    if document_structure is None:
        return index
    for node in document_structure.of_kind("note_heading", "note_continuation"):
        context = dict(node.context or {})
        parent = str(context.get("note_reference") or "")
        child = str(context.get("child_reference") or "")
        values = {
            parent,
            str(context.get("sequence_reference") or ""),
            str(context.get("normalized_reference") or ""),
        }
        if parent and child:
            values.add(combine_reference(parent, child))
        for value in values:
            if value:
                index[value].append(node)
    return index


def _attach_note_structure(table, head: NoteHead, document_structure, index) -> None:
    if document_structure is None:
        return
    identity = head.identity
    references = [
        str(getattr(identity, "sequence_reference", "") or ""),
    ]
    if head.reference and head.child_reference:
        references.append(combine_reference(head.reference, head.child_reference))
    references.append(str(head.reference or ""))
    node = None
    for reference in dict.fromkeys(value for value in references if value):
        candidates = [
            candidate
            for candidate in index.get(reference, [])
            if candidate.page == head.page
        ]
        unique = {candidate.node_id: candidate for candidate in candidates}
        if len(unique) == 1:
            node = next(iter(unique.values()))
            break
    if node is None:
        table.reasons.append("note_structure_node_unmatched")
        return
    table.parent_node_id = node.node_id
    table.context_path = document_structure.context_path(node.node_id)
    table.context_kind = "note_continuation" if head.continuation else "note"
    table.evidence[0].update({
        "note_node_id": node.node_id,
        "note_path": list(table.context_path),
        "heading_start_line": head.start,
        "heading_segment_line_count": len(head.lines),
        "segment_policy": "heading_order_on_page",
    })


def extract_note_tables(pages, note_page_numbers, *, grammar=None, fallback_scope="unknown",
                        default_currency="", default_unit="",
                        default_currency_source="", default_unit_source="",
                        document_structure=None
                        ) -> tuple[list[Any], list[NoteHead], dict[str, Any]]:
    grammar = grammar or load_grammar()[0]
    pages = coerce_pages(pages)
    heads, structure_records, unresolved_records = _discover_note_heads(
        pages, note_page_numbers, fallback_scope=fallback_scope,
    )
    page_by_number = {page.page_number: page for page in pages}
    structure_index = _note_structure_index(document_structure)
    tables, rejected = [], []
    for head in heads:
        page = page_by_number.get(head.page)
        if page is None:
            rejected.append({"page": head.page, "reference": head.reference, "reason": "page_missing"})
            continue
        table, reason = _note_table_from_head(
            head, page, grammar,
            default_currency=default_currency,
            default_unit=default_unit,
            default_currency_source=default_currency_source,
            default_unit_source=default_unit_source,
        )
        if table is None:
            rejected.append({
                "page": head.page,
                "reference": head.reference,
                "child_reference": head.child_reference,
                "title": head.title,
                "heading_start_line": head.start,
                "heading_segment_line_count": len(head.lines),
                "reason": (
                    "heading_segment_has_no_numeric_rows"
                    if reason == "no_numeric_rows" else reason
                ),
            })
            continue
        _attach_note_structure(table, head, document_structure, structure_index)
        tables.append(table)
    by_signature: dict[tuple[str, str, str], Any] = {}
    for table in tables:
        signature = (
            str(table.evidence[0].get("note_reference") or ""),
            " ".join(table.evidence[0].get("scope_basis", "").split()),
            normalize_text(table.title),
        )
        previous = by_signature.get(signature)
        if previous is not None and previous.page is not None and table.page == previous.page + 1:
            table.continuation_of = previous.id
            table.evidence[0]["continuation_link"] = {
                "parent_table_id": previous.id,
                "note_reference": signature[0],
                "table_signature": signature[2],
            }
            _inherit_continuation_headers(table, previous)
        by_signature[signature] = table
    diagnostics = {
        "producer": "generic_note_extractor",
        "note_head_count": len(heads),
        "note_table_count": len(tables),
        "rejected_heads": rejected,
        "multi_table_note_pages": sorted({
            table.page for table in tables
            if sum(item.page == table.page for item in tables) > 1
        }),
        "scope_counts": dict(Counter(table.scope for table in tables)),
        "title_identity_counts": _identity_status_counts(heads),
        "title_structure_counts": dict(Counter(
            item["kind"] for item in structure_records
        )),
        "title_structure_records": list(structure_records),
        "unresolved_title_records": list(unresolved_records),
        "identity_records": [
            head.identity.to_dict() for head in heads if head.identity is not None
        ],
        "boundary": "GENERIC NOTE TABLES ONLY; no issuer-specific analyzer was called",
        "structure_note_heading_count": len(
            document_structure.of_kind("note_heading", "note_continuation")
        ) if document_structure is not None else 0,
    }
    return tables, heads, diagnostics


def _term(terminology, label):
    if terminology is None or not label:
        return "", "", ""
    try:
        matches = terminology.match(label)
    except (AttributeError, TypeError, ValueError):
        return "", "", ""
    if len(matches) != 1:
        return "", "", ""
    winner = matches[0]
    if winner.get("requires_review") or float(winner.get("match_score") or 0) < 0.94:
        return "", "", f"{winner.get('match_basis') or 'candidate'}:{float(winner.get('match_score') or 0):.3f}"
    return str(winner.get("id") or ""), str(winner.get("standard_name") or ""), str(
        winner.get("match_basis") or "terminology"
    )


def _main_fallback(main_facts, note_reference, scope, child_reference=""):
    target_reference = (
        parse_reference(note_reference)[0],
        parse_reference(child_reference)[0] or parse_reference(note_reference)[1],
    )
    exact_candidates = {
        (fact.concept_id, str(fact.evidence.get("standard_label") or ""))
        for fact in main_facts
        if (
            parse_reference(fact.evidence.get("note_reference"))[0],
            parse_reference(fact.evidence.get("note_reference"))[1]
            or parse_reference(fact.evidence.get("note_child_reference"))[0],
        ) == target_reference
        and str(fact.scope or "unknown") == scope
        and fact.concept_id
    }
    if exact_candidates:
        return (
            next(iter(exact_candidates))
            if len(exact_candidates) == 1 else ("", "")
        )
    if target_reference[1]:
        return "", ""
    parent_candidates = {
        (fact.concept_id, str(fact.evidence.get("standard_label") or ""))
        for fact in main_facts
        if parse_reference(fact.evidence.get("note_reference"))[0]
        == target_reference[0]
        and not (
            parse_reference(fact.evidence.get("note_reference"))[1]
            or parse_reference(fact.evidence.get("note_child_reference"))[0]
        )
        and str(fact.scope or "unknown") == scope
        and fact.concept_id
    }
    return next(iter(parent_candidates)) if len(parent_candidates) == 1 else ("", "")


def _note_role(label):
    compact = _compact(label)
    if compact in TOTAL_LABELS or compact in NET_VALUE_LABELS:
        return "note_total"
    if compact in SUBTOTAL_LABELS:
        return "note_subtotal"
    return "note_detail"


def _period_key(fact):
    period = fact.period
    return (period.kind, period.as_of, period.start_date, period.end_date, period.restatement)


def _attach_internal_components(note_facts, tables):
    by_table = defaultdict(list)
    for fact in note_facts:
        by_table[str(fact.evidence.get("table_id") or "")].append(fact)
    groups = 0
    for table in tables:
        facts = by_table.get(table.id, [])
        by_column = defaultdict(list)
        for fact in facts:
            by_column[int(fact.evidence.get("column_index") or 0)].append(fact)
        for column_facts in by_column.values():
            column_facts.sort(key=lambda item: int(item.evidence.get("row_index") or 0))
            components = []
            for offset, fact in enumerate(column_facts):
                if fact.measure_role == "note_detail":
                    components.append(fact.id)
                elif fact.measure_role in {"note_subtotal", "note_total"} and len(components) >= 2:
                    fact.evidence["component_fact_ids"] = list(components)
                    groups += 1
                    components = []
                elif fact.measure_role in {"note_subtotal", "note_total"}:
                    components = []
    return groups


def _pending_from_cell(table, cell, reasons):
    currency_sources = dict(table.evidence[0].get("column_currency_sources") or {})
    unit_sources = dict(table.evidence[0].get("column_unit_sources") or {})
    return {
        "table_id": table.id,
        "page": cell.page,
        "row": cell.row,
        "column": cell.column,
        "label": cell.label,
        "raw_amount": cell.raw_amount,
        "reasons": list(dict.fromkeys(reasons)),
        "bbox": cell.bbox,
        "method": cell.method,
        "confidence": cell.confidence,
        "region_id": getattr(cell, "region_id", ""),
        "label_source": cell.label_source,
        "amount_source": cell.amount_source,
        "evidence": {
            "table_title": table.title,
            "table_id": table.id,
            "note_reference": table.evidence[0].get("note_reference"),
            "note_physical_reference": table.evidence[0].get("note_physical_reference", ""),
            "note_identity": dict(table.evidence[0].get("note_identity") or {}),
            "statement_type": NOTE_STATEMENT,
            "bbox": cell.bbox,
            "page_method": table.source_method,
            "label_source": cell.label_source,
            "amount_source": cell.amount_source,
            "region_id": getattr(cell, "region_id", ""),
            "period": dict(cell.period),
            "scope": cell.scope,
            "currency": cell.currency,
            "unit": cell.unit,
            "currency_source": (
                (
                    currency_sources.get(str(cell.column))
                    or table.evidence[0].get("currency_source")
                    or "cell_or_table_header"
                )
                if cell.currency else "unbound"
            ),
            "unit_source": (
                (
                    unit_sources.get(str(cell.column))
                    or table.evidence[0].get("unit_source")
                    or "cell_or_table_header"
                )
                if cell.unit else "unbound"
            ),
            "concept_id": cell.concept_id,
        },
    }


def _year_from_text(value) -> str:
    match = re.search(r"(20\d{2})年", str(value or ""))
    return match.group(1) if match else ""


def _period_from_label(label, kind="as_of"):
    year = _year_from_text(label)
    if not year:
        return {}
    if kind == "flow" or "年度" in str(label or ""):
        return {"year": year, "kind": "flow", "restatement": "unknown"}
    return {"year": year, "kind": "as_of", "restatement": "unknown"}


def _period_from_column_header(table, column_index, kind="as_of"):
    if not 0 <= column_index < len(table.columns):
        return {}
    header = " ".join(table.columns[column_index].header_texts or [])
    return _period_from_label(header, kind=kind)


def _fallback_period(table, cell, *, default_year, period_kind="as_of"):
    period = dict(cell.period or {})
    if period.get("year"):
        return period, "column_bound"
    label_period = _period_from_label(cell.label, kind=period_kind)
    if label_period:
        return label_period, "row_label"
    header_period = _period_from_column_header(table, cell.column, kind=period_kind)
    if header_period:
        return header_period, "column_header"
    if default_year:
        try:
            current_year = int(default_year)
        except ValueError:
            current_year = 0
        compact_label = _compact(cell.label)
        terminal_label = compact_label in {
            "净额", "账面价值", "账面净值", "公允价值", "期末余额", "年末余额",
            "合计", "小计",
        }
        if current_year and terminal_label:
            return {
                "year": str(current_year),
                "kind": period_kind,
                "restatement": "unknown",
            }, "report_year_terminal_label"
        if len(table.columns) == 2 and cell.column in (0, 1):
            year = current_year - cell.column
            return {
                "year": str(year),
                "kind": period_kind,
                "restatement": "unknown",
            }, "report_year_two_column"
    return period, "unbound"


def facts_from_note_tables(tables, main_facts, terminology=None, *, entity="unknown",
                           document_sha256="", default_year=""
                           ) -> tuple[list[AmountFact], list[dict[str, Any]], dict[str, Any]]:
    from .facts import amount_cells_from_table

    note_facts: list[AmountFact] = []
    pending: list[dict[str, Any]] = []
    projected_amount_count = 0
    title_concepts = {}
    period_kind_by_reference = {}
    for main in main_facts:
        evidence = dict(main.evidence or {})
        parent, child = parse_reference(evidence.get("note_reference"))
        child = child or parse_reference(evidence.get("note_child_reference"))[0]
        if parent:
            period_kind_by_reference.setdefault(
                (parent, child),
                main.period.kind if main.period.kind in {"as_of", "flow"} else "as_of",
            )
    for table in tables:
        title_ids = {
            _term(terminology, text)[:2]
            for text in (table.title, table.evidence[0].get("parent_title") or "")
            if text
        }
        title_ids.discard(("", ""))
        title_concept = next(iter(title_ids)) if len(title_ids) == 1 else ("", "")
        if not title_concept[0]:
            title_concept = _main_fallback(
                main_facts,
                str(table.evidence[0].get("note_reference") or ""),
                table.scope,
                str(table.evidence[0].get("note_child_reference") or ""),
            )
        title_concepts[table.id] = title_concept
        row_by_index = {row.index: row for row in table.rows}
        table_cells, _ = amount_cells_from_table(table, terminology, profile_hints=None)
        numeric_rows = {cell.row for cell in table_cells if cell.value is not None}
        projected_amount_count += len(table_cells)
        for cell in table_cells:
            row = row_by_index.get(cell.row)
            table_parent, table_child = parse_reference(
                table.evidence[0].get("note_reference")
            )
            table_child = table_child or str(
                table.evidence[0].get("note_child_reference") or ""
            )
            period_kind = period_kind_by_reference.get(
                (table_parent, table_child),
                "flow" if table.columns and table.columns[0].role == "flow" else "as_of",
            )
            period, period_basis = _fallback_period(
                table,
                cell,
                default_year=default_year,
                period_kind=period_kind,
            )
            if period:
                cell.period = period
            role = _note_role(row.label if row is not None else cell.label)
            role_basis = "row_label"
            if role == "note_detail" and len(numeric_rows) == 1:
                role = "note_total"
                role_basis = "single_row_note_table"
            concept_id, concept_name, basis = cell.concept_id, cell.concept_name, cell.concept_match_basis
            concept_kind = cell.concept_kind
            if role in {"note_total", "note_subtotal"} and title_concept[0]:
                concept_id, concept_name = title_concept[0], title_concept[1] or title_concept[0]
                basis = "note_title"
                concept_kind = "canonical"
            reasons = list(cell.reasons)
            if cell.period.get("year"):
                reasons = [
                    reason for reason in reasons
                    if reason != "period_unbound"
                ]
            if role in {"note_total", "note_subtotal"} and title_concept[0]:
                reasons = [
                    reason for reason in reasons
                    if reason not in {
                        "concept_unknown", "concept_ambiguous",
                        "concept_candidate_review",
                    }
                ]
            if not concept_id:
                concept_id = f"note_raw:{normalize_text(cell.label)}"
                reasons = [
                    reason for reason in reasons
                    if reason not in {
                        "concept_unknown", "concept_ambiguous",
                        "concept_candidate_review",
                    }
                ]
                basis = "raw_label"
                concept_kind = "contextual_role"
            if not cell.period.get("year"):
                reasons.append("period_unbound")
            if cell.scope in {"", "unknown"}:
                reasons.append("scope_unbound")
            if not cell.currency:
                reasons.append("currency_unbound")
            if not cell.unit:
                reasons.append("unit_unbound")
            currency_sources = dict(
                table.evidence[0].get("column_currency_sources") or {}
            )
            unit_sources = dict(table.evidence[0].get("column_unit_sources") or {})
            currency_source = (
                currency_sources.get(str(cell.column))
                or table.evidence[0].get("currency_source")
                or ("cell_or_table_header" if cell.currency else "unbound")
            )
            unit_source = (
                unit_sources.get(str(cell.column))
                or table.evidence[0].get("unit_source")
                or ("cell_or_table_header" if cell.unit else "unbound")
            )
            if concept_kind != "canonical":
                context_only_reasons = list(reasons)
                pending_cell = cell
                if currency_source == "main_statement_context":
                    context_only_reasons.append("currency_unbound")
                    pending_cell = replace(pending_cell, currency="")
                if unit_source == "main_statement_context":
                    context_only_reasons.append("unit_unbound")
                    pending_cell = replace(pending_cell, unit="")
                if pending_cell is not cell:
                    pending.append(_pending_from_cell(
                        table,
                        pending_cell,
                        list(dict.fromkeys(context_only_reasons)),
                    ))
                    continue
            if cell.value is None or any(reason in reasons for reason in (
                "period_unbound", "scope_unbound", "currency_unbound", "unit_unbound",
                "invalid_amount", "concept_ambiguous",
            )):
                pending.append(_pending_from_cell(table, cell, reasons))
                continue
            note_reference = str(table.evidence[0].get("note_reference") or "")
            note_identity = dict(table.evidence[0].get("note_identity") or {})
            note_child_reference = str(
                table.evidence[0].get("note_child_reference") or ""
            )
            resolved_note_reference = (
                combine_reference(note_reference, note_child_reference)
                if note_child_reference else note_reference
            )
            period = _period_object(cell.period)
            binding_kind = "complete" if concept_kind == "canonical" else "contextual_only"
            fact = AmountFact(
                id=f"NFACT-{table.id}-{cell.row}-{cell.column}",
                document_sha256=document_sha256,
                raw_amount=cell.raw_amount,
                value=cell.value,
                page=cell.page,
                location=f"note-table:{table.id}:row:{cell.row}:column:{cell.column}",
                entity=entity or "unknown",
                scope=cell.scope,
                concept_id=concept_id,
                period=period,
                measure_role=role,
                currency=cell.currency,
                unit=cell.unit,
                source_type="CITED_NOTE",
                source_path=(note_reference,) if note_reference else (),
                method=cell.method,
                confidence=cell.confidence,
                evidence={
                    "raw_label": cell.label,
                    "standard_label": concept_name,
                    "statement_type": NOTE_STATEMENT,
                    "table_id": table.id,
                    "table_title": table.title,
                    "row_index": cell.row,
                    "column_index": cell.column,
                    "column_headers": list(table.columns[cell.column].header_texts)
                    if 0 <= cell.column < len(table.columns) else [],
                    "column_role": table.columns[cell.column].role
                    if 0 <= cell.column < len(table.columns) else "",
                    "period": cell.period,
                    "period_basis": period_basis,
                    "restatement": str(cell.period.get("restatement") or "unknown"),
                    "note_reference": note_reference,
                    "table_note_reference": "",
                    "row_note_reference": resolved_note_reference,
                    "note_reference_source": "note_heading",
                    "note_reference_confidence": (
                        "explicit" if resolved_note_reference else "none"
                    ),
                    "note_physical_reference": table.evidence[0].get("note_physical_reference", ""),
                    "note_identity": note_identity,
                    "note_identity_status": note_identity.get("status", ""),
                    "note_identity_basis": note_identity.get("basis", ""),
                    "note_child_reference": note_child_reference,
                    "bbox": cell.bbox,
                    "source_text": f"{cell.label} {cell.raw_amount}".strip(),
                    "page_method": table.source_method,
                    "concept_match_basis": basis,
                    "concept_kind": concept_kind,
                    "binding_kind": binding_kind,
                    "row_role": row.role if row is not None else "item",
                    "role_basis": role_basis,
                    "row_level": cell.row_level,
                    "parent_row": cell.parent_row,
                    "parent_label": cell.parent_label,
                    "label_source": cell.label_source,
                    "amount_source": cell.amount_source,
                    "currency_source": (
                        currency_source if cell.currency else "unbound"
                    ),
                    "unit_source": (
                        unit_source if cell.unit else "unbound"
                    ),
                    "region_id": getattr(cell, "region_id", ""),
                },
            )
            note_facts.append(fact)
    linked = link_main_facts(note_facts, main_facts)
    internal_groups = _attach_internal_components(note_facts, tables)
    diagnostics = {
        "producer": "generic_note_extractor",
        "note_table_count": len(tables),
        "note_fact_count": len(note_facts),
        "note_detail_count": sum(fact.measure_role == "note_detail" for fact in note_facts),
        "note_subtotal_count": sum(fact.measure_role == "note_subtotal" for fact in note_facts),
        "note_total_count": sum(fact.measure_role == "note_total" for fact in note_facts),
        "linked_main_fact_count": linked,
        "internal_component_group_count": internal_groups,
        "pending_count": len(pending),
        "pending_reason_counts": summarize_pending_reasons(pending),
        "evidence_summary": summarize_evidence([*note_facts, *pending]),
        "amount_projection_alignment": {
            "note_table_count": len(tables),
            "note_fact_count": len(note_facts),
            "note_pending_count": len(pending),
            "projected_amount_count": len(note_facts) + len(pending),
            "amount_cell_count": projected_amount_count,
            "consistent": len(note_facts) + len(pending) == projected_amount_count,
        },
        "boundary": "GENERIC NOTE FACTS ONLY; matching uses metadata and never target amounts",
    }
    return note_facts, pending, diagnostics


def _first_scope_page(pages):
    for page in pages:
        text = str(page.raw or page.text or "")
        for line in text.splitlines():
            if _scope_from_line(line):
                return page.page_number
    return None


def _fallback_note_page_numbers(pages):
    return [
        page.page_number for page in pages
        if any(marker in str(page.raw or page.text or "") for marker in (
            "财务报表附注", "財務報表附註", "财务报表项目附注",
        ))
    ]


def main_statement_context_defaults(
    main_facts: Iterable[AmountFact],
    *,
    minimum_support: int = 2,
) -> dict[str, Any]:
    """Derive issuer-neutral context defaults only from stable main facts."""
    facts = [
        fact for fact in main_facts
        if str((fact.evidence or {}).get("statement_type") or "") in MAIN_STATEMENTS
    ]

    def unique_value(attribute: str) -> tuple[str, int, str]:
        values = [
            str(getattr(fact, attribute) or "").strip()
            for fact in facts
        ]
        counts = Counter(value for value in values if value)
        if len(counts) == 1:
            value, count = next(iter(counts.items()))
            if count >= minimum_support:
                return value, count, "unique"
            return "", count, "not_available"
        if len(counts) > 1:
            return "", sum(counts.values()), "conflict"
        return "", 0, "not_available"

    currency, currency_count, currency_status = unique_value("currency")
    unit, unit_count, unit_status = unique_value("unit")
    return {
        "currency": currency,
        "currency_fact_count": currency_count,
        "currency_status": currency_status,
        "unit": unit,
        "unit_fact_count": unit_count,
        "unit_status": unit_status,
    }


def extract_note_facts(*, pages, note_page_numbers: Iterable[int] | None = None,
                       main_facts=(), meta=None, source=None, terminology=None,
                       note_rules=None, presentation_rules=None,
                       range_source: str | None = None,
                       document_structure=None) -> tuple[list[AmountFact], dict[str, Any]]:
    """Production entry point used by the processing service."""
    meta = meta or {}
    source = source or {}
    pages = coerce_pages(pages)
    explicit_range = note_page_numbers is not None
    if note_page_numbers is None:
        note_page_numbers = _fallback_note_page_numbers(pages)
        range_source = range_source or "text_fallback"
    else:
        range_source = range_source or "explicit"
    declared_page_numbers = sorted({
        int(number) for number in note_page_numbers if number is not None
    })
    available_page_numbers = {page.page_number for page in pages}
    note_page_numbers = [
        number for number in declared_page_numbers if number in available_page_numbers
    ]
    excluded_pages = [
        {"page": number, "reason": "page_missing"}
        for number in declared_page_numbers if number not in available_page_numbers
    ]
    first_scope_page = _first_scope_page(pages)
    scope_candidates = _main_scopes(main_facts)
    fallback_scope = next(iter(scope_candidates)) if len(scope_candidates) == 1 else "unknown"
    main_context_defaults = main_statement_context_defaults(main_facts)
    profile_currency = str(meta.get("profile_currency") or source.get("currency") or "")
    profile_unit = str(meta.get("profile_unit") or source.get("unit") or "")
    if profile_currency:
        default_currency = profile_currency
        default_currency_source = "profile_or_source"
    elif main_context_defaults["currency"]:
        default_currency = str(main_context_defaults["currency"])
        default_currency_source = "main_statement_context"
    else:
        default_currency = ""
        default_currency_source = "unbound"
    if profile_unit:
        default_unit = profile_unit
        default_unit_source = "profile_or_source"
    elif main_context_defaults["unit"]:
        default_unit = str(main_context_defaults["unit"])
        default_unit_source = "main_statement_context"
    else:
        default_unit = ""
        default_unit_source = "unbound"
    tables, heads, table_diagnostics = extract_note_tables(
        pages, note_page_numbers, fallback_scope=fallback_scope,
        default_currency=default_currency,
        default_unit=default_unit,
        default_currency_source=default_currency_source,
        default_unit_source=default_unit_source,
        document_structure=document_structure,
    )
    entity = str(meta.get("company") or source.get("company") or "unknown")
    document_sha256 = str(
        source.get("sha256")
        or (source.get("diagnostics") or {}).get("input", {}).get("sha256")
        or ""
    )
    facts, pending, fact_diagnostics = facts_from_note_tables(
        tables, list(main_facts), terminology, entity=entity,
        document_sha256=document_sha256,
        default_year=str(meta.get("year") or source.get("year") or ""),
    )
    diagnostics = {
        **table_diagnostics,
        **fact_diagnostics,
        "main_statement_context_defaults": main_context_defaults,
        "currency_context_source_counts": dict(Counter(
            str(table.evidence[0].get("currency_source") or "unbound")
            for table in tables
        )),
        "unit_context_source_counts": dict(Counter(
            str(table.evidence[0].get("unit_source") or "unbound")
            for table in tables
        )),
        "first_scope_page": first_scope_page,
        "note_pages_considered": len(note_page_numbers),
        "range": {
            "range_source": range_source,
            "declared_pages": len(declared_page_numbers),
            "declared_page_numbers": declared_page_numbers,
            "used_pages": len(note_page_numbers),
            "used_page_numbers": note_page_numbers,
            "excluded_pages": excluded_pages,
            "fallback": not explicit_range,
            "fallback_reason": (
                "explicit_note_range_not_supplied" if not explicit_range else ""
            ),
        },
        "pending_items": pending,
    }
    return facts, diagnostics


__all__ = [
    "NOTE_IDENTITY_STATUSES",
    "NoteHead",
    "NoteIdentity",
    "discover_note_heads",
    "extract_note_facts",
    "extract_note_tables",
    "facts_from_note_tables",
    "main_statement_context_defaults",
]
