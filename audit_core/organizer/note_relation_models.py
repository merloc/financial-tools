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
    evidence: tuple["NoteTargetEvidence", ...] = ()
    missing_reasons: tuple[str, ...] = ()
    family_path_unique: bool = False
    detail_title_fallback: bool = False


@dataclass(frozen=True)
class NoteTargetEvidence:
    dimension: str
    status: str
    main_value: str = ""
    note_value: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "dimension": self.dimension,
            "status": self.status,
            "main_value": self.main_value,
            "note_value": self.note_value,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class NoteTargetValidation:
    valid: bool
    reason_code: str = ""
    identity_basis: str = ""
    evidence: tuple[NoteTargetEvidence, ...] = ()
    missing_reasons: tuple[str, ...] = ()

@dataclass(frozen=True)
class NoteComparisonResult:
    status: str
    difference: Decimal | None
    source_multiplier: Decimal = Decimal("1")
    presentation_rule: str = ""

@dataclass(frozen=True)
class NoteGapResult:
    reason: str
    subreason: str
    detail_reasons: tuple[str, ...]
    missing_reasons: tuple[str, ...]
    legacy_reason: str

__all__ = [
    "NoteReferenceResolution",
    "NoteTargetEvidence",
    "NoteTargetValidation",
    "NoteTargetSelection",
    "NoteComparisonResult",
    "NoteGapResult",
]
