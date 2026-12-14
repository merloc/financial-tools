"""Immutable intermediate values for note relation resolution."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from audit_core.facts import AmountFact


@dataclass(frozen=True)
class NoteReferenceResolution:
    parent_reference: str
    full_reference: str
    child_reference: str
    note_family: str
    note_family_ids: tuple[str, ...]
    status: str
    basis: str

@dataclass(frozen=True)
class NoteTargetSelection:
    note_fact: AmountFact | None
    candidate_facts: tuple[AmountFact, ...]
    basis: str = ""
    reason_code: str = ""

@dataclass(frozen=True)
class NoteComparisonResult:
    status: str
    difference: Decimal | None

@dataclass(frozen=True)
class NoteGapResult:
    reason: str
    subreason: str
    detail_reasons: tuple[str, ...]
    missing_reasons: tuple[str, ...]
    legacy_reason: str

__all__ = [
    "NoteReferenceResolution",
    "NoteTargetSelection",
    "NoteComparisonResult",
    "NoteGapResult",
]
