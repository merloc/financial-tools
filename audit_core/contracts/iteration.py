"""Stable contracts for frozen-fact iteration replay."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FrozenIterationRequest:
    task_roots: tuple[str, ...]
    output_dir: str
    expected_files: int = 0


__all__ = ["FrozenIterationRequest"]
