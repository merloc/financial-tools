"""Execute a verification plan and validate its level contract."""
from __future__ import annotations

from typing import Callable

from .models import ExecutionRunResult, StructuralEvaluation
from .plan import VerificationPlan


class VerificationExecutor:
    def __init__(self, plan: VerificationPlan):
        self.plan = plan

    def execute(self, evaluation: StructuralEvaluation,
                *, progress: Callable[[dict], None] | None = None
                ) -> ExecutionRunResult:
        checks = []
        gaps = []
        metrics: dict[str, dict] = {}
        seen_keys: set[str] = set()
        for producer in self.plan.producers:
            if progress is not None:
                try:
                    progress({"phase": "start", "level": producer.level})
                except Exception:
                    pass
            result = producer.produce(evaluation)
            if result.level != producer.level:
                raise ValueError(
                    f"producer level mismatch: {producer.level} != {result.level}"
                )
            for check in result.checks:
                if check.check_level != result.level:
                    raise ValueError(
                        f"check level mismatch: {check.key} "
                        f"{check.check_level!r} != {result.level!r}"
                    )
                if not check.check_domain:
                    raise ValueError(f"check domain missing: {check.key}")
                if check.key in seen_keys:
                    raise ValueError(f"duplicate verification check key: {check.key}")
                seen_keys.add(check.key)
            metrics[result.level] = dict(result.metrics)
            candidates = int(
                result.metrics.get("candidates")
                or result.metrics.get("reference_needs")
                or 0
            )
            if int(result.metrics.get("generated") or 0) != candidates:
                raise ValueError(
                    f"{result.level} generated checks do not cover candidates"
                )
            checks.extend(result.checks)
            gaps.extend(result.gaps)
            if progress is not None:
                try:
                    progress({
                        "phase": "finish",
                        "level": producer.level,
                        "generated": int(result.metrics.get("generated") or 0),
                    })
                except Exception:
                    pass
        return ExecutionRunResult(
            checks=checks,
            level_metrics=metrics,
            gaps=gaps,
            evaluation=evaluation,
            metadata={"execution_profile": self.plan.name},
        )


__all__ = ["VerificationExecutor"]
