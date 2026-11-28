"""Fact-only data organization for audit checks."""
from __future__ import annotations

__all__ = ["DataOrganizer", "DataOrganizerProducer", "FactBook", "FactKey", "FactSelection"]

def __getattr__(name):
    if name in {"FactBook", "FactKey", "FactSelection"}:
        from .fact_book import FactBook, FactKey, FactSelection
        return {"FactBook": FactBook, "FactKey": FactKey, "FactSelection": FactSelection}[name]
    if name in {"DataOrganizer", "DataOrganizerProducer"}:
        from .pipeline import DataOrganizer
        from .producer import DataOrganizerProducer
        return {"DataOrganizer": DataOrganizer, "DataOrganizerProducer": DataOrganizerProducer}[name]
    raise AttributeError(name)
