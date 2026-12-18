"""Build the document hierarchy before table facts are projected."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import Any

from audit_core.contracts.structure import DocumentStructure, StructureNode
from audit_core.extraction.amounts import detect_currency_unit
from audit_core.note_refs import combine_reference

from .grammar import load_grammar
from .headers import YEAR_RE, classify_statement, normalize_text
from .notes import _discover_note_heads


def _stable_id(prefix: str, *parts: Any) -> str:
    payload = "|".join(str(part or "") for part in parts)
    return f"{prefix}-{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}"


def _page_number(page: Any) -> int | None:
    value = getattr(page, "page_number", None)
    return int(value) if value is not None else None


def _page_text(page: Any) -> str:
    return str(getattr(page, "raw", "") or getattr(page, "text", "") or "")


def _page_lines(page: Any) -> list[str]:
    return [line.strip() for line in _page_text(page).splitlines() if line.strip()]


def _contiguous_ranges(pages: list[int]) -> list[list[int]]:
    if not pages:
        return []
    ranges = [[pages[0], pages[0]]]
    for page in pages[1:]:
        if page == ranges[-1][1] + 1:
            ranges[-1][1] = page
        else:
            ranges.append([page, page])
    return ranges


def _navigation_note_pages(navigation: dict[str, Any] | None) -> list[int]:
    pages = set()
    for target in (navigation or {}).get("targets") or []:
        name = str(target.get("name") or "")
        title = str(target.get("entry_title") or target.get("raw_title") or "")
        status = str(target.get("status") or "fallback")
        if (
            str(target.get("mapping_method") or "") == "generic_table_section"
            or status not in {"verified", "fallback"}
        ):
            continue
        if name != "附注" and classify_statement(title) != "附注":
            continue
        pages.update(int(page) for page in target.get("pages") or [] if page is not None)
    return sorted(pages)


def _detected_note_pages(pages: list[Any]) -> list[int]:
    """Use an explicit note chapter marker only when navigation is unavailable."""
    start = None
    marker = re.compile(
        r"^(?:(?:合并|合併|公司|母公司|本公司))?"
        r"(?:财务报表(?:项目)?(?:附注|注释)|财务资料附注|"
        r"財務報表(?:項目)?(?:附註|註釋)|財務資料附註)"
        r"(?:及重大会计政策|及重大會計政策資料)?"
        r"(?:\s*(?:[（(](?:续|續)[）)]|[-—–]\s*(?:续|續)))?$"
    )
    for page in pages:
        lines = _page_lines(page)[:30]
        text = _page_text(page)
        compact = normalize_text(text)
        trailing_references = sum(
            bool(re.search(r"(?:P\s*\d+|[�]{1,3}|\.{2,})\s*$", line))
            for line in lines
        )
        if (
            any(marker in compact for marker in (
                "目录", "目錄", "目録", "contents", "已审财务报表",
                "已審財務報表", "附录:财务报表补充资料",
            ))
            or trailing_references >= 3
            or text.count("\ufffd") >= 3
        ):
            continue
        for line in lines:
            if marker.fullmatch(normalize_text(line)):
                start = _page_number(page)
                break
        if start is not None:
            break
    if start is None:
        return []
    return [
        number for number in (_page_number(page) for page in pages)
        if number is not None and number >= start
    ]


def _page_context(text: str, *, statement_type: str = "", scope: str = "") -> dict[str, Any]:
    year_match = YEAR_RE.search(text)
    currency, unit = detect_currency_unit(text)
    detected_scope = scope
    if not detected_scope:
        if any(marker in text for marker in ("公司", "母公司", "本公司")):
            detected_scope = "母公司"
        elif any(marker in text for marker in ("合并", "合併", "本集团", "本集團")):
            detected_scope = "合并"
    return {
        "statement_type": statement_type,
        "note_reference": "",
        "note_title": "",
        "scope": detected_scope or "unknown",
        "period": year_match.group(1) if year_match else "",
        "currency": currency,
        "unit": unit,
    }


def _is_main_statement_title(text: str, statement_type: str, grammar: dict[str, Any]) -> bool:
    compact = normalize_text(text)
    compact = re.sub(r"[（(]\s*(?:续|續)\s*[）)]$", "", compact)
    if not compact or len(compact) > 40:
        return False
    terms = sorted(
        (normalize_text(term) for term in grammar["title_terms"].get(statement_type, [])),
        key=len,
        reverse=True,
    )
    for term in terms:
        if not term or not compact.endswith(term):
            continue
        prefix = compact[:-len(term)]
        return not prefix or bool(re.fullmatch(
            r"(?:合并|合併|公司|母公司|本公司|本集团|本集團|及)+",
            prefix,
        ))
    return False


def _heading_title(reference: str, sequence_reference: str, title: str) -> str:
    if not reference:
        return title
    if sequence_reference and sequence_reference != reference:
        return f"{sequence_reference} {title}".strip()
    if title.startswith(reference):
        return title
    return f"{reference}.{title}".strip()


def _node_start_y(head: Any, canonical_page: int | None) -> float:
    if canonical_page is not None and head.page != canonical_page:
        return 0.0
    if not head.lines:
        return 0.0
    bbox = getattr(head.lines[0], "bbox", None)
    return float(bbox[1]) if bbox else 0.0


def _add_note_nodes(
    structure: DocumentStructure,
    note_section_id: str,
    heads: list[Any],
    page_by_number: dict[int, Any],
) -> None:
    primary: dict[tuple[str, str, str], list[StructureNode]] = {}
    for head in heads:
        identity = head.identity
        sequence_reference = str(
            getattr(identity, "sequence_reference", "") or head.reference or head.physical_reference
        )
        key = (
            str(head.reference or head.physical_reference),
            str(head.parent_title or ""),
            str(head.title or ""),
        )
        page = page_by_number.get(head.page)
        context_text = "\n".join([
            _page_text(page)[:500] if page is not None else "",
            *(str(getattr(line, "text", "") or "") for line in head.lines[:16]),
        ])
        context = _page_context(context_text, statement_type="附注", scope=head.scope)
        context.update({
            "note_reference": str(head.reference or ""),
            "note_title": str(head.title or ""),
            "sequence_reference": sequence_reference,
            "normalized_reference": str(
                getattr(identity, "sequence_reference", "")
                or head.reference
                or ""
            ),
            "parent_note_reference": str(head.parent_reference or ""),
            "child_reference": str(head.child_reference or ""),
            "continuation": bool(head.continuation),
            "scope_basis": str(head.scope_basis or ""),
            "heading_start_y": _node_start_y(head, head.page),
        })
        parent_node_id = note_section_id
        if head.parent_title:
            parent_matches = primary.get((
                str(head.reference or head.physical_reference),
                "",
                str(head.parent_title),
            )) or []
            parent_node = next(
                (
                    node for node in reversed(parent_matches)
                    if head.scope in {"", "unknown"}
                    or str(node.context.get("scope") or "unknown") == head.scope
                ),
                parent_matches[-1] if parent_matches else None,
            )
            if parent_node is not None:
                parent_node_id = parent_node.node_id
        matches = primary.setdefault(key, [])
        canonical = None
        if head.continuation or head.scope in {"", "unknown"}:
            canonical = matches[-1] if matches else None
        else:
            canonical = next(
                (
                    node for node in reversed(matches)
                    if str(node.context.get("scope") or "unknown") == head.scope
                ),
                None,
            )
        first_page = canonical.page if canonical is not None else None
        if canonical is None:
            node_id = _stable_id(
                "NODE-NOTE",
                head.page,
                head.start,
                head.physical_reference,
                sequence_reference,
                head.title,
                head.scope,
            )
            node = structure.add_node(StructureNode(
                node_id=node_id,
                kind="note_heading",
                title=_heading_title(head.reference, sequence_reference, head.title),
                page=head.page,
                parent_id=parent_node_id,
                span=[head.page, head.page] if head.page is not None else [],
                context=context,
                confidence=float(head.source_confidence or 0.8),
                evidence=[{
                    "source": "discover_note_heads",
                    "start_line": head.start,
                    "start_y": _node_start_y(head, None),
                    "physical_reference": str(head.physical_reference or ""),
                    "identity": identity.to_dict() if identity is not None else {},
                }],
            ))
            matches.append(node)
            continue
        if not head.continuation and head.page == canonical.page:
            continue
        node_id = _stable_id(
            "NODE-NOTE-CONT",
            head.page,
            head.start,
            head.physical_reference,
            sequence_reference,
            head.title,
            head.scope,
        )
        for field in ("scope", "period", "currency", "unit"):
            if context.get(field) in {"", "unknown"}:
                context[field] = canonical.context.get(field) or context.get(field)
        structure.add_node(StructureNode(
            node_id=node_id,
            kind="note_continuation",
            title="续表",
            page=head.page,
            parent_id=canonical.node_id,
            span=[head.page, head.page] if head.page is not None else [],
            context=context,
            confidence=float(head.source_confidence or 0.8),
            evidence=[{
                "source": "note_continuation",
                "start_line": head.start,
                "start_y": _node_start_y(head, first_page),
                "parent_heading": canonical.node_id,
                "physical_reference": str(head.physical_reference or ""),
                "identity": identity.to_dict() if identity is not None else {},
            }],
        ))


def build_document_structure(
    pages: list[Any],
    *,
    navigation: dict[str, Any] | None = None,
    document_sha256: str = "",
    grammar: dict[str, Any] | None = None,
) -> DocumentStructure:
    """Return a deterministic document tree without performing fact projection."""
    grammar = grammar or load_grammar()[0]
    structure = DocumentStructure(document_sha256=document_sha256)
    root = structure.add_node(StructureNode(
        node_id=_stable_id("NODE-DOC", document_sha256 or "document"),
        kind="document",
        title="年度报告",
        confidence=1.0,
        evidence=[{"source": "pipeline", "page_count": len(pages)}],
    ))
    report_section = structure.add_node(StructureNode(
        node_id=_stable_id("NODE-REPORT", document_sha256),
        kind="report_section",
        title="财务报告",
        parent_id=root.node_id,
        confidence=0.9,
    ))
    note_pages = _navigation_note_pages(navigation)
    note_range_source = "navigation" if note_pages else ""
    if not note_pages:
        note_pages = _detected_note_pages(pages)
        note_range_source = "explicit_note_chapter" if note_pages else ""
    note_page_set = set(note_pages)
    page_by_number = {
        number: page for page in pages
        if (number := _page_number(page)) is not None
    }

    seen_main = set()
    for page in pages:
        number = _page_number(page)
        if number in note_page_set:
            continue
        context_text = "\n".join(_page_lines(page)[:30])
        for line in _page_lines(page)[:30]:
            statement_type = classify_statement(line, grammar)
            if statement_type in {"", "未知表格", "附注"}:
                continue
            if not _is_main_statement_title(line, statement_type, grammar):
                continue
            signature = (number, statement_type, normalize_text(line))
            if signature in seen_main:
                continue
            seen_main.add(signature)
            context = _page_context(context_text, statement_type=statement_type)
            structure.add_node(StructureNode(
                node_id=_stable_id("NODE-MAIN", *signature),
                kind="main_statement",
                title=line,
                page=number,
                parent_id=report_section.node_id,
                span=[number, number] if number is not None else [],
                context=context,
                confidence=float(getattr(page, "confidence", 0) or 0.8),
                evidence=[{"source": "explicit_statement_title", "page": number}],
            ))

    note_section = None
    if note_pages:
        note_section = structure.add_node(StructureNode(
            node_id=_stable_id("NODE-NOTES", note_pages[0], note_pages[-1], document_sha256),
            kind="note_section",
            title="财务报表附注",
            page=note_pages[0],
            parent_id=root.node_id,
            span=list(note_pages),
            context={
                "statement_type": "附注",
                "note_reference": "",
                "note_title": "",
                "scope": "unknown",
                "period": "",
                "currency": "",
                "unit": "",
                "page_ranges": _contiguous_ranges(note_pages),
                "range_source": note_range_source,
            },
            confidence=0.9 if note_range_source == "navigation" else 0.75,
            evidence=[{
                "source": note_range_source,
                "pages": list(note_pages),
            }],
        ))
        heads, _, _ = _discover_note_heads(
            pages, note_page_set, fallback_scope="unknown",
        )
        _add_note_nodes(structure, note_section.node_id, heads, page_by_number)
    return structure


def structure_summary(structure: DocumentStructure) -> dict[str, Any]:
    counts = Counter(node.kind for node in structure.nodes)
    heading_nodes = [
        node for node in structure.nodes
        if node.kind in {"note_heading", "note_continuation"}
    ]
    multi_level_heading_count = sum(
        bool(
            int((node.context or {}).get("heading_level") or 0) > 1
            or (node.context or {}).get("subheading_reference")
            or (node.context or {}).get("source_kind")
            in {"subheading", "subheading_continuation", "multilevel_heading"}
        )
        for node in heading_nodes
    )
    numbered_heading_count = sum(
        bool(
            (node.context or {}).get("note_reference")
            or (node.context or {}).get("normalized_reference")
            or (node.context or {}).get("section_reference")
            or (node.context or {}).get("numbering")
        )
        for node in structure.nodes
        if node.kind in {"note_heading", "note_continuation", "main_statement"}
    )
    return {
        "schema_version": structure.schema_version,
        "node_count": len(structure.nodes),
        "root_node_ids": list(structure.root_node_ids),
        "node_kind_counts": dict(sorted(counts.items())),
        "note_heading_count": counts.get("note_heading", 0),
        "note_continuation_count": counts.get("note_continuation", 0),
        "heading_count": len(heading_nodes),
        "multi_level_heading_count": multi_level_heading_count,
        "numbered_heading_count": numbered_heading_count,
        "main_statement_count": counts.get("main_statement", 0),
        "main_statement_titles": sorted({
            node.title for node in structure.nodes
            if node.kind == "main_statement" and node.title
        }),
        "note_section_titles": sorted({
            node.title for node in structure.nodes
            if node.kind == "note_section" and node.title
        }),
        "unknown_table_count": counts.get("unknown_table", 0),
    }


__all__ = ["build_document_structure", "structure_summary"]
