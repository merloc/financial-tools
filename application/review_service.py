"""Independent human-review decisions for unified result envelopes."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Iterable

from audit_core.contracts.results import CheckResult, ReviewDecision, UnifiedResultEnvelope


VALID_DECISIONS = {"一致", "不一致", "已解释/待确认", "待人工复核"}


def _signature(check: CheckResult) -> str:
    payload = {
        "formula": check.formula,
        "calculated": check.calculated,
        "disclosed": check.disclosed,
        "difference": check.difference,
        "evidence": check.evidence,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ReviewService:
    """Validate and persist ReviewDecision without mutating original evidence."""

    def __init__(self, *, timestamp: str | None = None) -> None:
        self.timestamp = timestamp

    def envelope_for_source(self, source: dict[str, Any]) -> UnifiedResultEnvelope:
        payload = source.get("result_envelope")
        if payload:
            return UnifiedResultEnvelope.from_dict(payload)

        # Only old tasks without a canonical envelope enter the migration path.
        from migration.legacy_result_adapter import LegacyResultAdapter

        return LegacyResultAdapter().adapt(source=source)

    def _now(self) -> str:
        return self.timestamp or datetime.now().astimezone().isoformat(timespec="seconds")

    @staticmethod
    def _sync_projection(source: dict[str, Any], envelope: UnifiedResultEnvelope) -> None:
        """Persist canonical envelope and remove legacy result projections."""
        source["result_envelope"] = envelope.to_dict()
        source["review_decisions"] = [review.to_dict() for review in envelope.reviews]
        for key in ("amount_facts", "candidate_decisions", "facts"):
            source.pop(key, None)
        for key in ("catalog", "results", "reconciliation_result"):
            source.pop(key, None)

    def apply(self, source: dict[str, Any], review: ReviewDecision, *,
              mark_evidence: bool = False) -> CheckResult:
        envelope = self.envelope_for_source(source)
        check = envelope.check(review.result_key)
        if mark_evidence:
            previous = review.before.get("evidence_signature")
            if previous and previous != _signature(check):
                review.stale = True
            review.before.setdefault("evidence_signature", _signature(check))
            review.before.setdefault("conclusion", check.conclusion)
        envelope.with_review(review)
        self._sync_projection(source, envelope)
        return check

    def apply_many(self, source: dict[str, Any], reviews: Iterable[ReviewDecision | dict[str, Any]]) -> UnifiedResultEnvelope:
        envelope = self.envelope_for_source(source)
        for value in reviews:
            review = value if isinstance(value, ReviewDecision) else ReviewDecision.from_dict(value)
            try:
                check = envelope.check(review.result_key)
            except KeyError:
                continue
            previous = review.before.get("evidence_signature")
            if previous and previous != _signature(check):
                review.stale = True
            review.before.setdefault("evidence_signature", _signature(check))
            review.before.setdefault("conclusion", check.conclusion)
            envelope.with_review(review)
        self._sync_projection(source, envelope)
        return envelope

    def save(self, source: dict[str, Any], *, key: str, decision: str,
             reviewer: str, reason: str, candidate_id: str | None = None,
             before: dict[str, Any] | None = None,
             after: dict[str, Any] | None = None) -> tuple[CheckResult, ReviewDecision]:
        if decision not in VALID_DECISIONS:
            raise ValueError("无效复核结论")
        reviewer = str(reviewer or "").strip()
        reason = str(reason or "").strip()
        if not reviewer or not reason:
            raise ValueError("复核人和原因不能为空")
        envelope = self.envelope_for_source(source)
        try:
            check = envelope.check(key)
        except KeyError as exc:
            raise FileNotFoundError("检查项不存在") from exc
        candidate_id = str(candidate_id).strip() if candidate_id else None
        if candidate_id and not any(str(item.get("id") or "") == candidate_id for item in check.candidates):
            raise ValueError("候选金额不属于当前记录")
        if check.resolution_status == "UNRESOLVED" and decision in ("一致", "不一致"):
            raise ValueError("请记录复核意见和候选来源。未绑定金额不能直接标为一致或不一致。")
        previous = check.review
        review_before = {
            **(dict(before or {})),
            "decision": previous.decision if previous else "",
            "conclusion": check.conclusion,
            "evidence_signature": _signature(check),
        }
        review_after = {
            **(dict(after or {})),
            "decision": decision,
        }
        current = ReviewDecision(
            result_key=check.key,
            decision=decision,
            reason=reason,
            reviewer=reviewer,
            time=self._now(),
            candidate_id=candidate_id,
            before=review_before,
            after=review_after,
        )
        # Reuse the existing immutable result while only attaching review state.
        envelope.with_review(current)
        self._sync_projection(source, envelope)
        return check, current

    def legacy_reviews(self, source: dict[str, Any]) -> list[ReviewDecision]:
        """Read reviews from canonical storage, then from the migration projection."""
        reviews: list[ReviewDecision] = []
        payload = source.get("result_envelope")
        if payload:
            try:
                envelope = UnifiedResultEnvelope.from_dict(payload)
                reviews = list(envelope.reviews)
            except (TypeError, ValueError, KeyError):
                reviews = []
        if source.get("review_decisions"):
            reviews = [ReviewDecision.from_dict(item) for item in source.get("review_decisions") or []
                       if isinstance(item, dict)]
        if not reviews:
            for item in source.get("results") or []:
                raw = item.get("review") if isinstance(item, dict) else None
                if isinstance(raw, dict) and raw:
                    legacy_id = str(item.get("id") or "")
                    key = str(item.get("key") or (f"{source.get('id')}:{legacy_id}" if source.get("id") else legacy_id))
                    reviews.append(ReviewDecision.from_dict({**raw, "result_key": key}))
        return reviews
