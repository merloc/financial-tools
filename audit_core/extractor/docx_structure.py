"""Build a document structure tree for native DOCX block nodes."""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable

from audit_core.contracts.structure import DocumentStructure, StructureNode
from audit_core.extraction.amounts import detect_currency_unit
from audit_core.facts import MAIN_STATEMENTS
from audit_core.note_refs import (
    combine_reference,
    leading_reference,
    parse_reference,
)

from .grammar import load_grammar
from .headers import YEAR_RE, classify_statement, normalize_text, scope_from_text


_NOTE_HEADER_MARKERS = (
    "财务报表附注", "財務報表附註", "财务报表项目附注", "财务报表附注及重大会计政策",
    "补充资料", "補充資料",
    "NOTES TO THE CONSOLIDATED FINANCIAL STATEMENTS",
    "NOTES TO THE FINANCIAL STATEMENTS",
)
_CONTINUATION_RE = re.compile(
    r"(?:\s*[-－—–]\s*(?:续|續)\s*$|\s*[（(]\s*(?:续|續|continued)\s*[）)]\s*$|"
    r"\s*[-－—–]\s*continued\s*$)",
    re.IGNORECASE,
)
_MULTI_NUMBER = re.compile(r"^\s*(\d{1,3}(?:\.\d+)+)\s+(.+?)\s*$")
_TOP_NUMBER = re.compile(r"^\s*(\d{1,3})(?:\s*[.．、]\s*|\s+)(.+?)\s*$")
_PAREN_NUMBER = re.compile(
    r"^\s*[（(]\s*([A-Za-z0-9]{1,4}|[ivxlcdm]{1,8})\s*[）)]\s*(.+?)\s*$"
)
_SENTENCE_MARKERS = ("。", "；", ";")
_DASHES = {"-", "－", "–", "—", "―"}


def stable_id(prefix: str, *parts: Any) -> str:
    payload = "|".join(str(part or "") for part in parts)
    return f"{prefix}-{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}"


def node_docx_meta(page: Any) -> dict[str, Any]:
    if isinstance(page, dict):
        extra = dict(page.get("extra") or {})
    else:
        extra = dict(getattr(page, "extra", {}) or {})
    return dict(extra.get("docx") or {})


def _node_value(page: Any, name: str, default: Any = None) -> Any:
    if isinstance(page, dict):
        return page.get(name, default)
    return getattr(page, name, default)


def compact_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def is_note_header_line(value: Any) -> bool:
    compact = normalize_text(value).casefold()
    return any(
        normalize_text(marker).casefold() in compact
        for marker in _NOTE_HEADER_MARKERS
    )


def strip_continuation(value: Any) -> tuple[str, bool]:
    text = compact_text(value)
    continuation = bool(_CONTINUATION_RE.search(text))
    base = _CONTINUATION_RE.sub("", text).strip()
    return base or text, continuation


def _looks_like_sentence(value: str, *, max_length: int = 96) -> bool:
    text = compact_text(value)
    if not text or len(text) > max_length:
        return True
    if any(marker in text for marker in _SENTENCE_MARKERS):
        return True
    if text.endswith(".") and not text.upper().endswith(("CO.", "LTD.", "INC.", "PLC.")):
        return True
    return False


def _paragraph_heading_strength(meta: dict[str, Any]) -> int:
    if meta.get("style_level") is not None:
        return 3
    if meta.get("outline_level") is not None:
        return 2
    if meta.get("bold"):
        return 1
    return 0


def _term_candidates(grammar: dict[str, Any], statement_type: str) -> list[str]:
    terms = [
        compact_text(term)
        for term in grammar.get("title_terms", {}).get(statement_type, [])
    ]
    return sorted((term for term in terms if term), key=len, reverse=True)


def _main_title_from_line(
    line: str,
    grammar: dict[str, Any],
    *,
    from_header: bool = False,
) -> tuple[str, str, bool] | None:
    text = compact_text(line)
    if not text:
        return None
    statement_type = classify_statement(text, grammar)
    if statement_type not in MAIN_STATEMENTS:
        return None
    if not from_header and _looks_like_sentence(text, max_length=120):
        return None
    normalized = normalize_text(text)
    folded = normalized.casefold()
    term = next(
        (item for item in _term_candidates(grammar, statement_type)
         if normalize_text(item).casefold() in folded),
        "",
    )
    if not term:
        return statement_type, text, False
    search_term = normalize_text(term)
    index = folded.find(search_term.casefold())
    if index < 0:
        return statement_type, text, False
    before = normalized[:index]
    raw_term = term if term.isascii() else normalized[index:index + len(search_term)]
    scope_words = ("合并及公司", "合併及公司", "合并备考", "合併備考", "公司备考", "公司備考",
                   "合并", "合併", "母公司", "公司", "本集团", "本集團", "本公司")
    scope_match = ""
    for word in scope_words:
        if before.endswith(word):
            scope_match = word
            break
    title = f"{scope_match}{raw_term}"
    continuation = bool(
        re.search(r"(?:[（(]\s*(?:续|續)\s*[）)]|(?:-|—)\s*续|continued)", folded)
    )
    if continuation:
        title = f"{title} - 续"
    return statement_type, title, continuation


