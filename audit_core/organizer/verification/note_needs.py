"""Enumerate main-statement rows that require a note reference."""
from __future__ import annotations

from dataclasses import dataclass
from collections import defaultdict

from audit_core.facts import MAIN_STATEMENTS, AmountFact, fact_readiness
from audit_core.note_refs import (
    combine_reference,
    has_explicit_reference_marker,
    is_inline_adjustment_note_reference,
    looks_like_inline_note_text,
    looks_like_non_reference_amount_text,
    parse_reference,
    parse_references,
)

from ..fact_book import FactBook
from ..gap_taxonomy import REFERENCE_NOT_APPLICABLE
from ..table_relation_common import (
    fact_evidence as _evidence,
    is_note_fact as _is_note_fact,
)

@dataclass(frozen=True)
class NoteNeed:
    main: AmountFact
    note_reference: str
    prebound_note: AmountFact | None = None
    deterministic_status: str = ""
    deterministic_reason: str = ""


def is_main_statement_fact(fact: AmountFact) -> bool:
    statement = str(_evidence(fact).get("statement_type") or "").strip()
    return (
        statement in MAIN_STATEMENTS
        and not _is_note_fact(fact)
        and fact_readiness(fact).structure_ready
    )


def _note_links(fact: AmountFact) -> list[dict]:
    evidence = _evidence(fact)
    links = list(evidence.get("note_links") or [])
    if not links:
        links = [
            {"main_fact_id": main_id}
            for main_id in evidence.get("linked_main_fact_ids") or []
        ]
    return [dict(link) for link in links if isinstance(link, dict)]


def _usable_row_note_reference(
    main: AmountFact,
    reference: str,
    *,
    allow_inline_note_markers: bool = False,
) -> bool:
    evidence = _evidence(main)
    if str(evidence.get("note_reference_source") or "") != "row_suffix":
        return True
    label = str(evidence.get("raw_label") or "")
    if not has_explicit_reference_marker(label):
        return False
    if not allow_inline_note_markers and is_inline_adjustment_note_reference(label):
        return False
    if not allow_inline_note_markers and looks_like_inline_note_text(label):
        return False
    return bool(
        has_explicit_reference_marker(label)
        or not looks_like_non_reference_amount_text(label)
    )


def _normalized_references(main: AmountFact) -> list[str]:
    evidence = _evidence(main)
    raw_values = evidence.get("note_references")
    if not isinstance(raw_values, (list, tuple)) or not raw_values:
        raw_values = [evidence.get("note_reference") or ""]
    child = str(evidence.get("note_child_reference") or "").strip()
    references: list[str] = []
    for raw in raw_values:
        text = str(raw or "").strip()
        if not text:
            continue
        parsed_parts = parse_references(text)
        if len(parsed_parts) > 1:
            candidates = [
                combine_reference(parent, part_child)
                for parent, part_child in parsed_parts
            ]
        else:
            parent, parsed_child = parse_reference(text)
            if not parent:
                continue
            effective_child = parsed_child or (
                child if len(raw_values) == 1 else ""
            )
            candidates = [combine_reference(parent, effective_child)]
        references.extend(item for item in candidates if item)
    return list(dict.fromkeys(references))


def _rejected_references(main: AmountFact) -> list[str]:
    evidence = _evidence(main)
    values = evidence.get("rejected_note_references")
    if not isinstance(values, (list, tuple)):
        values = ()
    references = [
        str(value or "").strip()
        for value in values
        if str(value or "").strip()
    ]
    # Older persisted facts did not carry the rejected list.  Recover the
    # legacy false-positive reference so it can be retained as not-applicable.
    legacy_reference = str(evidence.get("note_reference") or "").strip()
    label = str(evidence.get("raw_label") or "")
    if (
        legacy_reference
        and str(evidence.get("note_reference_source") or "") == "row_suffix"
        and not has_explicit_reference_marker(label)
        and not looks_like_non_reference_amount_text(label)
    ):
        references.append(legacy_reference)
    return list(dict.fromkeys(references))


