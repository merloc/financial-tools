"""Explainable identity for note headings and continuation pages."""
from __future__ import annotations

from dataclasses import asdict, dataclass


NOTE_IDENTITY_STATUSES = (
    "explicit",
    "sequence",
    "candidate",
    "unresolved",
    "continuation",
)


@dataclass(frozen=True)
class NoteIdentity:
    chapter_scope: str
    explicit_reference: str
    sequence_reference: str
    title: str
    parent_title: str
    continuation: bool
    status: str
    basis: str
    source_page: int | None
    source_method: str
    confidence: float
    candidate_references: tuple[str, ...] = ()
    physical_reference: str = ""
    section_reference: str = ""
    section_title: str = ""
    child_reference: str = ""

    def __post_init__(self) -> None:
        if self.status not in NOTE_IDENTITY_STATUSES:
            raise ValueError(f"unsupported note identity status: {self.status}")

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


__all__ = ["NOTE_IDENTITY_STATUSES", "NoteIdentity"]