def _scope_for_text(
    value: str,
    *,
    header_lines: Iterable[str] = (),
    fallback: str = "unknown",
) -> tuple[str, list[str]]:
    text = compact_text(value)
    header_items = [
        compact_text(item) for item in header_lines
        if compact_text(item)
        and not re.search(r"有限公司|股份有限公司|CO\s*[,.]?\s*LTD", compact_text(item), re.I)
    ]
    title_scopes = scope_from_text(text)
    folded = normalize_text(text).casefold()
    if "合并及公司" in text or ("consolidated" in folded and "of the company" in folded):
        return "unknown", ["合并", "母公司"]
    if "合并备考" in text or "合并财务报表" in text or "consolidated" in folded:
        if "of the company" in folded:
            return "母公司", ["母公司"]
        return "合并", ["合并"]
    if (
        "公司财务报表" in text
        or "公司备考财务报表" in text
        or "母公司" in text
        or "本公司" in text
        or "of the company" in folded
        or "parent company" in folded
    ):
        return "母公司", ["母公司"]
    if len(title_scopes) == 1:
        return title_scopes[0], title_scopes
    if len(title_scopes) > 1:
        return "unknown", title_scopes
    header_scopes = scope_from_text("\n".join(header_items))
    if len(header_scopes) == 1:
        return header_scopes[0], header_scopes
    if len(header_scopes) > 1:
        return "unknown", header_scopes
    return fallback, [fallback] if fallback != "unknown" else []


def _context_dimensions(
    title: str,
    header_lines: Iterable[str],
    *,
    scope: str,
    fallback_scope: str,
) -> dict[str, Any]:
    combined = "\n".join([title, *(compact_text(item) for item in header_lines if item)])
    currency, unit = detect_currency_unit(combined)
    year_match = YEAR_RE.search(combined)
    period = year_match.group(1) if year_match else ""
    return {
        "scope": scope if scope != "unknown" else fallback_scope,
        "period": period,
        "currency": currency,
        "unit": unit,
    }


def _section_data(pages: Iterable[Any]) -> tuple[
    dict[int, list[str]],
    dict[int, list[list[str]]],
    dict[int, list[int]],
]:
    header_lines: dict[int, list[str]] = defaultdict(list)
    header_variants: dict[int, list[list[str]]] = defaultdict(list)
    section_blocks: dict[int, list[int]] = defaultdict(list)
    for index, page in enumerate(pages):
        meta = node_docx_meta(page)
        section_index = int(meta.get("section_index") or 0)
        block_index = int(meta.get("block_index") if meta.get("block_index") is not None else index)
        section_blocks[section_index].append(block_index)
        for line in meta.get("section_header_texts") or []:
            text = compact_text(line)
            if text and text not in header_lines[section_index]:
                header_lines[section_index].append(text)
        for variant in meta.get("header_variants") or []:
            lines = [
                compact_text(line)
                for line in (*variant.get("lines", []), *variant.get("table_lines", []))
                if compact_text(line)
            ]
            if lines:
                header_variants[section_index].append(lines)
    return header_lines, header_variants, section_blocks


def _first_section_main_title(
    section_index: int,
    header_lines: dict[int, list[str]],
    header_variants: dict[int, list[list[str]]],
    grammar: dict[str, Any],
) -> tuple[str, str, bool] | None:
    variants = header_variants.get(section_index) or []
    if not variants and header_lines.get(section_index):
        variants = [header_lines[section_index]]
    candidates = []
    for lines in variants:
        for line in lines:
            parsed = _main_title_from_line(line, grammar, from_header=True)
            if parsed is not None:
                candidates.append(parsed)
    return next(
        (item for item in candidates if not item[2]),
        candidates[0] if candidates else None,
    )


