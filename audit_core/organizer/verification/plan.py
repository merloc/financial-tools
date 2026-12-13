"""Verification plan registry: REL/MOV are absent from the achieve plan."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from .models import CheckProducer, VerificationLevel
from .producers import L1MainTotalProducer, L2MainNoteProducer, L3NoteTotalProducer

ProducerFactory = Callable[[], CheckProducer]

PRODUCER_FACTORIES: dict[str, ProducerFactory] = {
    "L1": L1MainTotalProducer,
    "L2": L2MainNoteProducer,
    "L3": L3NoteTotalProducer,
}


@dataclass(frozen=True)
class VerificationPlan:
    name: str
    producers: tuple[CheckProducer, ...]

    @property
    def levels(self) -> tuple[str, ...]:
        return tuple(producer.level for producer in self.producers)


def create_plan(name: str, levels: Iterable[VerificationLevel]) -> VerificationPlan:
    ordered = tuple(levels)
    if len(set(ordered)) != len(ordered):
        raise ValueError(f"duplicate verification level: {ordered}")
    unknown = set(ordered) - set(PRODUCER_FACTORIES)
    if unknown:
        raise ValueError(f"unknown verification level: {sorted(unknown)}")
    return VerificationPlan(
        name=name,
        producers=tuple(PRODUCER_FACTORIES[level]() for level in ordered),
    )


ACHIEVE_PLAN = create_plan("achieve", ("L1", "L2", "L3"))


__all__ = [
    "ACHIEVE_PLAN",
    "PRODUCER_FACTORIES",
    "ProducerFactory",
    "VerificationPlan",
    "create_plan",
]