def _linked_reference(
    main_references: list[str],
    note_fact: AmountFact,
) -> str:
    note_evidence = _evidence(note_fact)
    note_values = note_evidence.get("note_references")
    if not isinstance(note_values, (list, tuple)) or not note_values:
        note_values = [note_evidence.get("note_reference") or ""]
    note_references = {
        combine_reference(parent, child)
        for value in note_values
        for parent, child in parse_references(str(value or ""))
        if combine_reference(parent, child)
    }
    for reference in main_references:
        if reference in note_references:
            return reference
    note_parent, note_child = parse_reference(
        note_evidence.get("note_reference") or "",
    )
    note_full = combine_reference(note_parent, note_child)
    for reference in main_references:
        parent, _ = parse_reference(reference)
        if note_full and reference == note_full:
            return reference
        if note_parent and parent == note_parent:
            return reference
    return main_references[0] if main_references else ""


def _note_reference_scopes(book: FactBook) -> dict[str, set[str]]:
    scopes: dict[str, set[str]] = defaultdict(set)
    for fact in book.structure_ready_facts():
        evidence = _evidence(fact)
        if not (
            str(fact.source_type or "") == "CITED_NOTE"
            or str(evidence.get("statement_type") or "") == "附注"
        ):
            continue
        parent, child = parse_reference(evidence.get("note_reference"))
        child = child or parse_reference(
            evidence.get("note_child_reference")
        )[0]
        full = combine_reference(parent, child) if parent else ""
        if not full:
            continue
        scopes[full].add(str(fact.scope or "unknown"))
        if parent and not child:
            scopes[parent].add(str(fact.scope or "unknown"))
    return scopes


def _scope_filtered_references(
    main: AmountFact,
    references: list[str],
    scope_index: dict[str, set[str]],
) -> list[str]:
    scope = str(main.scope or "unknown")
    if scope in {"", "unknown"} or len(references) <= 1:
        return references
    matched = [
        reference for reference in references
        if scope in scope_index.get(reference, set())
    ]
    return matched or references


def iter_note_needs(
    book: FactBook,
    *,
    allow_inline_note_markers: bool = False,
) -> list[NoteNeed]:
    needs: dict[tuple[str, str], NoteNeed] = {}
    scope_index = _note_reference_scopes(book)

    for note_fact in book.structure_ready_facts():
        for link in _note_links(note_fact):
            main = book.get(str(link.get("main_fact_id") or ""))
            if main is None or not is_main_statement_fact(main):
                continue
            references = _scope_filtered_references(
                main, _normalized_references(main), scope_index,
            )
            if not references:
                continue
            reference = _linked_reference(references, note_fact)
            if not reference or not _usable_row_note_reference(
                main,
                reference,
                allow_inline_note_markers=allow_inline_note_markers,
            ):
                continue
            needs.setdefault((main.id, reference), NoteNeed(
                main=main,
                note_reference=reference,
                prebound_note=note_fact,
            ))

    for main in book.structure_ready_facts():
        if not is_main_statement_fact(main):
            continue
        for reference in _scope_filtered_references(
            main, _normalized_references(main), scope_index,
        ):
            if not _usable_row_note_reference(
                main,
                reference,
                allow_inline_note_markers=allow_inline_note_markers,
            ):
                continue
            needs.setdefault(
                (main.id, reference),
                NoteNeed(main=main, note_reference=reference),
            )

    for main in book.structure_ready_facts():
        if not is_main_statement_fact(main):
            continue
        for reference in _rejected_references(main):
            needs.setdefault(
                (main.id, reference),
                NoteNeed(
                    main=main,
                    note_reference=reference,
                    deterministic_status=REFERENCE_NOT_APPLICABLE,
                    deterministic_reason="numeric_label_prefix",
                ),
            )

    return list(needs.values())


__all__ = ["NoteNeed", "is_main_statement_fact", "iter_note_needs"]
