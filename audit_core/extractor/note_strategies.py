"""Strategy factory separating page-based and structured-table note extraction."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Protocol

from audit_core.contracts.document import TableGrid

from .notes import facts_from_note_tables


class NoteExtractionStrategy(Protocol):
    name: str

    def extract(self, **kwargs: Any) -> tuple[list[Any], dict[str, Any]]:
        ...


@dataclass
class PageNoteExtractionStrategy:
    name: str = "page"

    def extract(self, **kwargs: Any) -> tuple[list[Any], dict[str, Any]]:
        from .notes import _extract_note_facts_from_pages

        return _extract_note_facts_from_pages(**kwargs)


@dataclass
class GenericTableNoteExtractionStrategy:
    tables: list[TableGrid]
    document_structure: Any | None = None
    name: str = "generic_table"

    def _note_tables(self) -> list[TableGrid]:
        return [
            table for table in self.tables
            if table.context_kind in {"note", "note_continuation"}
            or table.statement_type == "附注"
        ]

    @staticmethod
    def _identity_records(tables: Iterable[TableGrid]) -> list[dict[str, Any]]:
        records = []
        seen = set()
        for table in tables:
            evidence = table.evidence[0] if table.evidence else {}
            identity = dict(evidence.get("note_identity") or {})
            parent = str(
                identity.get("explicit_reference")
                or evidence.get("note_reference")
                or ""
            )
            child = str(
                identity.get("child_reference")
                or evidence.get("note_child_reference")
                or ""
            )
            sequence = str(
                identity.get("sequence_reference")
                or evidence.get("normalized_reference")
                or table.note_reference
                or ""
            )
            scope = str(identity.get("scope") or table.scope or "unknown")
            key = (scope, parent, child, sequence, table.note_title or table.title)
            if key in seen:
                continue
            seen.add(key)
            records.append({
                "kind": "body_title",
                "text": table.note_title or table.title,
                "page": None,
                "scope": scope,
                "chapter_scope": scope,
                "explicit_reference": parent,
                "child_reference": child,
                "sequence_reference": sequence,
                "physical_reference": table.table_index,
                "source_kind": "document_structure",
                "confidence": table.confidence,
                "status": "explicit" if sequence or parent else "candidate",
                "title": table.note_title or table.title,
            })
        return records

    def extract(self, **kwargs: Any) -> tuple[list[Any], dict[str, Any]]:
        terminology = kwargs.get("terminology")
        main_facts = list(kwargs.get("main_facts") or [])
        source = dict(kwargs.get("source") or {})
        meta = dict(kwargs.get("meta") or {})
        entity = str(meta.get("company") or source.get("company") or "unknown")
        document_sha256 = str(
            source.get("sha256")
            or (source.get("diagnostics") or {}).get("input", {}).get("sha256")
            or ""
        )
        default_year = str(meta.get("year") or source.get("year") or "")
        note_tables = self._note_tables()
        facts, pending, fact_diagnostics = facts_from_note_tables(
            note_tables,
            main_facts,
            terminology,
            entity=entity,
            document_sha256=document_sha256,
            default_year=default_year,
        )
        identity_records = self._identity_records(note_tables)
        diagnostics = {
            **fact_diagnostics,
            "producer": "generic_table_note_strategy",
            "strategy": self.name,
            "note_head_count": len({
                (
                    record.get("chapter_scope"),
                    record.get("sequence_reference"),
                    record.get("title"),
                )
                for record in identity_records
            }),
            "note_table_count": len(note_tables),
            "rejected_heads": [],
            "multi_table_note_pages": [],
            "scope_counts": {
                scope: sum(table.scope == scope for table in note_tables)
                for scope in sorted({table.scope for table in note_tables})
            },
            "title_identity_counts": {
                "explicit": sum(
                    record.get("status") == "explicit" for record in identity_records
                ),
                "candidate": sum(
                    record.get("status") == "candidate" for record in identity_records
                ),
            },
            "title_structure_counts": {"body_title": len(identity_records)},
            "title_structure_records": identity_records,
            "unresolved_title_records": [],
            "identity_records": identity_records,
            "structure_note_heading_count": (
                len(self.document_structure.of_kind(
                    "note_heading", "note_continuation",
                ))
                if self.document_structure is not None else 0
            ),
            "source_note_table_count": len(note_tables),
            "recovered_note_table_count": len(note_tables),
            "range": {
                "range_source": "document_structure",
                "declared_pages": 0,
                "declared_page_numbers": [],
                "used_pages": 0,
                "used_page_numbers": [],
                "excluded_pages": [],
                "fallback": False,
                "fallback_reason": "",
                "locator_status": "resolved",
            },
            "note_pages_considered": 0,
            "boundary": "DOCX STRUCTURED NOTE TABLES; no page-level re-extraction",
            "pending_items": pending,
        }
        return facts, diagnostics


class NoteStrategyFactory:
    """Choose the note strategy from input format and table contracts."""

    @staticmethod
    def document_is_docx(source: dict[str, Any], tables: Iterable[TableGrid]) -> bool:
        suffix = Path(str(source.get("name") or source.get("stored") or "")).suffix.lower()
        if suffix in {".docx", ".doc"}:
            return True
        return any(str(getattr(table, "source_format", "")) == "docx" for table in tables)

    @classmethod
    def for_document(
        cls,
        *,
        source: dict[str, Any],
        generic_tables: Iterable[TableGrid] | None = None,
        document_structure: Any | None = None,
    ) -> NoteExtractionStrategy:
        tables = list(generic_tables or [])
        if tables and cls.document_is_docx(source, tables):
            return GenericTableNoteExtractionStrategy(
                tables=tables,
                document_structure=document_structure,
            )
        return PageNoteExtractionStrategy()


__all__ = [
    "GenericTableNoteExtractionStrategy",
    "NoteExtractionStrategy",
    "NoteStrategyFactory",
    "PageNoteExtractionStrategy",
]
