"""Convert legacy analyser output into the producer-neutral result envelope.

This module is deliberately issuer-neutral.  It receives data only, performs no
company-name branching and never re-runs a rule or parses a document.
"""
from __future__ import annotations

from typing import Any, Iterable

from audit_core.contracts.results import (
    CheckResult,
    ProcessingContext,
    ReviewDecision,
    UnifiedResultEnvelope,
)


def _merge_catalog(main: Iterable[dict[str, Any]] | None,
                   note: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in [*(main or ()), *(note or ())]:
        if not isinstance(item, dict):
            continue
        key = (
            str(item.get("name") or ""),
            tuple(item.get("pages") or ()),
            tuple(item.get("scopes") or ()),
        )
        if key not in merged:
            merged[key] = dict(item)
            continue
        target = merged[key]
        target["years"] = list(dict.fromkeys([*(target.get("years") or []), *(item.get("years") or [])]))
        for field in ("currency", "unit"):
            if not target.get(field) and item.get(field):
                target[field] = item[field]
    return list(merged.values())


def _merge_facts(source: dict[str, Any]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for field in ("facts", "amount_facts", "generic_amount_facts"):
        for item in source.get(field) or []:
            if not isinstance(item, dict):
                continue
            key = str(item.get("id") or "")
            if not key:
                key = "|".join(str(item.get(name) or "") for name in
                               ("document_sha256", "page", "location", "concept_id", "period"))
            merged.setdefault(key, dict(item))
    return list(merged.values())


def build_coverage(source: dict[str, Any], catalog: list[dict[str, Any]],
                   checks: list[CheckResult], reconciliation: dict[str, Any] | None = None) -> dict[str, Any]:
    """Derive coverage from result state; never infer from an issuer name."""
    checked = sum(item.kind in {"numeric_reconciliation", "note_reconciliation"} for item in checks)
    pending = sum(item.effective_conclusion in {"待人工复核", "已解释/待确认"} for item in checks)
    uncovered = [str(item.get("name") or "") for item in catalog if not item.get("auto")]
    navigation = dict(source.get("navigation") or {})
    note_coverage = dict(navigation.get("note_coverage") or {})
    return {
        "status": source.get("status") or "",
        "catalog_count": len(catalog),
        "check_count": len(checks),
        "checked_count": checked,
        "pending_count": pending,
        "uncovered": [name for name in uncovered if name],
        "reason": source.get("error") or (
            "未发现可执行规则的报表、期间或科目组合" if not checked else
            "只对成功识别且证据充分的项目运行规则"
        ),
        "observed_statements": [
            {key: item.get(key) for key in ("name", "pages", "years", "scopes", "currency", "unit", "auto")}
            for item in catalog
        ],
        "note_coverage": note_coverage,
        "references": note_coverage.get("references", []),
    }


def _review_decisions(source: dict[str, Any], checks: list[CheckResult],
                      previous_reviews: Iterable[ReviewDecision | dict[str, Any]] = ()) -> list[ReviewDecision]:
    reviews: dict[str, ReviewDecision] = {}
    for item in checks:
        if item.review:
            reviews[item.key] = item.review
    for item in source.get("review_decisions") or []:
        if isinstance(item, dict):
            review = ReviewDecision.from_dict(item)
            reviews[review.result_key] = review
    for item in previous_reviews:
        review = item if isinstance(item, ReviewDecision) else ReviewDecision.from_dict(item)
        reviews[review.result_key] = review
    return list(reviews.values())


class LegacyResultAdapter:
    """Migration adapter implementing the same ResultProducer interface."""

    def adapt(self, *, source: dict[str, Any],
              catalog: Iterable[dict[str, Any]] | None = None,
              checks: Iterable[dict[str, Any]] | None = None,
              note_catalog: Iterable[dict[str, Any]] | None = None,
              note_checks: Iterable[dict[str, Any]] | None = None,
              facts: Iterable[dict[str, Any]] | None = None,
              coverage: dict[str, Any] | None = None,
              diagnostics: dict[str, Any] | None = None,
              metadata: dict[str, Any] | None = None,
              previous_reviews: Iterable[ReviewDecision | dict[str, Any]] = (),
              ) -> UnifiedResultEnvelope:
        main_catalog = list(catalog if catalog is not None else source.get("catalog") or [])
        main_checks = list(checks if checks is not None else source.get("results") or [])
        merged_catalog = _merge_catalog(main_catalog, note_catalog)
        merged_checks: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in [*main_checks, *(note_checks or ())]:
            if not isinstance(item, dict):
                continue
            legacy_id = str(item.get("id") or "")
            if legacy_id and legacy_id in seen:
                continue
            if legacy_id:
                seen.add(legacy_id)
            merged_checks.append(item)
        canonical_checks = [
            CheckResult.from_legacy(
                item,
                source_id=str(source.get("id") or ""),
                source_name=str(source.get("name") or ""),
                fallback_key=f"result-{index + 1}",
            )
            for index, item in enumerate(merged_checks)
        ]
        reviews = _review_decisions(source, canonical_checks, previous_reviews)
        reviews_by_key = {review.result_key: review for review in reviews}
        for item in canonical_checks:
            item.review = reviews_by_key.get(item.key)
        merged_facts = list(facts) if facts is not None else _merge_facts(source)
        source_ref = {
            "id": str(source.get("id") or ""),
            "name": str(source.get("name") or ""),
            "company": str(source.get("company") or ""),
            "year": str(source.get("year") or ""),
            "status": str(source.get("status") or ""),
            "sha256": str(source.get("sha256") or (source.get("diagnostics") or {}).get("input", {}).get("sha256") or ""),
            "pages": source.get("pages"),
            "stored": source.get("stored"),
            "error": source.get("error", ""),
            "analysis_warning": source.get("analysis_warning", ""),
        }
        final_coverage = dict(coverage) if coverage is not None else build_coverage(
            source, merged_catalog, canonical_checks, source.get("reconciliation_result"))
        final_diagnostics = dict(diagnostics if diagnostics is not None else source.get("diagnostics") or {})
        final_metadata = {
            "stage": source.get("stage", "reconciliation"),
            "generated_version": source.get("generated_version", ""),
            "producer": "legacy_result_adapter",
            "legacy_reconciliation_summary": {
                key: (source.get("reconciliation_result") or {}).get(key)
                for key in ("status", "source_id", "source_name", "document_sha256", "summary", "generated_version")
            },
            **dict(metadata or {}),
        }
        return UnifiedResultEnvelope(
            source=source_ref,
            catalog=merged_catalog,
            facts=merged_facts,
            checks=canonical_checks,
            coverage=final_coverage,
            diagnostics=final_diagnostics,
            reviews=reviews,
            metadata=final_metadata,
        )

    def produce(self, context: ProcessingContext) -> UnifiedResultEnvelope:
        return self.adapt(
            source=context.source,
            catalog=context.catalog,
            checks=context.checks,
            note_catalog=context.note_catalog,
            note_checks=context.note_checks,
            facts=context.facts,
            coverage=context.coverage,
            diagnostics=context.diagnostics,
            metadata=context.metadata,
            previous_reviews=context.previous_reviews,
        )


class LegacyIssuerResultProducer(LegacyResultAdapter):
    """Named producer used by the legacy issuer pipeline during phase 2A."""


def adapt_legacy_source(source: dict[str, Any], **kwargs: Any) -> UnifiedResultEnvelope:
    return LegacyResultAdapter().adapt(source=source, **kwargs)