def _section_main_titles(
    section_index: int,
    header_lines: dict[int, list[str]],
    header_variants: dict[int, list[list[str]]],
    grammar: dict[str, Any],
) -> list[tuple[str, str, bool]]:
    """Return one best title per statement type found in section variants."""

    variants = header_variants.get(section_index) or []
    if not variants and header_lines.get(section_index):
        variants = [header_lines[section_index]]
    by_type: dict[str, tuple[str, str, bool]] = {}
    for lines in variants:
        for line in lines:
            parsed = _main_title_from_line(line, grammar, from_header=True)
            if parsed is None:
                continue
            statement_type = parsed[0]
            existing = by_type.get(statement_type)
            if existing is None or (existing[2] and not parsed[2]):
                by_type[statement_type] = parsed
    return list(by_type.values())


def _section_note_header_text(
    section_index: int,
    header_lines: dict[int, list[str]],
    header_variants: dict[int, list[list[str]]],
) -> str:
    variants = header_variants.get(section_index) or []
    if not variants and header_lines.get(section_index):
        variants = [header_lines[section_index]]
    for lines in variants:
        for line in lines:
            if is_note_header_line(line):
                return line
    lines = header_lines.get(section_index) or []
    return next((line for line in lines if is_note_header_line(line)), "")


def _contiguous_runs(values: list[int]) -> list[list[int]]:
    if not values:
        return []
    runs = [[values[0]]]
    for value in values[1:]:
        if value == runs[-1][-1] + 1:
            runs[-1].append(value)
        else:
            runs.append([value])
    return runs


def _heading_from_paragraph(
    text: str,
    meta: dict[str, Any],
    grammar: dict[str, Any],
) -> dict[str, Any] | None:
    source = compact_text(text)
    if not source:
        return None
    numbering = dict(meta.get("numbering") or {})
    label = compact_text(numbering.get("label") or "")
    display = source
    if (
        label
        and numbering.get("kind") == "numbering"
        and not normalize_text(source).startswith(normalize_text(label))
    ):
        display = f"{label} {source}"

    chapter_ref, chapter_title = leading_reference(display)
    is_chinese_chapter = bool(
        re.match(r"^\s*[一二三四五六七八九十百]+\s*[、.．]", display)
    )
    if chapter_ref and is_chinese_chapter:
        continuation = bool(_CONTINUATION_RE.search(display))
        base_title, _ = strip_continuation(chapter_title)
        if not _looks_like_sentence(base_title, max_length=90):
            return {
                "kind": "chapter",
                "display": display,
                "title": base_title,
                "reference": chapter_ref,
                "continuation": continuation,
                "numbering": numbering,
            }

    multi = _MULTI_NUMBER.match(display)
    if multi:
        reference = multi.group(1)
        title, continuation = strip_continuation(multi.group(2))
        if not _looks_like_sentence(title, max_length=110):
            return {
                "kind": "multilevel",
                "display": display,
                "title": title,
                "reference": reference,
                "level": reference.count(".") + 1,
                "continuation": continuation,
                "numbering": numbering,
            }

    paren = _PAREN_NUMBER.match(display)
    if paren:
        title, continuation = strip_continuation(paren.group(2))
        if (
            not _looks_like_sentence(title, max_length=96)
            and _paragraph_heading_strength(meta) >= 0
        ):
            return {
                "kind": "subheading",
                "display": display,
                "title": title,
                "reference": paren.group(1),
                "level": 2,
                "continuation": continuation,
                "numbering": numbering,
            }

    top = _TOP_NUMBER.match(display)
    if top:
        number = top.group(1)
        title, continuation = strip_continuation(top.group(2))
        strong = _paragraph_heading_strength(meta) > 0
        if number.isdigit() and len(number) == 4:
            top = None
        elif top and (
            strong
            or (
                not _looks_like_sentence(title, max_length=96)
                and (len(title) <= 70)
            )
        ):
            return {
                "kind": "top_note",
                "display": display,
                "title": title,
                "reference": number,
                "level": 1,
                "continuation": continuation,
                "numbering": numbering,
            }

    # Bold/Heading-style paragraphs without a number are retained as
    # unnumbered subheadings.  They are structural context, not note targets.
    if _paragraph_heading_strength(meta) > 0:
        base_title, continuation = strip_continuation(source)
        if (
            not _looks_like_sentence(base_title, max_length=90)
            and classify_statement(base_title, grammar) not in MAIN_STATEMENTS
            and not is_note_header_line(base_title)
        ):
            return {
                "kind": "unnumbered",
                "display": source,
                "title": base_title,
                "reference": "",
                "level": 1,
                "continuation": continuation,
                "numbering": numbering,
            }
    return None


