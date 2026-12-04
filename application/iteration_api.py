"""Stable application facade for frozen-fact iteration replay."""
from __future__ import annotations

from audit_core.contracts.iteration import FrozenIterationRequest

from .iteration_service import load_iteration_result as _load_iteration_result
from .iteration_service import run_frozen_iteration as _run_frozen_iteration


def run_frozen_iteration(request: FrozenIterationRequest) -> dict:
    return _run_frozen_iteration(request)


def load_iteration_result(path: str):
    return _load_iteration_result(path)


__all__ = ["FrozenIterationRequest", "load_iteration_result", "run_frozen_iteration"]
