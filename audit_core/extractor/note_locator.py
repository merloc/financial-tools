"""Resolve note pages from navigation, explicit chapters and main-statement refs."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from audit_core.contracts.document import DocumentPage
from audit_core.contracts.structure import DocumentStructure
from audit_core.facts import AmountFact
from audit_core.note_refs import combine_reference

from .headers import normalize_text
from .notes import discover_note_heads


NOTE_CHAPTER = re.compile(
    r"^(?:(?:19|20)\d{2}年度)?"
    r"(?:(?:[一二三四五六七八九十百]+|\d{1,3})[、.．])?"
    r"(?:(?:合并|合併|公司|母公司|本公司))?"
    r"(?:财务报表(?:项目)?(?:附注|注释)|财务资料附注|"
    r"財務報表(?:項目)?(?:附註|註釋)|財務資料附註)"
    r"(?:及重大会计政策(?:资料)?|及重大會計政策(?:資料)?)?"
    r"(?:\s*(?:[（(](?:续|續|continued)[）)]|[-—–]\s*(?:续|續|continued)))?$",
    re.IGNORECASE,
)
NOTE_CHAPTER_MARKERS = (
    "财务报表附注", "財務報表附註", "财务报表项目附注",
    "財務報表項目附註", "财务资料附注", "財務資料附註",
)
CONTENTS_MARKERS = (
    "目录", "目錄", "目録", "contents", "已审财务报表", "已審財務報表",
)
NOTE_SUPPLEMENT_CHAPTER = re.compile(
    r"^(?:(?:19|20)\d{2}年度)?"
    r"(?:(?:[一二三四五六七八九十百]+|\d{1,3})[、.．])?"
    r"(?:财务报表补充资料|財務報表補充資料|补充资料|補充資料)$"
)


@dataclass
class NotePageDiscovery:
    pages: list[int] = field(default_factory=list)
    status: str = "not_found"
    range_source: str = "text_fallback"
    mapping_method: str = ""
    fallback: bool = True
    fallback_reason: str = ""
    range_start: int | None = None
    range_end: int | None = None
    required_references: list[str] = field(default_factory=list)
    resolved_references: list[str] = field(default_factory=list)
    missing_references: list[str] = field(default_factory=list)
    heading_pages: dict[str, list[int]] = field(default_factory=dict)
    reference_page_ranges: dict[str, list[list[int]]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages": list(self.pages),
            "status": self.status,
            "range_source": self.range_source,
            "mapping_method": self.mapping_method,
            "fallback": self.fallback,
            "fallback_reason": self.fallback_reason,
            "range_start": self.range_start,
            "range_end": self.range_end,
            "required_references": list(self.required_references),
            "resolved_references": list(self.resolved_references),
            "missing_references": list(self.missing_references),
            "heading_pages": {
                key: list(value) for key, value in self.heading_pages.items()
            },
            "reference_page_ranges": {
                key: [list(item) for item in value]
                for key, value in self.reference_page_ranges.items()
            },
        }


def _value(page: Any, name: str, default: Any = None) -> Any:
    if isinstance(page, dict):
        return page.get(name, default)
    return getattr(page, name, default)


def _page_number(page: Any) -> int | None:
    value = _value(page, "page_number", _value(page, "page"))
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _page_text(page: Any) -> str:
    return str(_value(page, "raw", "") or _value(page, "text", "") or "")


def _page_lines(page: Any) -> list[str]:
    return [line.strip() for line in _page_text(page).splitlines() if line.strip()]


def _is_chapter_start(page: Any) -> bool:
    lines = _page_lines(page)[:30]
    compact = normalize_text(_page_text(page))
    if any(marker in compact.casefold() for marker in CONTENTS_MARKERS):
        return False
    if _page_text(page).count("\ufffd") >= 3:
        return False
    return any(NOTE_CHAPTER.fullmatch(normalize_text(line)) for line in lines)


def _is_chapter_stop(page: Any) -> bool:
    lines = _page_lines(page)[:30]
    return any(
        NOTE_SUPPLEMENT_CHAPTER.fullmatch(normalize_text(line))
        for line in lines
    )


def _navigation_pages(navigation: dict[str, Any] | None) -> list[int]:
    note_targets = [
        target for target in (navigation or {}).get("targets") or []
        if str(target.get("name") or "") == "附注"
    ]
    trusted = [
        target for target in note_targets
        if str(target.get("mapping_method") or "") != "generic_table_section"
        and str(target.get("status") or "fallback") in {"verified", "fallback"}
    ]
    return sorted({
        int(number)
        for target in trusted
        for number in target.get("pages") or []
        if number is not None
    })


def _chapter_range(pages: list[Any]) -> tuple[list[int], int | None, int | None]:
    start = None
    end = None
    for page in pages:
        if start is None and _is_chapter_start(page):
            start = _page_number(page)
            continue
        if start is not None and _is_chapter_stop(page):
            end = (_page_number(page) or start) - 1
            break
    if start is None:
        return [], None, None
    if end is None:
        available = [number for number in (_page_number(page) for page in pages) if number]
        end = max(available) if available else start
    return [
        number for number in (_page_number(page) for page in pages)
        if number is not None and start <= number <= end
    ], start, end


def _marker_pages(pages: list[Any]) -> list[int]:
    selected: list[int] = []
    for page in pages:
        number = _page_number(page)
        if number is None:
            continue
        compact_page = normalize_text(_page_text(page))
        if any(marker in compact_page.casefold() for marker in CONTENTS_MARKERS):
            continue
        lines = _page_lines(page)[:30]
        for line in lines:
            compact = normalize_text(line)
            if (
                len(compact) <= 60
                and any(marker in compact for marker in NOTE_CHAPTER_MARKERS)
                and NOTE_CHAPTER.fullmatch(compact)
            ):
                selected.append(number)
                break
    return selected


def _required_references(main_facts: Iterable[AmountFact]) -> list[str]:
    return sorted({
        str((fact.evidence or {}).get("note_reference") or "").strip()
        for fact in main_facts
        if str((fact.evidence or {}).get("note_reference") or "").strip()
    })


def _merge_ranges(ranges: Iterable[list[int]]) -> list[list[int]]:
    ordered = sorted(([int(item[0]), int(item[1])] for item in ranges), key=lambda item: item[0])
    merged: list[list[int]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _head_references(head: Any) -> set[str]:
    identity = getattr(head, "identity", None)
    values = {
        str(getattr(head, "reference", "") or "").strip(),
        str(getattr(head, "parent_reference", "") or "").strip(),
        str(getattr(identity, "sequence_reference", "") or "").strip(),
    }
    parent = str(
        getattr(head, "parent_reference", "")
        or getattr(head, "reference", "")
        or ""
    )
    child = str(
        getattr(head, "child_reference", "")
        or getattr(identity, "child_reference", "")
        or ""
    )
    if parent and child:
        values.add(combine_reference(parent, child))
    if getattr(head, "reference", "") and child:
        values.add(combine_reference(getattr(head, "reference", ""), child))
    return {value for value in values if value}


def _structure_heading_map(
    structure: DocumentStructure | None,
    available_pages: set[int],
    selected_pages: set[int],
) -> dict[str, list[int]]:
    if structure is None:
        return {}
    heading_map: dict[str, list[int]] = {}
    for node in structure.of_kind("note_heading", "note_continuation"):
        page = node.page
        if page is None or int(page) not in available_pages:
            continue
        if selected_pages and int(page) not in selected_pages:
            continue
        context = dict(node.context or {})
        parent = str(
            context.get("note_reference")
            or context.get("parent_note_reference")
            or ""
        )
        child = str(context.get("child_reference") or "")
        references = {
            parent,
            str(context.get("sequence_reference") or ""),
            str(context.get("normalized_reference") or ""),
        }
        if parent and child:
            references.add(combine_reference(parent, child))
        identity = (node.evidence[0].get("identity") or {}) if node.evidence else {}
        identity_parent = str(identity.get("explicit_reference") or parent)
        identity_child = str(identity.get("child_reference") or child)
        references.add(str(identity.get("sequence_reference") or ""))
        if identity_parent and identity_child:
            references.add(combine_reference(identity_parent, identity_child))
        for reference in references:
            if reference:
                heading_map.setdefault(reference, []).append(int(page))
    return heading_map


def resolve_note_pages(
    *,
    pages: Iterable[Any],
    main_facts: Iterable[AmountFact],
    navigation: dict[str, Any] | None,
    structure: DocumentStructure | None = None,
) -> NotePageDiscovery:
    """Resolve a complete note extraction range and heading evidence."""
    materialized = list(pages)
    required = _required_references(main_facts)
    nav_pages = _navigation_pages(navigation)
    chapter_pages, chapter_start, chapter_end = _chapter_range(materialized)
    marker_pages = _marker_pages(materialized)

    if nav_pages:
        selected = nav_pages
        source = "navigation"
        method = "navigation_note_target"
        fallback = False
        reason = ""
        status = "resolved"
    elif chapter_pages:
        selected = chapter_pages
        source = "explicit_note_chapter"
        method = "explicit_chapter_range"
        fallback = True
        reason = "navigation_note_range_unverified"
        status = "fallback"
    elif marker_pages:
        selected = marker_pages
        source = "text_marker"
        method = "text_marker_pages"
        fallback = True
        reason = "navigation_note_range_unavailable"
        status = "fallback"
    else:
        selected = []
        source = "text_fallback"
        method = ""
        fallback = True
        reason = (
            "navigation_note_range_unverified"
            if any(
                str(target.get("name") or "") == "附注"
                for target in (navigation or {}).get("targets") or []
            )
            else "navigation_note_range_unavailable"
        )
        status = "unverified" if reason.endswith("unverified") else "not_found"

    page_by_number = {
        number: page for page in materialized
        if (number := _page_number(page)) is not None
    }
    available_selected = [number for number in selected if number in page_by_number]
    selected_pages = list(selected) if source == "navigation" else available_selected
    heading_map: dict[str, list[int]] = {}
    if available_selected:
        heading_map = _structure_heading_map(
            structure,
            set(page_by_number),
            set(available_selected),
        )
        if not heading_map:
            structured_pages = [
                page if isinstance(page, DocumentPage) else DocumentPage.from_dict(dict(page))
                for page in materialized
            ]
            heads = discover_note_heads(
                structured_pages, available_selected, fallback_scope="unknown",
            )
            for head in heads:
                page = getattr(head, "page", None)
                if page is None:
                    continue
                for reference in _head_references(head):
                    heading_map.setdefault(reference, []).append(int(page))
    for values in heading_map.values():
        values[:] = sorted(set(values))
    resolved = sorted(set(required) & set(heading_map))
    missing = sorted(set(required) - set(heading_map))
    reference_ranges: dict[str, list[list[int]]] = {}
    heading_order = sorted({
        page for values in heading_map.values() for page in values
    })
    range_limit = chapter_end or (max(available_selected) if available_selected else None)
    for reference, heading_values in heading_map.items():
        ranges = []
        for page in heading_values:
            following = [item for item in heading_order if item > page]
            end = (following[0] - 1) if following else range_limit
            if end is not None and end >= page:
                ranges.append([page, end])
        reference_ranges[reference] = _merge_ranges(ranges)
    if required and not missing and selected_pages:
        status = "resolved"
    elif required and resolved and selected_pages:
        status = "partial"
    elif selected_pages and status not in {"resolved", "partial"}:
        status = "fallback"
    return NotePageDiscovery(
        pages=selected_pages,
        status=status,
        range_source=source,
        mapping_method=method,
        fallback=fallback,
        fallback_reason=reason,
        range_start=chapter_start or (selected_pages[0] if selected_pages else None),
        range_end=chapter_end or (selected_pages[-1] if selected_pages else None),
        required_references=required,
        resolved_references=resolved,
        missing_references=missing,
        heading_pages=heading_map,
        reference_page_ranges=reference_ranges,
    )


__all__ = ["NotePageDiscovery", "resolve_note_pages"]
