"""Shared components for annual-report analysis.

Public names are loaded lazily so importing an isolated extractor subpackage
does not pull reconciliation engines into the process.
"""
from __future__ import annotations

__all__ = ["TerminologyStore", "AmountFact", "ReferenceTarget", "CandidateDecision",
           "Period", "ReconciliationResult"]


def __getattr__(name):
    if name in {"AmountFact", "CandidateDecision", "Period", "ReferenceTarget"}:
        from .facts import AmountFact, CandidateDecision, Period, ReferenceTarget
        return {
            "AmountFact": AmountFact,
            "CandidateDecision": CandidateDecision,
            "Period": Period,
            "ReferenceTarget": ReferenceTarget,
        }[name]
    if name == "ReconciliationResult":
        from .reconciliation import ReconciliationResult
        return ReconciliationResult
    if name == "TerminologyStore":
        from .semantics.terminology import TerminologyStore
        return TerminologyStore
    raise AttributeError(name)
