"""Shared Tesseract subprocess runner with global budget accounting."""
from __future__ import annotations

import subprocess
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Callable, Sequence

from audit_core.extraction.tesseract_budget import (
    OcrBackpressureState,
    TesseractBudgetCancelled,
    TesseractBudgetClosed,
    TesseractProcessBudget,
)


@dataclass
class TesseractRunResult:
    stdout: bytes = b""
    stderr: bytes = b""
    returncode: int = -1
    duration_seconds: float = 0.0
    budget_wait_seconds: float = 0.0
    timed_out: bool = False
    error: str = ""
    error_type: str = ""
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.error and self.returncode == 0 and not self.timed_out


def run_tesseract(
    command: Sequence[str],
    *,
    payload: bytes,
    timeout: float,
    process_budget: TesseractProcessBudget | None = None,
    backpressure: OcrBackpressureState | None = None,
    cancel: Callable[[], bool] | None = None,
    metadata: dict[str, object] | None = None,
) -> TesseractRunResult:
    """Run one Tesseract process while holding the shared process budget.

    Budget wait time is intentionally excluded from the execution timeout.
    """
    budget_context = (
        process_budget.acquire(cancel=cancel)
        if process_budget is not None else nullcontext(0.0)
    )
    try:
        with budget_context as wait_seconds:
            started = time.perf_counter()
            try:
                process = subprocess.run(
                    list(command),
                    input=payload,
                    capture_output=True,
                    timeout=max(0.1, float(timeout)),
                )
            except subprocess.TimeoutExpired as exc:
                duration = time.perf_counter() - started
                if backpressure is not None:
                    backpressure.record_timeout()
                return TesseractRunResult(
                    stdout=exc.stdout or b"",
                    stderr=exc.stderr or b"",
                    duration_seconds=duration,
                    budget_wait_seconds=float(wait_seconds or 0.0),
                    timed_out=True,
                    error=str(exc),
                    error_type="timeout",
                    metadata=dict(metadata or {}),
                )
            except TesseractBudgetCancelled as exc:
                return TesseractRunResult(
                    error=str(exc),
                    error_type="budget_cancelled",
                    metadata=dict(metadata or {}),
                )
            except TesseractBudgetClosed as exc:
                return TesseractRunResult(
                    error=str(exc),
                    error_type="budget_closed",
                    metadata=dict(metadata or {}),
                )
            except OSError as exc:
                duration = time.perf_counter() - started
                return TesseractRunResult(
                    duration_seconds=duration,
                    budget_wait_seconds=float(wait_seconds or 0.0),
                    error=str(exc),
                    error_type="launch_error",
                    metadata=dict(metadata or {}),
                )
            duration = time.perf_counter() - started
            if process.returncode == 0 and backpressure is not None:
                backpressure.record_success()
            return TesseractRunResult(
                stdout=process.stdout,
                stderr=process.stderr,
                returncode=int(process.returncode),
                duration_seconds=duration,
                budget_wait_seconds=float(wait_seconds or 0.0),
                error_type="" if process.returncode == 0 else "return_code",
                metadata=dict(metadata or {}),
            )
    except (TesseractBudgetCancelled, TesseractBudgetClosed) as exc:
        return TesseractRunResult(
            error=str(exc),
            error_type="budget_cancelled"
            if isinstance(exc, TesseractBudgetCancelled) else "budget_closed",
            metadata=dict(metadata or {}),
        )


__all__ = ["TesseractRunResult", "run_tesseract"]
