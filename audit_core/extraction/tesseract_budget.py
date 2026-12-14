"""Process-wide Tesseract concurrency budget and backpressure state."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from threading import Condition
from time import monotonic
from typing import Any, Callable, Iterator


class TesseractBudgetError(RuntimeError):
    """Base error for global Tesseract budget acquisition."""


class TesseractBudgetClosed(TesseractBudgetError):
    """Raised when the budget is closed while callers are waiting."""


class TesseractBudgetCancelled(TesseractBudgetError):
    """Raised when a caller cancels while waiting for a process slot."""


class TesseractProcessBudget:
    """FIFO process budget shared by every Tesseract subprocess."""

    def __init__(self, capacity: int = 2, *,
                 clock: Callable[[], float] = monotonic) -> None:
        if int(capacity) < 1:
            raise ValueError("Tesseract process capacity must be at least 1")
        self.capacity = int(capacity)
        self._clock = clock
        self._condition = Condition()
        self._waiters: deque[object] = deque()
        self._active = 0
        self._closed = False

    @contextmanager
    def acquire(self, *, cancel: Callable[[], bool] | None = None,
                poll_interval: float = 0.25) -> Iterator[float]:
        """Acquire one slot and yield the time spent waiting."""
        token = object()
        started = self._clock()
        granted = False
        with self._condition:
            if self._closed:
                raise TesseractBudgetClosed("Tesseract process budget is closed")
            self._waiters.append(token)
            try:
                while True:
                    if self._closed:
                        raise TesseractBudgetClosed(
                            "Tesseract process budget closed while waiting"
                        )
                    if cancel is not None and cancel():
                        raise TesseractBudgetCancelled(
                            "Tesseract process budget wait was cancelled"
                        )
                    if self._waiters[0] is token and self._active < self.capacity:
                        self._waiters.popleft()
                        self._active += 1
                        granted = True
                        break
                    self._condition.wait(max(0.01, float(poll_interval)))
            finally:
                if not granted and token in self._waiters:
                    self._waiters.remove(token)
                    self._condition.notify_all()
            wait_seconds = self._clock() - started
        try:
            yield wait_seconds
        finally:
            with self._condition:
                self._active = max(0, self._active - 1)
                self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def snapshot(self) -> dict[str, Any]:
        with self._condition:
            return {
                "capacity": self.capacity,
                "active_processes": self._active,
                "waiting_processes": len(self._waiters),
                "closed": self._closed,
            }


class OcrBackpressureState:
    """Track repeated OCR timeouts and expose a global cooldown."""

    def __init__(self, *, timeout_threshold: int = 2,
                 aggregation_window_seconds: float = 60.0,
                 cooldown_seconds: float = 30.0,
                 clock: Callable[[], float] = monotonic) -> None:
        self.timeout_threshold = max(1, int(timeout_threshold))
        self.aggregation_window_seconds = max(0.0, float(aggregation_window_seconds))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._clock = clock
        self._condition = Condition()
        self._window_started = self._clock()
        self._timeout_count = 0
        self._cooldown_until = 0.0
        self._last_timeout_at = 0.0

    def record_timeout(self, *, at: float | None = None) -> None:
        now = self._clock() if at is None else float(at)
        with self._condition:
            if now - self._window_started > self.aggregation_window_seconds:
                self._window_started = now
                self._timeout_count = 0
            self._timeout_count += 1
            self._last_timeout_at = now
            if self._timeout_count >= self.timeout_threshold:
                self._cooldown_until = max(
                    self._cooldown_until, now + self.cooldown_seconds,
                )
                self._condition.notify_all()

    def record_success(self) -> None:
        with self._condition:
            self._timeout_count = 0
            self._window_started = self._clock()

    def cooldown_remaining(self, *, at: float | None = None) -> float:
        now = self._clock() if at is None else float(at)
        with self._condition:
            return max(0.0, self._cooldown_until - now)

    def snapshot(self) -> dict[str, Any]:
        now = self._clock()
        with self._condition:
            return {
                "timeout_threshold": self.timeout_threshold,
                "timeout_count": self._timeout_count,
                "window_started": self._window_started,
                "last_timeout_at": self._last_timeout_at,
                "cooldown_until": self._cooldown_until,
                "cooldown_remaining_seconds": max(0.0, self._cooldown_until - now),
            }


__all__ = [
    "OcrBackpressureState",
    "TesseractBudgetCancelled",
    "TesseractBudgetClosed",
    "TesseractBudgetError",
    "TesseractProcessBudget",
]
