"""Logical OCR wave ordering and launch budget checks."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable


OCR_WAVES = ("toc", "bootstrap", "scan_run", "numeric")
MAX_REGULAR_OCR_WAVES = 4


def normalize_wave(value: str | None) -> str:
    wave = str(value or "bootstrap")
    if wave not in OCR_WAVES:
        raise ValueError(f"unsupported OCR wave: {wave}")
    return wave


def annotate_graph(graph: dict[str, Any], wave: str) -> dict[str, Any]:
    """Attach one logical wave to every target and execution record."""
    wave = normalize_wave(wave)
    graph["wave"] = wave
    for collection in ("targets", "skipped", "executed", "failed"):
        for item in graph.get(collection) or []:
            item["wave"] = wave
    for batch in graph.get("batches") or []:
        batch["wave"] = wave
    return graph


@dataclass
class OcrWaveBudget:
    max_regular_waves: int = MAX_REGULAR_OCR_WAVES
    used_waves: list[str] = field(default_factory=list)
    extended_reasons: list[dict[str, Any]] = field(default_factory=list)

    @property
    def regular_wave_count(self) -> int:
        return len(self.used_waves)

    def record(self, wave: str, *, reason: str = "") -> None:
        wave = normalize_wave(wave)
        if wave not in self.used_waves:
            if len(self.used_waves) >= self.max_regular_waves:
                raise ValueError("OCR regular wave budget exceeded")
            self.used_waves.append(wave)
        if reason:
            self.extended_reasons.append({"wave": wave, "reason": reason})

    def summary(self) -> dict[str, Any]:
        return {
            "max_regular_waves": self.max_regular_waves,
            "regular_wave_count": len(self.used_waves),
            "used_waves": list(self.used_waves),
            "extended_reasons": list(self.extended_reasons),
        }


def wave_counts(graphs: Iterable[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for graph in graphs:
        wave = str(graph.get("wave") or "unknown")
        counts[wave] = counts.get(wave, 0) + 1
    return dict(sorted(counts.items()))


__all__ = [
    "MAX_REGULAR_OCR_WAVES",
    "OCR_WAVES",
    "OcrWaveBudget",
    "annotate_graph",
    "normalize_wave",
    "wave_counts",
]