def _table_heading_pages(pages: list[Any]) -> list[dict[str, Any]]:
    """Expose title-only tables as structural paragraph candidates."""

    groups: dict[int, list[Any]] = defaultdict(list)
    for page in pages:
        if str(_node_value(page, "node_type", "")) != "table_row":
            continue
        table_index = _node_value(page, "table_index")
        if table_index is not None:
            groups[int(table_index)].append(page)
    result = []
    for table_index, rows in sorted(groups.items()):
        texts = []
        has_financial = False
        for page in rows:
            meta = node_docx_meta(page)
            cells = list(meta.get("row_cells") or [])
            if not cells:
                cells = [
                    {"text": value}
                    for value in (_node_value(page, "cells", []) or [])
                ]
            for cell in cells:
                text = compact_text(cell.get("text") or "")
                if not text:
                    continue
                if text not in texts:
                    texts.append(text)
                compact = text.replace(",", "").replace("，", "").strip()
                if compact in _DASHES:
                    has_financial = True
                elif re.fullmatch(r"[（(]?[-−]?\d+(?:\.\d+)?[)）]?%?", compact):
                    if not re.fullmatch(r"(?:19|20)\d{2}", compact):
                        has_financial = True
        if has_financial or not texts:
            continue
        joined = " ".join(texts).strip()
        if not joined:
            continue
        first = rows[0]
        meta = node_docx_meta(first)
        result.append({
            "page": None,
            "location": f"table_heading:{table_index}",
            "text": joined,
            "raw": joined,
            "confidence": 0.95,
            "method": "python-docx",
            "node_type": "paragraph",
            "source_version": "python-docx",
            "extra": {
                "docx": {
                    "kind": "table_heading",
                    "table_index": table_index,
                    "block_index": meta.get("block_index"),
                    "section_index": meta.get("section_index"),
                    "section_header_texts": list(
                        meta.get("section_header_texts") or []
                    ),
                    "style_name": "",
                    "style_level": None,
                    "outline_level": None,
                    "bold": False,
                    "numbering": {},
                    "numbering_label": "",
                },
            },
        })
    return result


@dataclass
class _NoteNodeState:
    node: StructureNode
    top_reference: str
    top_child_reference: str
    normalized_reference: str
    combined_with_chapter: bool
    scope: str


