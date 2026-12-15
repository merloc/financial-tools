"""Format-specific document adapter factory for generic extraction."""
from __future__ import annotations

from typing import Any, Iterable, Protocol

from audit_core.contracts.structure import DocumentStructure
from audit_core.extractor.docx_grid import build_docx_table_grids
from audit_core.extractor.docx_structure import build_docx_document_structure
from audit_core.extractor.grid import build_pdf_table_grids
from audit_core.extractor.structure_tree import build_document_structure


class DocumentAdapter(Protocol):
    def build_structure(
        self,
        grammar: dict[str, Any],
        document_sha256: str,
    ) -> DocumentStructure:
        ...

    def build_tables(
        self,
        pages: Iterable[Any],
        grammar: dict[str, Any],
        structure: DocumentStructure,
    ) -> tuple[list[Any], dict[str, Any]]:
        ...


class PdfDocumentAdapter:
    name = "pdf"

    def __init__(self, pages: Iterable[Any], *, navigation: dict[str, Any] | None = None):
        self.pages = list(pages)
        self.navigation = dict(navigation or {})

    def build_structure(
        self,
        grammar: dict[str, Any],
        document_sha256: str,
    ) -> DocumentStructure:
        return build_document_structure(
            self.pages,
            navigation=self.navigation,
            document_sha256=document_sha256,
            grammar=grammar,
        )

    def build_tables(
        self,
        pages: Iterable[Any],
        grammar: dict[str, Any],
        structure: DocumentStructure,
    ) -> tuple[list[Any], dict[str, Any]]:
        return build_pdf_table_grids(
            list(pages or self.pages), grammar, structure,
        )


class DocxDocumentAdapter:
    name = "docx"

    def __init__(self, pages: Iterable[Any]):
        self.pages = list(pages)

    def build_structure(
        self,
        grammar: dict[str, Any],
        document_sha256: str,
    ) -> DocumentStructure:
        return build_docx_document_structure(
            self.pages,
            document_sha256=document_sha256,
            grammar=grammar,
        )

    def build_tables(
        self,
        pages: Iterable[Any],
        grammar: dict[str, Any],
        structure: DocumentStructure,
    ) -> tuple[list[Any], dict[str, Any]]:
        return build_docx_table_grids(
            list(pages or self.pages), grammar, structure,
        )


class DocumentAdapterFactory:
    """Choose the document adapter from contracts, never from issuer names."""

    @staticmethod
    def is_docx(pages: Iterable[Any]) -> bool:
        for page in pages:
            if isinstance(page, dict):
                node_type = page.get("node_type")
                version = page.get("source_version")
                method = page.get("method")
            else:
                node_type = getattr(page, "node_type", "")
                version = getattr(page, "source_version", "")
                method = getattr(page, "method", "")
            if (
                str(node_type or "") == "table_row"
                or str(version or "") == "python-docx"
                or str(method or "") == "docx"
            ):
                return True
        return False

    @classmethod
    def for_pages(
        cls,
        pages: Iterable[Any],
        *,
        navigation: dict[str, Any] | None = None,
    ) -> DocumentAdapter:
        materialized = list(pages)
        if cls.is_docx(materialized):
            return DocxDocumentAdapter(materialized)
        return PdfDocumentAdapter(materialized, navigation=navigation)


__all__ = [
    "DocumentAdapter",
    "DocumentAdapterFactory",
    "DocxDocumentAdapter",
    "PdfDocumentAdapter",
]
