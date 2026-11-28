"""Migration-only projections from a unified envelope to legacy task fields.

This module performs no fact selection, rule calculation or document access.
It exists solely so phase-2B consumers can continue reading old task shapes
while phase 1 switches the production producer to DataOrganizer.
"""
from __future__ import annotations

import copy
from typing import Any

from audit_core.contracts.results import UnifiedResultEnvelope
from audit_core.facts import AmountFact
from audit_core.reconciliation import build_acquisition_result, build_reconciliation_result


def apply_envelope(source: dict[str, Any], envelope: UnifiedResultEnvelope, *,
                   acquisition: bool = False, generated_version: str = "") -> dict[str, Any]:
    """Write unified output plus compatibility-only legacy projections."""
    source["result_envelope"] = envelope.to_dict()
    source["review_decisions"] = [review.to_dict() for review in envelope.reviews]
    source["catalog"] = list(envelope.catalog)
    source["results"] = envelope.compatibility_results()
    source["amount_facts"] = list(envelope.facts)
    source["candidate_decisions"] = list(envelope.candidate_decisions)
    facts = [AmountFact.from_dict(item) for item in envelope.facts]
    if acquisition:
        result = build_acquisition_result(
            source, facts=facts, generated_version=generated_version,
        )
    else:
        result = build_reconciliation_result(
            source, source["results"], facts=facts, generated_version=generated_version,
        )
    source["reconciliation_result"] = result.to_dict()
    return source



def project_legacy_task(
    task: dict[str, Any],
    *,
    acquisition: bool = False,
    generated_version: str = "",
) -> dict[str, Any]:
    """Return a request-time compatibility view without mutating task storage.

    This function exists only for legacy API consumers.  New GUI, API/View and
    Excel paths consume the ViewModel and never read these fields.
    """
    projected = copy.deepcopy(task)
    for source in projected.get("files") or []:
        payload = source.get("result_envelope")
        if not payload:
            continue
        envelope = UnifiedResultEnvelope.from_dict(payload)
        source["catalog"] = list(envelope.catalog)
        source["results"] = envelope.compatibility_results()
        facts = [AmountFact.from_dict(item) for item in envelope.facts]
        if acquisition:
            result = build_acquisition_result(
                source, facts=facts, generated_version=generated_version
            )
        else:
            result = build_reconciliation_result(
                source,
                source["results"],
                facts=facts,
                generated_version=generated_version,
            )
        source["reconciliation_result"] = result.to_dict()
    return projected
