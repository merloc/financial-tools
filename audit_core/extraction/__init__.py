"""Document extraction primitives.

The production entry points live in ``audit_core.extraction.preparation`` and
``audit_core.extractor``.  This package keeps only compatibility DTOs that are
still consumed by legacy task projection.
"""
from __future__ import annotations

__all__ = ["NoteNode", "build_note_tree"]


def __getattr__(name):
    if name in {"NoteNode", "build_note_tree"}:
        from .note_tree import NoteNode, build_note_tree
        return {"NoteNode": NoteNode, "build_note_tree": build_note_tree}[name]
    raise AttributeError(name)