def build_docx_document_structure(
    pages: Iterable[Any],
    *,
    document_sha256: str = "",
    grammar: dict[str, Any] | None = None,
) -> DocumentStructure:
    grammar = grammar or load_grammar()[0]
    materialized = list(pages)
    header_lines, header_variants, section_blocks = _section_data(materialized)

    structure = DocumentStructure(document_sha256=document_sha256)
    root = structure.add_node(StructureNode(
        node_id=stable_id("NODE-DOC", document_sha256 or "docx"),
        kind="document",
        title="年度报告",
        confidence=1.0,
        evidence=[{"source": "docx_pipeline", "node_count": len(materialized)}],
    ))
    report = structure.add_node(StructureNode(
        node_id=stable_id("NODE-REPORT", document_sha256),
        kind="report_section",
        title="财务报告",
        parent_id=root.node_id,
        confidence=0.95,
    ))

    main_nodes: list[StructureNode] = []
    main_keys: set[tuple[Any, ...]] = set()
    first_block_by_section = {
        section: min(blocks)
        for section, blocks in section_blocks.items()
        if blocks
    }
    table_sections: set[int] = set()
    preceding_paragraph_blocks: set[int] = set()
    for page in materialized:
        meta = node_docx_meta(page)
        if str(_node_value(page, "node_type", "")) != "table_row":
            continue
        if int(meta.get("row_index") or 0) != 0:
            continue
        section_index = int(meta.get("section_index") or 0)
        table_block = int(
            meta.get("block_index") if meta.get("block_index") is not None else -1
        )
        table_sections.add(section_index)
        previous = [
            int(node_docx_meta(item).get("block_index"))
            for item in materialized
            if str(_node_value(item, "node_type", "")) == "paragraph"
            and int(node_docx_meta(item).get("section_index") or 0) == section_index
            and node_docx_meta(item).get("block_index") is not None
            and int(node_docx_meta(item).get("block_index")) < table_block
        ]
        if previous:
            preceding_paragraph_blocks.add(max(previous))

    def add_main_node(
        statement_type: str,
        title: str,
        *,
        section_index: int,
        block_index: int,
        scope: str,
        scopes: list[str],
        continuation: bool,
        source: str,
    ) -> StructureNode:
        key = (
            section_index,
            statement_type,
            normalize_text(strip_continuation(title)[0]),
            scope,
        )
        if key in main_keys:
            existing = next(
                node for node in main_nodes
                if node.context.get("_main_key") == key
            )
            return existing
        dimensions = _context_dimensions(
            title,
            header_lines.get(section_index) or [],
            scope=scope,
            fallback_scope=scope,
        )
        node = structure.add_node(StructureNode(
            node_id=stable_id("NODE-MAIN", document_sha256, section_index, title, block_index),
            kind="main_statement",
            title=title,
            page=None,
            parent_id=report.node_id,
            context={
                "statement_type": statement_type,
                "title": title,
                "scope": dimensions["scope"],
                "scopes": scopes or ([scope] if scope != "unknown" else []),
                "period": dimensions["period"],
                "currency": dimensions["currency"],
                "unit": dimensions["unit"],
                "section_index": section_index,
                "block_index": block_index,
                "continuation": continuation,
                "source": source,
                "_main_key": key,
            },
            confidence=0.95,
            evidence=[{
                "source": source,
                "section_index": section_index,
                "block_index": block_index,
                "title": title,
            }],
        ))
        main_keys.add(key)
        main_nodes.append(node)
        return node

    # Section headers are authoritative for statements whose page title lives
    # in Word headers, while body headings cover documents using Heading 1.
    for section_index in sorted(header_lines):
        if any(is_note_header_line(line) for line in header_lines.get(section_index) or []):
            continue
        for statement_type, title, continuation in _section_main_titles(
            section_index, header_lines, header_variants, grammar,
        ):
            scope, scopes = _scope_for_text(
                title, header_lines=header_lines.get(section_index) or [],
            )
            add_main_node(
                statement_type,
                title,
                section_index=section_index,
                block_index=first_block_by_section.get(section_index, -1),
                scope=scope,
                scopes=scopes,
                continuation=continuation,
                source="docx_section_header",
            )

    heading_source_pages = [
        *[
            page for page in materialized
            if str(_node_value(page, "node_type", "")) == "paragraph"
        ],
        *_table_heading_pages(materialized),
    ]
    heading_source_pages.sort(key=lambda page: (
        int(node_docx_meta(page).get("section_index") or 0),
        int(node_docx_meta(page).get("block_index") or 0),
    ))
    for index, page in enumerate(heading_source_pages):
        meta = node_docx_meta(page)
        text = compact_text(_node_value(page, "text", "") or _node_value(page, "raw", ""))
        if not text:
            continue
        section_index = int(meta.get("section_index") or 0)
        block_index = int(
            meta.get("block_index") if meta.get("block_index") is not None else index
        )
        sections_headers = header_lines.get(section_index) or []
        if any(is_note_header_line(line) for line in sections_headers):
            continue
        parsed = _main_title_from_line(text, grammar)
        if parsed is None:
            continue
        if section_index not in table_sections:
            continue
        if _paragraph_heading_strength(meta) == 0 and len(text) > 60:
            continue
        statement_type, title, continuation = parsed
        scope, scopes = _scope_for_text(title, header_lines=sections_headers)
        add_main_node(
            statement_type,
            title,
            section_index=section_index,
            block_index=block_index,
            scope=scope,
            scopes=scopes,
            continuation=continuation,
            source="docx_body_heading",
        )

    last_main_section = max(
        (int(node.context.get("section_index") or 0) for node in main_nodes),
        default=-1,
    )
    main_scopes = {
        str(node.context.get("scope") or "")
        for node in main_nodes
        if str(node.context.get("scope") or "") not in {"", "unknown"}
    }
    default_note_scope = "合并" if "合并" in main_scopes else (
        next(iter(main_scopes)) if len(main_scopes) == 1 else "合并"
    )

    note_header_sections = [
        section_index
        for section_index in sorted(header_lines)
        if section_index > last_main_section
        and _section_note_header_text(section_index, header_lines, header_variants)
    ]
    note_start_section = min(note_header_sections) if note_header_sections else None
    note_sections_in_document = [
        section_index
        for section_index in sorted(section_blocks)
        if note_start_section is not None and section_index >= note_start_section
    ]
    note_runs = _contiguous_runs(note_sections_in_document)

    note_sections: list[StructureNode] = []
    section_to_note_root: dict[int, StructureNode] = {}
    for run_index, run in enumerate(note_runs):
        section_title = _section_note_header_text(
            run[0], header_lines, header_variants,
        ) or ("附注" if run_index == 0 else f"附注 {run_index + 1}")
        blocks = [
            block for section in run
            for block in section_blocks.get(section, [])
        ]
        scope, _ = _scope_for_text(
            section_title,
            header_lines=header_lines.get(run[0]) or [],
            fallback=default_note_scope,
        )
        if scope == "unknown":
            scope = default_note_scope
        note_root = structure.add_node(StructureNode(
            node_id=stable_id("NODE-NOTES", document_sha256, run[0], run[-1]),
            kind="note_section",
            title=section_title if not section_title.lower().startswith("notes to") else "财务报表附注",
            page=None,
            parent_id=root.node_id,
            context={
                "statement_type": "附注",
                "section_indexes": list(run),
                "block_start": min(blocks) if blocks else -1,
                "block_end": max(blocks) if blocks else -1,
                "scope": scope,
                "range_source": "docx_section_header",
            },
            confidence=0.95,
            evidence=[{
                "source": "docx_section_header",
                "sections": list(run),
                "header": section_title,
            }],
        ))
        note_sections.append(note_root)
        for section in run:
            section_to_note_root[section] = note_root

    note_nodes: list[StructureNode] = []
    top_by_number: dict[str, _NoteNodeState] = {}
    current_chapter: StructureNode | None = None
    current_chapter_ref = ""
    current_chapter_scope = ""
    current_top: _NoteNodeState | None = None
    current_subheading: StructureNode | None = None
    current_section_for_state: int | None = None

    for index, page in enumerate(heading_source_pages):
        meta = node_docx_meta(page)
        section_index = int(meta.get("section_index") or 0)
        note_root = section_to_note_root.get(section_index)
        if note_root is None:
            continue
        if current_section_for_state != section_index:
            current_section_for_state = section_index
            # Scope can change only through an explicit chapter or a company
            # notes title; do not reset on ordinary page breaks.
        block_index = int(
            meta.get("block_index") if meta.get("block_index") is not None else index
        )
        text = compact_text(_node_value(page, "text", "") or _node_value(page, "raw", ""))
        parsed = _heading_from_paragraph(text, meta, grammar)
        if parsed is None:
            continue
        kind = parsed["kind"]
        heading_scope, scopes = _scope_for_text(
            parsed["title"],
            header_lines=header_lines.get(section_index) or [],
            fallback=current_chapter_scope or default_note_scope,
        )
        if kind == "chapter":
            if parsed["continuation"] and current_chapter is not None:
                node = structure.add_node(StructureNode(
                    node_id=stable_id("NODE-NOTE-CONT", document_sha256, block_index, parsed["display"]),
                    kind="note_continuation",
                    title=parsed["display"],
                    page=None,
                    parent_id=current_chapter.node_id,
                    context={
                        "statement_type": "附注",
                        "source_kind": "chapter_continuation",
                        "section_reference": current_chapter_ref,
                        "normalized_reference": current_chapter_ref,
                        "section_index": section_index,
                        "block_index": block_index,
                        "scope": current_chapter_scope,
                        "numbering": parsed["numbering"],
                    },
                    confidence=0.95,
                    evidence=[{"source": "docx_paragraph", "block_index": block_index}],
                ))
                note_nodes.append(node)
                continue
            current_chapter_ref = str(parsed["reference"] or "")
            current_chapter_scope = heading_scope if heading_scope != "unknown" else default_note_scope
            current_chapter = structure.add_node(StructureNode(
                node_id=stable_id("NODE-NOTE-CHAPTER", document_sha256, section_index, block_index, parsed["display"]),
                kind="note_heading",
                title=parsed["display"],
                page=None,
                parent_id=note_root.node_id,
                context={
                    "statement_type": "附注",
                    "source_kind": "chapter",
                    "section_reference": current_chapter_ref,
                    "note_reference": "",
                    "note_child_reference": "",
                    "normalized_reference": "",
                    "sequence_reference": current_chapter_ref,
                    "heading_level": 0,
                    "title": parsed["title"],
                    "section_index": section_index,
                    "block_index": block_index,
                    "scope": current_chapter_scope,
                    "scopes": scopes,
                    "numbering": parsed["numbering"],
                },
                confidence=0.95,
                evidence=[{"source": "docx_paragraph", "block_index": block_index}],
            ))
            note_nodes.append(current_chapter)
            current_top = None
            current_subheading = None
            top_by_number.clear()
            continue

        if kind == "top_note":
            number = str(parsed["reference"])
            base_title = parsed["title"]
            continuation = bool(parsed["continuation"])
            if continuation and top_by_number.get(number) is not None:
                canonical = top_by_number[number]
                node = structure.add_node(StructureNode(
                    node_id=stable_id("NODE-NOTE-CONT", document_sha256, block_index, parsed["display"]),
                    kind="note_continuation",
                    title=parsed["display"],
                    page=None,
                    parent_id=canonical.node.node_id,
                    context={
                        "statement_type": "附注",
                        "source_kind": "note_continuation",
                        **dict(canonical.node.context),
                        "section_index": section_index,
                        "block_index": block_index,
                        "continuation": True,
                    },
                    confidence=0.95,
                    evidence=[{"source": "docx_paragraph", "block_index": block_index}],
                ))
                note_nodes.append(node)
                current_top = canonical
                continue
            if current_chapter_ref and current_chapter is not None:
                parent_reference = current_chapter_ref
                child_reference = number
                normalized = combine_reference(parent_reference, child_reference)
                parent_id = current_chapter.node_id
                combined = True
            else:
                parent_reference = number
                child_reference = ""
                normalized = number
                parent_id = note_root.node_id
                combined = False
            node = structure.add_node(StructureNode(
                node_id=stable_id("NODE-NOTE", document_sha256, section_index, block_index, parsed["display"]),
                kind="note_heading",
                title=parsed["display"],
                page=None,
                parent_id=parent_id,
                context={
                    "statement_type": "附注",
                    "source_kind": "note",
                    "note_reference": parent_reference,
                    "note_child_reference": child_reference,
                    "normalized_reference": normalized,
                    "sequence_reference": normalized,
                    "parent_note_reference": parent_reference,
                    "heading_level": 1,
                    "title": base_title,
                    "section_index": section_index,
                    "block_index": block_index,
                    "scope": heading_scope if heading_scope != "unknown" else (current_chapter_scope or default_note_scope),
                    "scopes": scopes,
                    "combined_with_chapter": combined,
                    "continuation": continuation,
                    "numbering": parsed["numbering"],
                },
                confidence=0.95,
                evidence=[{"source": "docx_paragraph", "block_index": block_index}],
            ))
            note_nodes.append(node)
            state = _NoteNodeState(
                node=node,
                top_reference=parent_reference,
                top_child_reference=child_reference,
                normalized_reference=normalized,
                combined_with_chapter=combined,
                scope=str(node.context.get("scope") or default_note_scope),
            )
            top_by_number[number] = state
            current_top = state
            current_subheading = None
            continue

        if kind == "subheading" and current_top is not None:
            child = str(parsed["reference"] or "")
            parent_context = dict(current_top.node.context)
            if current_top.combined_with_chapter:
                parent_reference = current_top.top_reference
                child_reference = current_top.top_child_reference
                normalized = combine_reference(
                    current_top.normalized_reference,
                    child,
                )
                target_child = child_reference
            else:
                parent_reference = current_top.top_reference
                child_reference = child
                normalized = combine_reference(parent_reference, child_reference)
                target_child = child_reference
            parent_id = (
                current_subheading.node_id
                if current_subheading is not None
                and parsed["display"].lower().find("continued") >= 0
                else current_top.node.node_id
            )
            if parsed.get("continuation") and current_subheading is not None:
                node = structure.add_node(StructureNode(
                    node_id=stable_id("NODE-NOTE-CONT", document_sha256, block_index, parsed["display"]),
                    kind="note_continuation",
                    title=parsed["display"],
                    page=None,
                    parent_id=current_subheading.node_id,
                    context={
                        "statement_type": "附注",
                        "source_kind": "subheading_continuation",
                        **dict(current_subheading.context),
                        "section_index": section_index,
                        "block_index": block_index,
                        "continuation": True,
                    },
                    confidence=0.95,
                    evidence=[{"source": "docx_paragraph", "block_index": block_index}],
                ))
                note_nodes.append(node)
                continue
            node = structure.add_node(StructureNode(
                node_id=stable_id("NODE-NOTE-SUB", document_sha256, section_index, block_index, parsed["display"]),
                kind="note_heading",
                title=parsed["display"],
                page=None,
                parent_id=parent_id,
                context={
                    "statement_type": "附注",
                    "source_kind": "subheading",
                    "note_reference": parent_reference,
                    "note_child_reference": target_child,
                    "normalized_reference": normalized,
                    "sequence_reference": normalized,
                    "parent_note_reference": current_top.top_reference,
                    "subheading_reference": child if not current_top.combined_with_chapter else str(parsed["reference"]),
                    "parent_normalized_reference": current_top.normalized_reference,
                    "heading_level": int(parsed.get("level") or 2),
                    "title": parsed["title"],
                    "section_index": section_index,
                    "block_index": block_index,
                    "scope": current_top.scope,
                    "scopes": [current_top.scope],
                    "continuation": bool(parsed.get("continuation")),
                    "numbering": parsed["numbering"],
                },
                confidence=0.92,
                evidence=[{"source": "docx_paragraph", "block_index": block_index}],
            ))
            note_nodes.append(node)
            current_subheading = node
            continue

        if kind == "multilevel" and current_top is not None:
            reference = str(parsed["reference"] or "")
            root_number = reference.split(".", 1)[0]
            parent_state = top_by_number.get(root_number) or current_top
            parent_id = current_subheading.node_id if current_subheading is not None else parent_state.node.node_id
            if parsed.get("continuation") and current_subheading is not None:
                node = structure.add_node(StructureNode(
                    node_id=stable_id("NODE-NOTE-CONT", document_sha256, block_index, parsed["display"]),
                    kind="note_continuation",
                    title=parsed["display"],
                    page=None,
                    parent_id=parent_id,
                    context={
                        "statement_type": "附注",
                        "source_kind": "multilevel_continuation",
                        **dict(current_subheading.context),
                        "section_index": section_index,
                        "block_index": block_index,
                        "continuation": True,
                    },
                    confidence=0.9,
                    evidence=[{"source": "docx_paragraph", "block_index": block_index}],
                ))
                note_nodes.append(node)
                continue
            node = structure.add_node(StructureNode(
                node_id=stable_id("NODE-NOTE-SUB", document_sha256, section_index, block_index, parsed["display"]),
                kind="note_heading",
                title=parsed["display"],
                page=None,
                parent_id=parent_id,
                context={
                    "statement_type": "附注",
                    "source_kind": "multilevel_heading",
                    "note_reference": parent_state.top_reference,
                    "note_child_reference": parent_state.top_child_reference,
                    "normalized_reference": parent_state.normalized_reference,
                    "sequence_reference": parent_state.normalized_reference,
                    "parent_note_reference": parent_state.top_reference,
                    "subheading_reference": reference,
                    "heading_level": int(parsed.get("level") or 2),
                    "title": parsed["title"],
                    "section_index": section_index,
                    "block_index": block_index,
                    "scope": parent_state.scope,
                    "scopes": [parent_state.scope],
                    "continuation": bool(parsed.get("continuation")),
                    "numbering": parsed["numbering"],
                },
                confidence=0.9,
                evidence=[{"source": "docx_paragraph", "block_index": block_index}],
            ))
            note_nodes.append(node)
            current_subheading = node
            continue

        if kind == "unnumbered" and current_top is not None:
            if parsed.get("continuation") and current_subheading is not None:
                node = structure.add_node(StructureNode(
                    node_id=stable_id("NODE-NOTE-CONT", document_sha256, block_index, parsed["display"]),
                    kind="note_continuation",
                    title=parsed["display"],
                    page=None,
                    parent_id=current_subheading.node_id,
                    context={
                        "statement_type": "附注",
                        "source_kind": "heading_continuation",
                        **dict(current_subheading.context),
                        "section_index": section_index,
                        "block_index": block_index,
                        "continuation": True,
                    },
                    confidence=0.88,
                    evidence=[{"source": "docx_paragraph", "block_index": block_index}],
                ))
                note_nodes.append(node)
                continue
            node = structure.add_node(StructureNode(
                node_id=stable_id("NODE-NOTE-SUB", document_sha256, section_index, block_index, parsed["display"]),
                kind="note_heading",
                title=parsed["display"],
                page=None,
                parent_id=(current_subheading.node_id if current_subheading is not None else current_top.node.node_id),
                context={
                    "statement_type": "附注",
                    "source_kind": "unnumbered_heading",
                    "note_reference": current_top.top_reference,
                    "note_child_reference": current_top.top_child_reference,
                    "normalized_reference": current_top.normalized_reference,
                    "sequence_reference": current_top.normalized_reference,
                    "parent_note_reference": current_top.top_reference,
                    "subheading_reference": parsed["title"],
                    "heading_level": 2,
                    "title": parsed["title"],
                    "section_index": section_index,
                    "block_index": block_index,
                    "scope": current_top.scope,
                    "scopes": [current_top.scope],
                    "continuation": bool(parsed.get("continuation")),
                    "numbering": parsed["numbering"],
                },
                confidence=0.85,
                evidence=[{"source": "docx_paragraph", "block_index": block_index}],
            ))
            note_nodes.append(node)
            current_subheading = node

    return structure


__all__ = [
    "build_docx_document_structure",
    "compact_text",
    "is_note_header_line",
    "node_docx_meta",
    "stable_id",
    "strip_continuation",
]
