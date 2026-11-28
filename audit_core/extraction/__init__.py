"""First-stage annual-report extraction primitives.

The compatibility API remains unchanged, but pipeline/relation modules are
loaded lazily.  Isolated extractors can therefore import the reader or amount
helpers without importing reconciliation code.
"""
from __future__ import annotations

__all__ = ["ExtractionPipeline", "extract_records", "Table", "TableColumn", "TableCell",
           "NoteNode", "build_note_tree"]


def __getattr__(name):
    if name in {"ExtractionPipeline", "extract_records"}:
        from .pipeline import ExtractionPipeline, extract_records
        return {"ExtractionPipeline": ExtractionPipeline, "extract_records": extract_records}[name]
    if name in {"Table", "TableColumn", "TableCell"}:
        from .models import Table, TableCell, TableColumn
        return {"Table": Table, "TableColumn": TableColumn, "TableCell": TableCell}[name]
    if name in {"NoteNode", "build_note_tree"}:
        from .note_tree import NoteNode, build_note_tree
        return {"NoteNode": NoteNode, "build_note_tree": build_note_tree}[name]
    raise AttributeError(name)
