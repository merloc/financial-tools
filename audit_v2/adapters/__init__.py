"""Format adapters producing Unified Document Models (UDM).

New document formats (e.g. ``PdfAdapter``) implement :class:`DocumentAdapter`
so the entire structure + L1/L2/L3 audit engine is reused without modification.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from audit_v2.models.udm import DocumentModel

from .docx_reader import read_docx


@runtime_checkable
class DocumentAdapter(Protocol):
    """Protocol implemented by every format adapter (DOCX, future PDF, etc.)."""

    def parse(self, path: str | Path) -> DocumentModel:
        """Parse an input document file into a format-agnostic :class:`DocumentModel`."""
        ...


class DocxAdapter:
    """Pure-OOXML DOCX adapter implementing :class:`DocumentAdapter`."""

    def parse(self, path: str | Path) -> DocumentModel:
        return read_docx(path)


__all__ = ["DocumentAdapter", "DocxAdapter", "read_docx"]
