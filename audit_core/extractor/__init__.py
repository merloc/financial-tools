"""Isolated generic financial-table extractor.

The public API is lazy so grammar/contract utilities can be used without
loading file-format readers or any audit engine.
"""
from __future__ import annotations

__all__ = ["GenericExtractionPipeline", "GrammarError", "PreparedDocument", "document_pages", "load_grammar", "prepare_document", "validate_grammar"]


def __getattr__(name):
    if name == "GenericExtractionPipeline":
        from .pipeline import GenericExtractionPipeline
        return GenericExtractionPipeline
    if name == "document_pages":
        from .reader import document_pages
        return document_pages
    if name == "PreparedDocument":
        from audit_core.extraction.preparation import PreparedDocument
        return PreparedDocument
    if name == "prepare_document":
        from audit_core.extraction.preparation import prepare_document
        return prepare_document
    if name in {"GrammarError", "load_grammar", "validate_grammar"}:
        from .grammar import GrammarError, load_grammar, validate_grammar
        return {"GrammarError": GrammarError, "load_grammar": load_grammar,
                "validate_grammar": validate_grammar}[name]
    raise AttributeError(name)
