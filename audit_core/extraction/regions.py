"""Deterministic table-region detection from word geometry."""
from __future__ import annotations

import hashlib
from typing import Protocol, runtime_checkable

from audit_core.contracts.document import DocumentPage, TableRegion
from audit_core.extraction.amounts import amount_tokens


@runtime_checkable
class RegionProvider(Protocol):
    def detect(self, page: DocumentPage) -> list[TableRegion]:
        ...


def _row_groups(page: DocumentPage) -> list[dict]:
    rows: list[dict] = []
    height = float(page.height or 0)
    tolerance = max(3.0, height * 0.018)
    words = [
        word for word in page.words
        if isinstance(word, dict) and word.get("bbox") and str(word.get("text") or "").strip()
    ]
    for word in sorted(words, key=lambda item: (
        float((item.get("bbox") or [0, 0, 0, 0])[1]),
        float((item.get("bbox") or [0, 0, 0, 0])[0]),
    )):
        bbox = [float(item) for item in word["bbox"][:4]]
        center = (bbox[1] + bbox[3]) / 2
        selected = None
        for row in reversed(rows[-4:]):
            if abs(center - row["center"]) <= tolerance:
                selected = row
                break
        if selected is None:
            selected = {"center": center, "words": [], "bbox": bbox}
            rows.append(selected)
        selected["words"].append(word)
        selected["center"] = sum(
            (float(item["bbox"][1]) + float(item["bbox"][3])) / 2
            for item in selected["words"]
        ) / len(selected["words"])
        selected["bbox"] = [
            min(float(item["bbox"][0]) for item in selected["words"]),
            min(float(item["bbox"][1]) for item in selected["words"]),
            max(float(item["bbox"][2]) for item in selected["words"]),
            max(float(item["bbox"][3]) for item in selected["words"]),
        ]
    for row in rows:
        row["words"].sort(key=lambda item: float(item["bbox"][0]))
        row["text"] = " ".join(str(item.get("text") or "") for item in row["words"])
        row["numeric_tokens"] = amount_tokens(row["text"])
    return sorted(rows, key=lambda item: item["bbox"][1])


def _union(boxes: list[list[float]]) -> list[float] | None:
    boxes = [box for box in boxes if box]
    if not boxes:
        return None
    return [
        min(float(box[0]) for box in boxes),
        min(float(box[1]) for box in boxes),
        max(float(box[2]) for box in boxes),
        max(float(box[3]) for box in boxes),
    ]


def _region_id(page: DocumentPage, bbox: list[float], index: int) -> str:
    identity = f"{page.page_number}:{index}:{':'.join(str(round(item, 1)) for item in bbox)}"
    return "REG-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]


class DeterministicRegionProvider:
    """Split a page into table bands using numeric rows and vertical gaps."""

    method = "deterministic-word-geometry"

    def detect(self, page: DocumentPage) -> list[TableRegion]:
        rows = _row_groups(page)
        if not rows:
            return []
        height = float(page.height or 0)
        gap_limit = max(12.0, height * 0.045)
        numeric_indices = [index for index, row in enumerate(rows) if row["numeric_tokens"]]
        if not numeric_indices:
            return []
        def band_start(index: int) -> int:
            start = index
            while start > 0 and index - start < 3:
                gap = float(rows[start]["bbox"][1]) - float(rows[start - 1]["bbox"][3])
                if gap > gap_limit:
                    break
                start -= 1
            return start

        bands: list[tuple[int, int]] = []
        start = band_start(numeric_indices[0])
        last_numeric = numeric_indices[0]
        for order, index in enumerate(numeric_indices[1:], start=1):
            previous = numeric_indices[order - 1]
            gap = float(rows[index]["bbox"][1]) - float(rows[previous]["bbox"][3])
            non_numeric = index - previous - 1
            if gap > gap_limit or non_numeric > 3:
                bands.append((start, last_numeric))
                start = band_start(index)
            last_numeric = index
        bands.append((start, last_numeric))
        regions: list[TableRegion] = []
        for index, (start, end) in enumerate(bands):
            band_rows = rows[start:end + 1]
            numeric_rows = [row for row in band_rows if row["numeric_tokens"]]
            if len(numeric_rows) < 2:
                continue
            bbox = _union([row["bbox"] for row in band_rows])
            if bbox is None:
                continue
            methods = sorted({
                str(word.get("method") or "")
                for row in band_rows for word in row["words"]
                if str(word.get("method") or "")
            })
            regions.append(TableRegion(
                id=_region_id(page, bbox, index),
                page=page.page_number,
                bbox=bbox,
                kind="table_region",
                confidence=0.78 if page.visual_table_evidence else 0.64,
                method=self.method,
                evidence={
                    "numeric_rows": len(numeric_rows),
                    "row_count": len(band_rows),
                    "methods": methods,
                    "text_geometry_estimated": bool(
                        any(word.get("estimated") for row in band_rows for word in row["words"])
                    ),
                },
            ))
        if not regions and page.visual_table_evidence:
            bbox = _union([row["bbox"] for row in rows])
            if bbox:
                regions.append(TableRegion(
                    id=_region_id(page, bbox, 0), page=page.page_number, bbox=bbox,
                    kind="page_table_region", confidence=0.55, method=self.method,
                    evidence={"numeric_rows": len(numeric_indices), "fallback": True},
                ))
        return regions


def regions_for_page(page: DocumentPage) -> list[TableRegion]:
    """Return the shared page geometry or compute it once as a fallback."""
    geometry = page.geometry or {}
    if "table_regions" in geometry:
        return [TableRegion.from_dict(item) for item in geometry.get("table_regions") or []]
    return DeterministicRegionProvider().detect(page)


def region_for_bbox(regions: list[TableRegion], bbox: list[float] | None) -> TableRegion | None:
    if not bbox:
        return None
    x0, y0, x1, y1 = map(float, bbox[:4])
    best = None
    best_overlap = 0.0
    for region in regions:
        if not region.bbox:
            continue
        rx0, ry0, rx1, ry1 = region.bbox
        overlap = max(0.0, min(x1, rx1) - max(x0, rx0)) * max(0.0, min(y1, ry1) - max(y0, ry0))
        area = max(1.0, min(x1 - x0, rx1 - rx0) * min(y1 - y0, ry1 - ry0))
        ratio = overlap / area
        if ratio > best_overlap:
            best, best_overlap = region, ratio
    return best if best_overlap >= 0.15 else None


__all__ = [
    "DeterministicRegionProvider",
    "RegionProvider",
    "region_for_bbox",
]
