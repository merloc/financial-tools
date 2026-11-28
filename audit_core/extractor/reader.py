"""Read documents into isolated page contracts.

The reader only delegates file-format mechanics.  It does not import any
relation, note-reconciliation or audit engine.
"""
from __future__ import annotations

from pathlib import Path

from audit_core.contracts.document import DocumentPage
from audit_core.extraction.document import extract_document


def document_pages(path: Path | str):
    raw_pages = extract_document(Path(path))
    return [DocumentPage.from_dict(page) for page in raw_pages]


def coerce_pages(pages):
    result = []
    for page in pages or []:
        if isinstance(page, DocumentPage):
            result.append(page)
        else:
            result.append(DocumentPage.from_dict(page))
    return result
