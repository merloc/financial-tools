"""Index pending note-cell evidence and resolved note headings."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from audit_core.note_refs import combine_reference

from .fact_book import FactBook


def build_note_heading_reference_index(book: FactBook) -> set[tuple[str, str]]:
    diagnostics = dict(book.collection.diagnostics or {})
    note_diagnostics = dict(diagnostics.get("note_fact_producer") or {})
    records = list(note_diagnostics.get("identity_records") or [])
    references: set[tuple[str, str]] = set()
    for record in records:
        scope = str(record.get("chapter_scope") or "unknown")
        parent = str(record.get("explicit_reference") or "")
        child = str(record.get("child_reference") or "")
        values = {
            parent,
            str(record.get("sequence_reference") or ""),
        }
        if parent and child:
            values.add(combine_reference(parent, child))
        for value in values:
            if value:
                references.add((scope, value))
                if scope in {"", "unknown"}:
                    references.add(("*", value))
    return references

def build_note_pending_index(
    book: FactBook,
) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    diagnostics = dict(book.collection.diagnostics or {})
    note_diagnostics = dict(diagnostics.get("note_fact_producer") or {})
    pending: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in note_diagnostics.get("pending_items") or []:
        evidence = dict(item.get("evidence") or {})
        identity = dict(evidence.get("note_identity") or {})
        parent = str(
            identity.get("explicit_reference")
            or identity.get("section_reference")
            or ""
        )
        child = str(identity.get("child_reference") or "")
        scope = str(identity.get("chapter_scope") or "unknown")
        if not parent:
            continue
        pending[(scope, parent, child)].append(dict(item))
    return pending

def pending_note_details(
    pending: dict[tuple[str, str, str], list[dict[str, Any]]],
    scope: str,
    parent: str,
    child: str,
) -> list[dict[str, Any]]:
    normalized_scope = str(scope or "unknown")
    keys = [
        (normalized_scope, parent, child),
        ("*", parent, child),
    ]
    if normalized_scope != "unknown":
        keys.append(("unknown", parent, child))
    details: list[dict[str, Any]] = []
    for key in keys:
        details.extend(pending.get(key, []))
    return details

def heading_exists(
    references: set[tuple[str, str]],
    scope: str,
    *values: str,
) -> bool:
    normalized_scope = str(scope or "unknown")
    return any(
        (normalized_scope, value) in references or ("*", value) in references
        for value in values
        if value
    )


__all__ = [
    "build_note_heading_reference_index",
    "build_note_pending_index",
    "pending_note_details",
    "heading_exists",
]
