"""Enumerate main-statement rows that require a note reference."""
from __future__ import annotations

from dataclasses import dataclass

from audit_core.facts import MAIN_STATEMENTS, AmountFact, fact_readiness
from audit_core.note_refs import (
    has_explicit_reference_marker,
    looks_like_inline_note_text,
    looks_like_non_reference_amount_text,
)

from ..fact_book import FactBook
from ..table_relation_common import (
    fact_evidence as _evidence,
    is_note_fact as _is_note_fact,
)

@dataclass(frozen=True)
class NoteNeed:
    main: AmountFact
    note_reference: str
    prebound_note: AmountFact | None = None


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
    if not allow_inline_note_markers and looks_like_inline_note_text(label):
        return False
    return bool(
        has_explicit_reference_marker(label)
        or not looks_like_non_reference_amount_text(label)
    )


def iter_note_needs(
    book: FactBook,
    *,
    allow_inline_note_markers: bool = False,
) -> list[NoteNeed]:
    needs: dict[str, NoteNeed] = {}

    for note_fact in book.structure_ready_facts():
        for link in _note_links(note_fact):
            main = book.get(str(link.get("main_fact_id") or ""))
            if main is None or not is_main_statement_fact(main):
                continue
            needs.setdefault(main.id, NoteNeed(
                main=main,
                note_reference=str(
                    _evidence(main).get("note_reference") or ""
                ).strip(),
                prebound_note=note_fact,
            ))

    for main in book.structure_ready_facts():
        if not is_main_statement_fact(main):
            continue
        reference = str(_evidence(main).get("note_reference") or "").strip()
        if not reference or not _usable_row_note_reference(
            main,
            reference,
            allow_inline_note_markers=allow_inline_note_markers,
        ):
            continue
        needs.setdefault(main.id, NoteNeed(main=main, note_reference=reference))

    return list(needs.values())


__all__ = ["NoteNeed", "is_main_statement_fact", "iter_note_needs"]
