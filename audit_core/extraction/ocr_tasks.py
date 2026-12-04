"""Unified OCR target planning, classification and batch scheduling.

The planner is deliberately independent from execution.  It consumes a whole
document's page geometry, classifies table candidates and emits one deterministic
task graph.  Callers can therefore plan navigation, coverage, image and note
targets together instead of starting Tesseract opportunistically per page.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Iterable

from audit_core.contracts.document import DocumentPage, TableRegion
from audit_core.extraction.amounts import amount_tokens
from audit_core.extraction.coverage import PageCoverage, load_extraction_policy
from audit_core.extraction.regions import DeterministicRegionProvider


def _page_number(page: dict[str, Any]) -> int | None:
    return page.get("page", page.get("page_number"))


def _page_text(page: dict[str, Any]) -> str:
    return str(page.get("raw") or page.get("text") or "")


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha(value: Any) -> str:
    return hashlib.sha256(_stable_json(value).encode("utf-8")).hexdigest()


def _normalized_bbox(value: Iterable[float] | None, width: float, height: float) -> list[float] | None:
    if not value:
        return None
    try:
        box = [float(item) for item in value[:4]]
    except (TypeError, ValueError):
        return None
    if len(box) != 4 or box[2] <= box[0] or box[3] <= box[1]:
        return None
    return [round(box[0] / max(1.0, width), 4), round(box[1] / max(1.0, height), 4),
            round(box[2] / max(1.0, width), 4), round(box[3] / max(1.0, height), 4)]


def _word_rows(words: list[dict[str, Any]], height: float) -> list[dict[str, Any]]:
    tolerance = max(3.0, height * 0.018)
    rows: list[dict[str, Any]] = []
    for word in sorted(
        (item for item in words if isinstance(item, dict) and item.get("bbox") and str(item.get("text") or "").strip()),
        key=lambda item: (float(item["bbox"][1]), float(item["bbox"][0])),
    ):
        box = [float(item) for item in word["bbox"][:4]]
        center = (box[1] + box[3]) / 2
        selected = next((row for row in reversed(rows[-4:]) if abs(center - row["center"]) <= tolerance), None)
        if selected is None:
            selected = {"center": center, "words": [], "bbox": list(box)}
            rows.append(selected)
        selected["words"].append(word)
        selected["center"] = sum(
            (float(item["bbox"][1]) + float(item["bbox"][3])) / 2 for item in selected["words"]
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
    return sorted(rows, key=lambda item: (float(item["bbox"][1]), float(item["bbox"][0])))


SENTENCE_PUNCTUATION = ("。", "；", ";", "！", "!", "？", "?", "，", ",", "：", ":")


def _compact_word(value: Any) -> str:
    return "".join(str(value or "").split())


def _is_numeric_cell_text(value: Any) -> bool:
    """A numeric table cell is short and contains little prose context."""
    text = _compact_word(value)
    if not text or not amount_tokens(text) or len(text) > 32:
        return False
    if any(marker in text for marker in ("。", "；", ";", "！", "!", "？", "?")):
        return False
    thousands_commas = all(
        len(chunk.replace(",", "")) <= 3 for chunk in re.findall(r"\d[\d,]*", text)
    )
    if "," in text and not thousands_commas:
        return False
    cjk = sum(1 for char in text if "\u3400" <= char <= "\u9fff")
    return cjk <= 4


def _is_label_cell_text(value: Any) -> bool:
    text = _compact_word(value)
    if not text or len(text) > 60 or _is_numeric_cell_text(text):
        return False
    if any(marker in text for marker in ("。", "；", ";", "！", "!", "？", "?")):
        return False
    return bool(re.search(r"[\u3400-\u9fffA-Za-z]", text))


def _column_clusters(words: list[dict[str, Any]], width: float,
                     policy: dict[str, Any]) -> list[dict[str, Any]]:
    tolerance = max(8.0, width * float(policy.get("column_x_tolerance_ratio", 0.035)))
    clusters: list[dict[str, Any]] = []
    for word in sorted(
        (item for item in words if item.get("bbox") and str(item.get("text") or "").strip()),
        key=lambda item: (float(item["bbox"][0]) + float(item["bbox"][2])) / 2,
    ):
        box = [float(item) for item in word["bbox"][:4]]
        center = (box[0] + box[2]) / 2
        if not clusters or abs(center - clusters[-1]["center"]) > tolerance:
            clusters.append({"center": center, "boxes": [box]})
        else:
            cluster = clusters[-1]
            cluster["boxes"].append(box)
            cluster["center"] = sum((item[0] + item[2]) / 2 for item in cluster["boxes"]) / len(cluster["boxes"])
    min_support = int(policy.get("min_column_support", 2))
    return [
        {
            "x_center": round(cluster["center"], 2),
            "support": len(cluster["boxes"]),
            "bbox": [
                min(box[0] for box in cluster["boxes"]), min(box[1] for box in cluster["boxes"]),
                max(box[2] for box in cluster["boxes"]), max(box[3] for box in cluster["boxes"]),
            ],
        }
        for cluster in clusters if len(cluster["boxes"]) >= min_support
    ]


def _numeric_columns(words: list[dict[str, Any]], width: float,
                     policy: dict[str, Any]) -> list[dict[str, Any]]:
    numeric_words = [word for word in words if _is_numeric_cell_text(word.get("text"))]
    return _column_clusters(numeric_words, width, policy)


def _text_columns(words: list[dict[str, Any]], width: float,
                  policy: dict[str, Any]) -> list[dict[str, Any]]:
    label_words = [word for word in words if _is_label_cell_text(word.get("text"))]
    return _column_clusters(label_words, width, policy)


@dataclass
class PageGeometry:
    page: int | None
    rows: list[dict[str, Any]] = field(default_factory=list)
    tokens: list[dict[str, Any]] = field(default_factory=list)
    amount_tokens: list[dict[str, Any]] = field(default_factory=list)
    numeric_columns: list[dict[str, Any]] = field(default_factory=list)
    text_columns: list[dict[str, Any]] = field(default_factory=list)
    table_regions: list[dict[str, Any]] = field(default_factory=list)
    table_segments: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "rows": list(self.rows),
            "tokens": list(self.tokens),
            "amount_tokens": list(self.amount_tokens),
            "numeric_columns": list(self.numeric_columns),
            "text_columns": list(self.text_columns),
            "table_regions": list(self.table_regions),
            "table_segments": list(self.table_segments),
            "coverage": dict(self.coverage),
            "fingerprint": self.fingerprint,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PageGeometry":
        return cls(
            page=data.get("page"), rows=list(data.get("rows") or []),
            tokens=list(data.get("tokens") or []), amount_tokens=list(data.get("amount_tokens") or []),
            numeric_columns=list(data.get("numeric_columns") or []),
            text_columns=list(data.get("text_columns") or []),
            table_regions=list(data.get("table_regions") or []),
            table_segments=list(data.get("table_segments") or []),
            coverage=dict(data.get("coverage") or {}),
            fingerprint=str(data.get("fingerprint") or ""),
        )


class PageGeometryCache:
    """Small deterministic LRU cache keyed by page content and policy."""

    def __init__(self, max_pages: int = 512):
        self.max_pages = max(1, int(max_pages))
        self._items: OrderedDict[str, PageGeometry] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def key(self, page: dict[str, Any], policy: dict[str, Any] | None = None) -> str:
        words = page.get("words") or []
        return _sha({
            "page": _page_number(page),
            "text": _page_text(page),
            "words": words,
            "width": page.get("width"),
            "height": page.get("height"),
            "images": page.get("image_regions") or page.get("ocr_regions") or [],
            "policy": policy or {},
        })

    def get(self, key: str) -> PageGeometry | None:
        value = self._items.pop(key, None)
        if value is None:
            self.misses += 1
            return None
        self.hits += 1
        self._items[key] = value
        return value

    def put(self, key: str, value: PageGeometry) -> PageGeometry:
        self._items.pop(key, None)
        self._items[key] = value
        while len(self._items) > self.max_pages:
            self._items.popitem(last=False)
        return value

    def stats(self) -> dict[str, int]:
        return {"hits": self.hits, "misses": self.misses, "size": len(self._items), "max_pages": self.max_pages}


class PageGeometryBuilder:
    def __init__(self, policy: dict[str, Any] | None = None, cache: PageGeometryCache | None = None):
        self.policy = policy or load_extraction_policy()
        geometry_policy = self.policy.get("geometry_cache") or {}
        self.cache = cache or PageGeometryCache(int(geometry_policy.get("max_pages", 512)))
        region_policy = self.policy.get("regions") or {}
        self.region_provider = DeterministicRegionProvider()

    def build(self, page: dict[str, Any], coverage: PageCoverage | dict[str, Any] | None = None) -> PageGeometry:
        key = self.cache.key(page, self.policy)
        cached = self.cache.get(key)
        if cached is not None:
            if coverage and not cached.coverage:
                cached.coverage = coverage.to_dict() if isinstance(coverage, PageCoverage) else dict(coverage)
            return cached
        width = float(page.get("width") or 0)
        height = float(page.get("height") or 0)
        words = [dict(item) for item in page.get("words") or [] if isinstance(item, dict)]
        rows = _word_rows(words, height)
        numeric = [word for word in words if _is_numeric_cell_text(word.get("text"))]
        contract_page = DocumentPage.from_dict(page)
        try:
            regions = [region.to_dict() for region in self.region_provider.detect(contract_page)]
        except (TypeError, ValueError):
            regions = []
        if isinstance(coverage, PageCoverage):
            coverage_payload = coverage.to_dict()
        elif isinstance(coverage, (list, tuple)):
            matching = next((item for item in coverage if (
                item.page if isinstance(item, PageCoverage) else item.get("page")
            ) == _page_number(page)), None)
            if isinstance(matching, PageCoverage):
                coverage_payload = matching.to_dict()
            elif isinstance(matching, dict):
                coverage_payload = dict(matching)
            else:
                coverage_payload = dict(page.get("coverage") or {})
        else:
            coverage_payload = dict(coverage or page.get("coverage") or {})
        geometry = PageGeometry(
            page=_page_number(page), rows=rows, tokens=words,
            amount_tokens=numeric,
            numeric_columns=_numeric_columns(words, width, self.policy.get("regions") or {}),
            text_columns=_text_columns(words, width, self.policy.get("regions") or {}),
            table_regions=regions,
            table_segments=[],
            coverage=coverage_payload,
            fingerprint=_sha({
                "text": _page_text(page),
                "words": [
                    [word.get("text"), _normalized_bbox(word.get("bbox"), width, height)]
                    for word in words
                ],
                "regions": regions,
            }),
        )
        return self.cache.put(key, geometry)


@dataclass
class OcrTarget:
    target_id: str
    page: int
    bbox: list[float] | None
    region_kind: str
    source: str
    priority: int
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)
    required: bool = True
    estimated_cost: float = 0.0
    language: str = ""
    resolution_scale: float = 2.0
    psm: int = 6
    round: int = 0
    status: str = "planned"

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id, "page": self.page,
            "bbox": list(self.bbox) if self.bbox else None,
            "region_kind": self.region_kind, "source": self.source,
            "priority": self.priority, "reason": self.reason,
            "evidence": dict(self.evidence), "required": self.required,
            "estimated_cost": self.estimated_cost, "language": self.language,
            "resolution_scale": self.resolution_scale, "psm": self.psm,
            "round": self.round, "status": self.status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OcrTarget":
        return cls(
            target_id=str(data.get("target_id") or ""), page=int(data.get("page") or 0),
            bbox=list(data["bbox"]) if data.get("bbox") else None,
            region_kind=str(data.get("region_kind") or "full_page"),
            source=str(data.get("source") or "unknown"), priority=int(data.get("priority") or 5),
            reason=str(data.get("reason") or ""), evidence=dict(data.get("evidence") or {}),
            required=bool(data.get("required", True)),
            estimated_cost=float(data.get("estimated_cost") or 0),
            language=str(data.get("language") or ""),
            resolution_scale=float(data.get("resolution_scale") or 2.0),
            psm=int(data.get("psm") or 6), round=int(data.get("round") or 0),
            status=str(data.get("status") or "planned"),
        )

    def dedupe_key(self, width: float, height: float) -> tuple[Any, ...]:
        return (
            self.page, tuple(_normalized_bbox(self.bbox, width, height) or ()),
            self.region_kind, self.language, round(self.resolution_scale, 2), self.psm,
        )


@dataclass
class OcrBatch:
    batch_id: str
    target_ids: list[str]
    targets: list[dict[str, Any]]
    language: str
    psm: int
    resolution_scale: float
    estimated_pixels: float
    status: str = "planned"

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id, "target_ids": list(self.target_ids),
            "targets": list(self.targets), "language": self.language, "psm": self.psm,
            "resolution_scale": self.resolution_scale,
            "estimated_pixels": self.estimated_pixels, "status": self.status,
        }


@dataclass
class OcrResult:
    target_id: str
    page: int
    bbox: list[float] | None
    text: str
    confidence: float
    method: str
    words: list[dict[str, Any]]
    duration_seconds: float = 0.0
    batch_id: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id, "page": self.page,
            "bbox": list(self.bbox) if self.bbox else None,
            "text": self.text, "confidence": self.confidence, "method": self.method,
            "words": list(self.words), "duration_seconds": self.duration_seconds,
            "batch_id": self.batch_id, "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OcrResult":
        return cls(
            target_id=str(data.get("target_id") or ""), page=int(data.get("page") or 0),
            bbox=list(data["bbox"]) if data.get("bbox") else None,
            text=str(data.get("text") or ""), confidence=float(data.get("confidence") or 0),
            method=str(data.get("method") or ""), words=list(data.get("words") or []),
            duration_seconds=float(data.get("duration_seconds") or 0),
            batch_id=str(data.get("batch_id") or ""), error=str(data.get("error") or ""),
        )


class TableAmountCandidateClassifier:
    """Classify why a page needs OCR, defaulting uncertainty to OCR."""

    FINANCIAL = ("资产", "資產", "负债", "負債", "权益", "權益", "利润", "利潤", "损益", "損益",
                 "现金", "現金", "收入", "收益", "成本", "费用", "費用", "余额", "餘額", "金额", "金額",
                 "账面", "賬面", "公允", "附注", "附註", "项目", "項目")
    NON_FINANCIAL = ("公司治理", "企業管治", "董事会", "董事會", "监事会", "監事會", "委员会", "委員會",
                     "董事名单", "董事名單", "高级管理人员", "高級管理人員")
    HEADER = ("期末", "期初", "本期", "上期", "本年", "上年", "年度", "年末", "年初", "202", "余额", "餘額")

    def __init__(self, policy: dict[str, Any] | None = None):
        self.policy = (policy or load_extraction_policy()).get("candidate_classifier") or {}

    def classify(self, page: dict[str, Any], coverage: PageCoverage | dict[str, Any],
                 geometry: PageGeometry | None = None) -> dict[str, Any]:
        coverage = coverage if isinstance(coverage, PageCoverage) else PageCoverage.from_dict(coverage)
        text = _page_text(page)
        cjk = sum(1 for char in text if "\u3400" <= char <= "\u9fff")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        amount_count = len(amount_tokens(text))
        numeric_rows = sum(bool(amount_tokens(line)) for line in lines)
        regions = list((geometry.table_regions if geometry else []) or [])
        images = list(page.get("image_regions") or [])
        visual = bool(page.get("visual_table_evidence") or page.get("visual_tables"))
        numeric_columns = list((geometry.numeric_columns if geometry else []) or [])
        text_columns = list((geometry.text_columns if geometry else []) or [])
        min_columns = int(self.policy.get("min_table_columns", 2))
        min_rows = int(self.policy.get("min_label_rows", 2))
        amount_cell_rows = 0
        label_rows = 0
        aligned_amount_rows = 0
        for row in (geometry.rows if geometry else []) or []:
            row_words = [word for word in row.get("words") or [] if str(word.get("text") or "").strip()]
            has_numeric_cell = any(_is_numeric_cell_text(word.get("text")) for word in row_words)
            has_label_cell = any(_is_label_cell_text(word.get("text")) for word in row_words)
            amount_cell_rows += int(has_numeric_cell)
            label_rows += int(has_label_cell)
            aligned_amount_rows += int(has_numeric_cell and has_label_cell)
        compact_text = "".join(text.split())
        table_like_toc = "目录" in compact_text or "目錄" in compact_text
        financial = any(token in text for token in self.FINANCIAL)
        non_financial = any(token in text for token in self.NON_FINANCIAL)
        header_rows = []
        for row in (geometry.rows if geometry else []) or []:
            row_text = str(row.get("text") or "")
            hits = sum(token in row_text for token in self.HEADER)
            if hits >= 2 or ("项目" in row_text and hits >= 1) or (
                "項目" in row_text and hits >= 1
            ):
                header_rows.append(row_text)
        has_header = bool(header_rows)
        structure_score = 0.0
        structure_reasons: list[str] = []
        # A renderer supplied visual hint is only a candidate signal.  It can
        # also be present on ordinary pages because of decorative rules or
        # layout segmentation.  Promote it to table structure only when the
        # page has independent tabular evidence.
        visual_table_signal = bool(
            visual and (has_header or amount_cell_rows >= min_rows
                        or len(numeric_columns) >= min_columns)
        )
        if visual_table_signal:
            structure_score = max(structure_score, 0.90)
            structure_reasons.append("visual_grid")
        if numeric_columns and text_columns and aligned_amount_rows >= min_rows:
            structure_score = max(structure_score, 0.88)
            structure_reasons.append("numeric_label_columns_aligned")
        elif len(numeric_columns) >= min_columns and amount_cell_rows >= min_rows:
            structure_score = max(structure_score, 0.82)
            structure_reasons.append("multiple_numeric_columns")
        elif (
            len(text_columns) >= max(3, min_columns + 1) and label_rows >= min_rows
            and has_header and financial
        ):
            structure_score = max(structure_score, 0.74)
            structure_reasons.append("header_and_text_columns")
        elif regions and (numeric_columns or text_columns) and label_rows >= min_rows:
            structure_score = max(structure_score, 0.60)
            structure_reasons.append("region_with_column_support")
        elif aligned_amount_rows >= min_rows:
            structure_score = max(structure_score, 0.45)
            structure_reasons.append("aligned_rows_without_columns")
        structure = structure_score >= 0.65
        sentence_punctuation = sum(text.count(char) for char in "。；;！？!?")
        long_lines = sum(len(line) > 32 for line in lines)
        prose_confidence = min(0.95, 0.45 + (0.15 if sentence_punctuation >= 3 else 0)
                              + (0.15 if long_lines >= 2 else 0.10 if long_lines >= 1 else 0)
                              + (0.10 if cjk >= 40 else 0)
                              + (0.10 if not structure else 0))
        strong_table = structure_score >= 0.75
        prose_core_confidence = prose_confidence - (0.10 if not structure else 0)
        reasons = []
        if coverage.status in {"unreadable", "sparse_text"}:
            reasons.append("text_layer_gap")
        if images and coverage.status == "image_dominated":
            return self._result("image_table", True, 0.85, ["image_dominated_requires_ocr"], {
                "text_layer_gap": True, "financial_terms": financial,
                "visual_table": visual, "image_regions": len(images),
            })
        if images and coverage.status in {"unreadable", "sparse_text"} and (structure or visual or financial):
            return self._result("image_table", True, 0.78, ["sparse_text_with_image_table_signal"], {
                "text_layer_gap": True, "financial_terms": financial,
                "visual_table": visual, "image_regions": len(images),
            })
        if images and structure and financial and coverage.status != "native_sufficient":
            return self._result("image_table", True, 0.75, ["image_region_with_table_structure"], {
                "text_layer_gap": False, "financial_terms": True,
                "visual_table": visual, "image_regions": len(images),
            })
        if prose_core_confidence >= 0.80 and cjk >= int(self.policy.get("min_cjk_characters", 20)) \
                and not strong_table:
            return self._result(
                "prose_no_amount", False, prose_core_confidence,
                ["no_strong_table_structure", "prose_layout_confidence"],
                {"sentence_punctuation": sentence_punctuation, "long_lines": long_lines,
                 "numeric_columns": len(numeric_columns), "visual_table": visual},
            )
        if structure:
            if non_financial and not financial and amount_count == 0:
                return self._result(
                    "non_financial_table", False, 0.86,
                    ["table_structure_without_financial_signal", "known_non_financial_heading"],
                    {"amount_tokens": amount_count, "has_header": has_header},
                )
            if amount_cell_rows >= min_rows and not has_header and amount_count >= int(self.policy.get("min_amount_tokens", 2)):
                return self._result(
                    "table_header_gap", True, 0.75,
                    ["table_structure_present", "period_or_currency_header_missing"],
                    {"numeric_rows": numeric_rows, "amount_tokens": amount_count,
                     "aligned_amount_rows": aligned_amount_rows,
                     "amount_cell_rows": amount_cell_rows,
                     "numeric_columns": len(numeric_columns),
                     "text_columns": len(text_columns),
                     "structure_score": structure_score,
                     "table_regions": len(regions)},
                )
            if coverage.status != "native_sufficient" and has_header:
                return self._result(
                    "table_amount_gap", True, 0.9,
                    ["table_header_present", "amount_coverage_insufficient"],
                    {"numeric_rows": numeric_rows, "amount_tokens": amount_count,
                     "aligned_amount_rows": aligned_amount_rows,
                     "amount_cell_rows": amount_cell_rows,
                     "numeric_columns": len(numeric_columns),
                     "text_columns": len(text_columns),
                     "structure_score": structure_score,
                     "table_regions": len(regions)},
                )
            return self._result("uncertain_table", True, 0.65, ["table_structure_native_numeric_sufficient"],
                                {"numeric_rows": numeric_rows, "amount_cell_rows": amount_cell_rows,
                                 "amount_tokens": amount_count, "structure_score": structure_score})
        if table_like_toc and not structure:
            return self._result(
                "prose_no_amount", False, max(0.88, prose_confidence),
                ["no_table_structure", "table_of_contents_layout"],
                {"sentence_punctuation": sentence_punctuation, "long_lines": long_lines},
            )
        if prose_confidence >= 0.80 and cjk >= int(self.policy.get("min_cjk_characters", 20)):
            return self._result(
                "prose_no_amount", False, prose_confidence,
                ["no_table_structure", "prose_layout_confidence"],
                {"sentence_punctuation": sentence_punctuation, "long_lines": long_lines},
            )
        weak_table_signal = bool(
            visual or regions or numeric_columns or len(text_columns) >= 2
        )
        if not weak_table_signal or (prose_confidence >= 0.70 and not has_header):
            return self._result(
                "prose_no_amount", False, max(0.70, prose_confidence),
                ["no_amount_table_structure"],
                {"cjk_characters": cjk, "amount_tokens": amount_count,
                 "text_columns": len(text_columns), "has_header": has_header},
            )
        return self._result("uncertain_table", True, 0.55, reasons + ["classification_uncertain"],
                            {"cjk_characters": cjk, "amount_tokens": amount_count,
             "table_structure": structure, "structure_score": structure_score,
             "structure_reasons": structure_reasons, "aligned_amount_rows": aligned_amount_rows,
             "amount_cell_rows": amount_cell_rows, "numeric_columns": len(numeric_columns),
             "text_columns": len(text_columns), "has_header": has_header})

    def _result(self, status: str, requires_ocr: bool, confidence: float,
                reasons: list[str], evidence: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": status, "requires_ocr": requires_ocr,
            "confidence": round(confidence, 3), "reasons": reasons,
            "evidence": evidence,
        }


def select_region_strategy(page: dict[str, Any], geometry: PageGeometry,
                           classification: dict[str, Any], policy: dict[str, Any],
                           *, fallback_rank: int = 0) -> list[dict[str, Any]]:
    """Choose a conservative OCR region; amount-only is never the default."""
    region_policy = policy.get("region_strategy") or {}
    width = float(page.get("width") or 0)
    height = float(page.get("height") or 0)
    images = list(page.get("image_regions") or [])
    if images and (classification["status"] == "image_table" or not geometry.table_regions):
        selected = []
        for image in images:
            bbox = image.get("bbox") if isinstance(image, dict) else image
            if bbox:
                selected.append({"bbox": list(bbox), "region_kind": "image_table", "reason": "image_region"})
        if selected:
            return selected[fallback_rank:] if fallback_rank < len(selected) else [
                {"bbox": None, "region_kind": "full_page", "reason": "image_region_fallback"}
            ]
    regions = geometry.table_regions
    if regions:
        region = regions[min(fallback_rank, len(regions) - 1)]
        if fallback_rank >= len(regions):
            return [{"bbox": None, "region_kind": "full_page", "reason": "table_region_fallback"}]
        region_bbox = list(region.get("bbox") or [0, 0, width, height])
        if classification["status"] == "table_amount_gap" and amount_columns_allowed(
            page, geometry, policy
        ):
            columns = geometry.numeric_columns
            return [{
                "bbox": [
                    min(float(item["bbox"][0]) for item in columns),
                    min(float(item["bbox"][1]) for item in columns),
                    max(float(item["bbox"][2]) for item in columns),
                    max(float(item["bbox"][3]) for item in columns),
                ],
                "region_kind": "amount_columns",
                "reason": "complete_headers_and_aligned_numeric_columns",
                "region_id": str(region.get("id") or ""),
            }]
        if classification["status"] == "table_header_gap":
            numeric_boxes = [word["bbox"] for word in geometry.amount_tokens if word.get("bbox")]
            first_numeric_y = min(
                (float(box[1]) for box in numeric_boxes),
                default=region_bbox[1] + height * 0.10,
            )
            header_bottom = min(
                first_numeric_y + max(8.0, height * 0.012),
                region_bbox[1] + height * 0.12,
                region_bbox[1] + (region_bbox[3] - region_bbox[1]) * 0.30,
            )
            return [{
                "bbox": [region_bbox[0], region_bbox[1], region_bbox[2],
                        max(region_bbox[1] + 12, header_bottom)],
                "region_kind": "table_header",
                "reason": "header_gap_only_crop_header_band",
                "region_id": str(region.get("id") or ""),
            }]
        return [{
            "bbox": region_bbox,
            "region_kind": "table_band",
            "reason": "table_band_contains_header_labels_and_amounts",
            "region_id": str(region.get("id") or ""),
        }]
    if classification["status"] in {"unreadable", "sparse_text"} or (
            fallback_rank > 0 and region_policy.get("fallback_chain")):
        return [{"bbox": None, "region_kind": "full_page", "reason": "page_geometry_unavailable"}]
    words = geometry.tokens
    boxes = [word.get("bbox") for word in words if word.get("bbox")]
    if boxes:
        bbox = [min(float(box[0]) for box in boxes), min(float(box[1]) for box in boxes),
                max(float(box[2]) for box in boxes), max(float(box[3]) for box in boxes)]
        return [{"bbox": bbox, "region_kind": "table_body", "reason": "word_geometry_without_grid"}]
    return [{"bbox": None, "region_kind": "full_page", "reason": "no_reliable_region"}]


def amount_columns_allowed(page: dict[str, Any], geometry: PageGeometry, policy: dict[str, Any]) -> bool:
    """Amount-only OCR is enabled only with complete label/header provenance."""
    region_policy = policy.get("region_strategy") or {}
    if not region_policy.get("allow_amount_columns_only", True):
        return False
    if not bool(region_policy.get("amount_columns_only_requires_complete_headers", True)):
        return True
    text = _page_text(page)
    has_header = any(token in text for token in TableAmountCandidateClassifier.HEADER)
    has_labels = any(not amount_tokens(str(word.get("text") or "")) for word in geometry.tokens)
    has_columns = len(geometry.numeric_columns) >= int((policy.get("candidate_classifier") or {}).get("min_table_columns", 2))
    label_source = (page.get("token_sources") or {}).get("labels")
    return bool(has_header and has_labels and has_columns and label_source in {"pdf-text", "", None})


class OcrTargetPlanner:
    def __init__(self, policy: dict[str, Any] | None = None, *,
                 classifier: TableAmountCandidateClassifier | None = None,
                 geometry_builder: PageGeometryBuilder | None = None):
        self.policy = policy or load_extraction_policy()
        self.classifier = classifier or TableAmountCandidateClassifier(self.policy)
        self.geometry_builder = geometry_builder or PageGeometryBuilder(self.policy)
        ocr_policy = self.policy.get("ocr") or {}
        self.default_scale = float(ocr_policy.get("resolution_scale", 2.0))
        self.default_psm = int(ocr_policy.get("psm", 6))
        self.default_language = str(ocr_policy.get("language") or "")

    def plan(self, pages: Iterable[dict[str, Any]],
             coverage: Iterable[PageCoverage | dict[str, Any]], *,
             navigation: dict[str, Any] | None = None,
             candidate_regions: Iterable[dict[str, Any]] | None = None,
             round_number: int = 0, sources: Iterable[str] | None = None,
             previous_targets: Iterable[OcrTarget | dict[str, Any]] | None = None) -> dict[str, Any]:
        pages = list(pages)
        page_by_number = {_page_number(page): page for page in pages}
        coverage_by_page = {}
        for item in coverage:
            value = item if isinstance(item, PageCoverage) else PageCoverage.from_dict(item)
            if value.page is not None:
                coverage_by_page[int(value.page)] = value
        allowed_sources = set(sources or {
            "navigation_toc", "anchor_probe", "sparse_probe",
            "scan_run_fill", "coverage", "table_candidate", "image_table",
        })
        previous = []
        for item in previous_targets or []:
            previous.append(item if isinstance(item, OcrTarget) else OcrTarget.from_dict(item))
        previous_keys = {
            target.dedupe_key(
                float(page_by_number.get(target.page, {}).get("width") or 0),
                float(page_by_number.get(target.page, {}).get("height") or 0),
            )
            for target in previous
        }
        previous_full_page_numbers = {
            target.page for target in previous if target.region_kind == "full_page"
        }
        candidates: list[OcrTarget] = []
        skipped: list[dict[str, Any]] = []
        classifications: list[dict[str, Any]] = []
        candidate_pages = set()
        for region in candidate_regions or []:
            supported = region.get("table_supported_pages")
            numbers = supported if supported is not None else region.get("pages") or []
            candidate_pages.update(
                int(number) for number in numbers if number is not None
            )
        financial_nav_pages = {
            int(number)
            for target in (navigation or {}).get("targets") or []
            if any(token in str(target.get("name") or "") for token in (
                "资产负债", "資産負債", "利润", "利潤", "损益", "損益", "现金", "現金",
                "权益", "權益", "收入", "附注", "附註",
            ))
            for number in target.get("pages") or []
            if number is not None
        }
        main_statement_nav_pages = {
            int(number)
            for target in (navigation or {}).get("targets") or []
            if "附注" not in str(target.get("name") or "")
            and "附註" not in str(target.get("name") or "")
            for number in target.get("pages") or []
            if number is not None
        }
        candidate_pages.update(main_statement_nav_pages)
        anchor_probes = list(((navigation or {}).get("ocr") or {}).get("anchor_probes") or [])
        anchor_candidates = {
            int(number) for number in ((navigation or {}).get("ocr") or {}).get("anchor_candidates") or []
            if number is not None
        }
        candidate_pages.update(anchor_candidates)
        scan_probe = dict(((navigation or {}).get("scan_probe") or {}))
        sparse_probes = list(scan_probe.get("probes") or [])
        sparse_candidates = {
            int(number) for number in scan_probe.get("candidate_pages") or []
            if number is not None
        }
        candidate_pages.update(sparse_candidates)
        scan_runs = list((navigation or {}).get("scan_runs") or [])
        scan_run_pages = {
            int(number)
            for run in scan_runs
            if run.get("status") in {"candidate", "confirmed", "filling"}
            for number in range(int(run.get("start_page") or 0), int(run.get("end_page") or 0) + 1)
            if number > 0
        }
        candidate_pages.update(scan_run_pages)

        toc_pages = sorted({
            int(number) for number in ((navigation or {}).get("ocr") or {}).get("toc_candidates") or []
            if number is not None
        })
        if "navigation_toc" in allowed_sources:
            for number in toc_pages:
                if number not in page_by_number:
                    skipped.append({"page": number, "source": "navigation_toc", "reason": "page_missing"})
                    continue
                candidates.append(self._target(
                    page_by_number[number], None, "full_page", "navigation_toc", 1,
                    "toc_page_without_reliable_page_numbers",
                    {"navigation_candidate": True}, round_number,
                ))

        if "anchor_probe" in allowed_sources:
            if not anchor_probes:
                anchor_probes = [{
                    "target": "unknown",
                    "candidate_pages": sorted(anchor_candidates),
                    "status": "planned",
                    "confidence": 0.5,
                    "evidence": {"mapping_method": "toc_offset_estimate"},
                }]
            for probe in anchor_probes:
                for number in probe.get("candidate_pages") or []:
                    number = int(number)
                    if number not in page_by_number:
                        skipped.append({
                            "page": number,
                            "source": "anchor_probe",
                            "reason": "page_missing",
                            "target": probe.get("target") or "",
                        })
                        continue
                    candidates.append(self._target(
                        page_by_number[number], None, "full_page", "anchor_probe", 1,
                        "unverified_toc_anchor_probe",
                        {
                            "target": probe.get("target") or "",
                            "printed_page": probe.get("printed_page"),
                            "estimated_pdf_page": probe.get("estimated_pdf_page"),
                            "page_offset": probe.get("page_offset"),
                            "anchor_confidence": probe.get("confidence") or 0,
                            **(probe.get("evidence") or {}),
                        },
                        round_number,
                    ))

        if "sparse_probe" in allowed_sources:
            for probe in sparse_probes:
                number = probe.get("page")
                if number is None:
                    continue
                number = int(number)
                if number not in page_by_number:
                    skipped.append({
                        "page": number,
                        "source": "sparse_probe",
                        "reason": "page_missing",
                        "target": probe.get("target") or "",
                    })
                    continue
                candidates.append(self._target(
                    page_by_number[number], None, "full_page", "sparse_probe", 2,
                    f"sparse_probe:{probe.get('reason') or 'section_probe'}",
                    {
                        "target": probe.get("target") or "",
                        "probe_reason": probe.get("reason") or "",
                        "section_start": probe.get("section_start"),
                        "section_end": probe.get("section_end"),
                        "coverage_status": probe.get("coverage_status") or "unknown",
                        "estimated_pdf_page": probe.get("estimated_pdf_page"),
                        "verified_pdf_page": probe.get("verified_pdf_page"),
                    },
                    round_number,
                ))

        if "scan_run_fill" in allowed_sources:
            for number in sorted(scan_run_pages):
                if number not in page_by_number:
                    skipped.append({
                        "page": number, "source": "scan_run_fill", "reason": "page_missing",
                    })
                    continue
                run = next(
                    (
                        item for item in scan_runs
                        if int(item.get("start_page") or 0) <= number <= int(item.get("end_page") or 0)
                    ),
                    {},
                )
                candidates.append(self._target(
                    page_by_number[number], None, "full_page", "scan_run_fill", 1,
                    "confirmed_scan_run_page_fill",
                    {
                        "run_id": run.get("run_id") or "",
                        "run_status": run.get("status") or "",
                        "section": run.get("section") or "",
                        "run_confidence": run.get("confidence") or 0,
                    },
                    round_number,
                ))

        image_sources = "image_table" in allowed_sources
        coverage_source = "coverage" in allowed_sources
        for number, page in sorted(page_by_number.items(), key=lambda item: item[0] or 0):
            page_coverage = coverage_by_page.get(int(number))
            if page_coverage is None:
                continue
            if coverage_source and number in previous_full_page_numbers:
                skipped.append({
                    "page": number,
                    "source": "coverage",
                    "reason": "page_already_fully_ocr_attempted",
                })
                continue
            if coverage_source and page_coverage.status == "native_sufficient":
                skipped.append({"page": number, "source": "coverage",
                                "reason": "native_sufficient",
                                "skip_reason_code": "native_text_sufficient",
                                "reasons": ["native_sufficient"],
                                "confidence": 1.0})
                continue
            geometry = self.geometry_builder.build(page, page_coverage)
            classification = self.classifier.classify(page, page_coverage, geometry)
            classifications.append({"page": number, **classification})
            if not classification["requires_ocr"]:
                if coverage_source:
                    skipped.append({"page": number, "source": "coverage",
                                    "reason": classification["status"],
                                    "confidence": classification["confidence"],
                                    "reasons": classification["reasons"]})
                continue
            strategies = select_region_strategy(page, geometry, classification, self.policy)
            financial = any(
                token in _page_text(page)
                for token in TableAmountCandidateClassifier.FINANCIAL
            )
            priority = 2
            priority_band = "P2"
            if (
                page_coverage.status == "labels_without_amounts"
                and financial
                and number in candidate_pages
                and (geometry.table_regions or classification["status"] == "table_amount_gap")
            ):
                priority, priority_band = 0, "P0"
            elif (
                page_coverage.status == "labels_without_amounts"
                and financial
                and number in financial_nav_pages
            ):
                priority, priority_band = 1, "P1"
            if coverage_source:
                for strategy in strategies[:1]:
                    candidates.append(self._target(
                        page, strategy.get("bbox"), strategy["region_kind"], "coverage", priority,
                        ";".join(classification["reasons"]) or classification["status"],
                        {
                            "classification": classification["status"],
                            "classification_confidence": classification["confidence"],
                            "coverage_status": page_coverage.status,
                            "priority_band": priority_band,
                            "region_id": strategy.get("region_id", ""),
                            "region_reason": strategy["reason"],
                        }, round_number,
                    ))
            if image_sources:
                for image in page.get("image_regions") or []:
                    bbox = image.get("bbox") if isinstance(image, dict) else image
                    if not bbox:
                        continue
                    # A native-sufficient page keeps its text evidence; image
                    # OCR is only planned when classification also demands it.
                    candidates.append(self._target(
                        page, list(bbox), "image_table", "image_table", 3,
                        "large_image_table_candidate",
                        {"image_signature": (image or {}).get("signature", "") if isinstance(image, dict) else ""},
                        round_number,
                    ))

        if "table_candidate" in allowed_sources:
            for item in classifications:
                if item["page"] in candidate_pages and item["requires_ocr"]:
                    # Coverage already emitted these.  This source remains in
                    # the diagnostics and is deduplicated below.
                    continue

        deduped: list[OcrTarget] = []
        task_keys: dict[tuple[Any, ...], OcrTarget] = {}
        for target in candidates:
            page = page_by_number.get(target.page, {})
            key = target.dedupe_key(float(page.get("width") or 0), float(page.get("height") or 0))
            if key in previous_keys:
                skipped.append({
                    "page": target.page,
                    "source": target.source,
                    "reason": "already_attempted",
                    "target_id": target.target_id,
                })
                continue
            existing = task_keys.get(key)
            if existing is not None:
                existing.evidence.setdefault("merged_sources", [])
                if target.source not in existing.evidence["merged_sources"]:
                    existing.evidence["merged_sources"].append(target.source)
                continue
            task_keys[key] = target
            deduped.append(target)

        deduped.sort(key=lambda item: (item.priority, -item.estimated_cost, item.page, item.region_kind))
        return {
            "schema_version": 1,
            "round": round_number,
            "targets": deduped,
            "skipped": skipped,
            "classifications": classifications,
            "deduplicated": len(candidates) - len(deduped),
            "geometry_cache": self.geometry_builder.cache.stats(),
            "policy": {
                "plan_before_execute": bool((self.policy.get("ocr_planning") or {}).get("plan_before_execute", True)),
                "max_follow_up_rounds": int((self.policy.get("ocr_planning") or {}).get("max_follow_up_rounds", 2)),
            },
        }

    def plan_follow_up(self, pages: list[dict[str, Any]], coverage: Iterable[PageCoverage | dict[str, Any]],
                       previous_graph: dict[str, Any], *, round_number: int,
                       failed_target_ids: Iterable[str] = (),
                       failure_reasons: dict[str, str] | None = None) -> dict[str, Any]:
        max_rounds = int((self.policy.get("ocr_planning") or {}).get("max_follow_up_rounds", 2))
        if round_number > max_rounds:
            return {"schema_version": 1, "round": round_number, "targets": [],
                    "skipped": [{"reason": "max_follow_up_rounds_reached"}], "classifications": []}
        failed = set(failed_target_ids or [])
        failure_reasons = dict(failure_reasons or {})
        previous = [OcrTarget.from_dict(item) if isinstance(item, dict) else item
                    for item in previous_graph.get("targets") or []]
        page_by_number = {_page_number(page): page for page in pages}
        coverage_by_page = {}
        for item in coverage:
            value = item if isinstance(item, PageCoverage) else PageCoverage.from_dict(item)
            if value.page is not None:
                coverage_by_page[int(value.page)] = value
        targets: list[OcrTarget] = []
        skipped: list[dict[str, Any]] = []
        attempted_keys = {target.dedupe_key(float(page_by_number.get(target.page, {}).get("width") or 0),
                                             float(page_by_number.get(target.page, {}).get("height") or 0))
                          for target in previous}
        fallback_order = ["amount_columns", "table_body", "table_band", "full_page"]
        configured = (self.policy.get("region_strategy") or {}).get("fallback_chain") or fallback_order
        for target in previous:
            if target.required and target.target_id not in failed:
                continue
            page = page_by_number.get(target.page)
            if page is None:
                continue
            failure_reason = failure_reasons.get(target.target_id, "")
            if failure_reason == "fusion_not_accepted" and target.region_kind not in {
                "amount_columns", "table_header"
            }:
                skipped.append({
                    "target_id": target.target_id, "page": target.page,
                    "reason": "fusion_no_novel_amount_no_wider_retry",
                    "previous_region_kind": target.region_kind,
                })
                continue
            page_coverage = coverage_by_page.get(target.page)
            if page_coverage is None:
                continue
            geometry = self.geometry_builder.build(page, page_coverage)
            classification = self.classifier.classify(page, page_coverage, geometry)
            if not classification["requires_ocr"] and target.target_id not in failed:
                continue
            current_kind = target.region_kind
            if current_kind in configured:
                index = configured.index(current_kind)
            elif current_kind in {"image_table", "table_body"}:
                index = configured.index("table_body") if "table_body" in configured else 0
            else:
                index = 0
            next_kinds = configured[index + 1:] or ["full_page"]
            kind = next_kinds[0]
            strategy = self._fallback_strategy(page, geometry, classification, kind)
            candidate = self._target(
                page, strategy["bbox"], strategy["region_kind"], "follow_up", 2,
                f"follow_up_after:{target.region_kind}", {
                    "classification": classification["status"],
                    "previous_target_id": target.target_id,
                    "failure": "execute_or_fusion_failed",
                    "region_reason": strategy["reason"],
                }, round_number,
            )
            key = candidate.dedupe_key(float(page.get("width") or 0), float(page.get("height") or 0))
            if key in attempted_keys:
                skipped.append({"page": target.page, "reason": "would_repeat_region", "target_id": candidate.target_id})
                continue
            attempted_keys.add(key)
            targets.append(candidate)
        return {"schema_version": 1, "round": round_number, "targets": targets,
                "skipped": skipped, "classifications": []}

    def _fallback_strategy(self, page: dict[str, Any], geometry: PageGeometry,
                           classification: dict[str, Any], kind: str) -> dict[str, Any]:
        if kind == "amount_columns" and amount_columns_allowed(page, geometry, self.policy):
            columns = geometry.numeric_columns
            if columns:
                bbox = [min(item["bbox"][0] for item in columns), min(item["bbox"][1] for item in columns),
                        max(item["bbox"][2] for item in columns), max(item["bbox"][3] for item in columns)]
                return {"bbox": bbox, "region_kind": "amount_columns", "reason": "complete_headers_allow_amount_columns"}
        if kind == "table_body" and geometry.tokens:
            boxes = [word["bbox"] for word in geometry.tokens if word.get("bbox")]
            if boxes:
                return {"bbox": [min(float(box[0]) for box in boxes), min(float(box[1]) for box in boxes),
                                 max(float(box[2]) for box in boxes), max(float(box[3]) for box in boxes)],
                        "region_kind": "table_body", "reason": "table_body_fallback"}
        if kind == "table_band" and geometry.table_regions:
            region = geometry.table_regions[0]
            return {"bbox": list(region.get("bbox") or []), "region_kind": "table_band",
                    "reason": "table_band_fallback", "region_id": region.get("id", "")}
        return {"bbox": None, "region_kind": "full_page", "reason": "full_page_fallback"}

    @staticmethod
    def _infer_language(text: str) -> str:
        simplified = sum(text.count(char) for char in "资产负债现币损权益营综总额应证计单报预录国")
        traditional = sum(text.count(char) for char in "資產負債現幣損權益營綜總額應證計單報預錄國")
        if traditional > simplified:
            return "chi_tra+eng"
        if simplified > traditional:
            return "chi_sim+eng"
        return "chi_sim+chi_tra+eng"

    def _target(self, page: dict[str, Any], bbox: list[float] | None, region_kind: str,
                source: str, priority: int, reason: str, evidence: dict[str, Any],
                round_number: int) -> OcrTarget:
        width = float(page.get("width") or 0)
        height = float(page.get("height") or 0)
        normalized_bbox = _normalized_bbox(bbox, width, height)
        language = self.default_language or self._infer_language(_page_text(page))
        scale = self.default_scale
        psm = self.default_psm
        key = {
            "page": _page_number(page), "bbox": normalized_bbox,
            "region_kind": region_kind, "language": language,
            "resolution_scale": scale, "psm": psm,
        }
        target_id = "OCR-" + _sha(key)[:16]
        if bbox:
            pixels = max(1.0, float(bbox[2] - bbox[0]) * float(bbox[3] - bbox[1])) * scale * scale
        else:
            pixels = max(1.0, width * height) * scale * scale
        return OcrTarget(
            target_id=target_id, page=int(_page_number(page)), bbox=list(bbox) if bbox else None,
            region_kind=region_kind, source=source, priority=priority, reason=reason,
            evidence=evidence, estimated_cost=round(pixels, 2), language=language,
            resolution_scale=scale, psm=psm, round=round_number,
        )


class OcrBatchScheduler:
    def __init__(self, policy: dict[str, Any] | None = None):
        self.policy = (policy or load_extraction_policy()).get("ocr_batch") or {}

    def schedule(self, targets: Iterable[OcrTarget | dict[str, Any]],
                 *, profile: str | None = None) -> list[OcrBatch]:
        targets = [item if isinstance(item, OcrTarget) else OcrTarget.from_dict(item) for item in targets]
        profile_policy = dict((self.policy.get("profiles") or {}).get(profile) or {})
        effective = {**self.policy, **profile_policy}
        max_tasks = max(1, int(effective.get("max_tasks_per_batch", 8)))
        max_pixels = max(1.0, float(effective.get("max_pixels_per_batch", 12_000_000)))
        groups: dict[tuple[str, int, float], list[OcrTarget]] = {}
        for target in sorted(targets, key=lambda item: (item.priority, item.page, item.region_kind, item.target_id)):
            groups.setdefault((target.language, target.psm, round(target.resolution_scale, 2)), []).append(target)
        batches: list[OcrBatch] = []
        for (language, psm, scale), group in sorted(groups.items()):
            current: list[OcrTarget] = []
            pixels = 0.0
            for target in group:
                if current and (len(current) >= max_tasks or pixels + target.estimated_cost > max_pixels):
                    batches.append(self._batch(current, language, psm, scale, pixels))
                    current, pixels = [], 0.0
                current.append(target)
                pixels += target.estimated_cost
            if current:
                batches.append(self._batch(current, language, psm, scale, pixels))
        return batches

    def _batch(self, targets: list[OcrTarget], language: str, psm: int,
               scale: float, pixels: float) -> OcrBatch:
        target_ids = [target.target_id for target in targets]
        batch_id = "OCRB-" + _sha({"targets": target_ids})[:14]
        return OcrBatch(
            batch_id=batch_id, target_ids=target_ids,
            targets=[target.to_dict() for target in targets], language=language,
            psm=psm, resolution_scale=scale, estimated_pixels=round(pixels, 2),
        )


def plan_ocr_graph(pages: list[dict[str, Any]], coverage: Iterable[PageCoverage | dict[str, Any]],
                   *, navigation: dict[str, Any] | None = None,
                   candidate_regions: Iterable[dict[str, Any]] | None = None,
                   policy: dict[str, Any] | None = None,
                   round_number: int = 0,
                   previous_targets: Iterable[OcrTarget | dict[str, Any]] | None = None,
                   sources: Iterable[str] | None = None,
                   wave: str | None = None) -> dict[str, Any]:
    policy = policy or load_extraction_policy()
    planner = OcrTargetPlanner(policy)
    plan = planner.plan(
        pages, coverage, navigation=navigation, candidate_regions=candidate_regions,
        round_number=round_number, sources=sources, previous_targets=previous_targets,
    )
    batches = OcrBatchScheduler(policy).schedule(plan["targets"], profile=wave)
    plan["targets"] = [target.to_dict() for target in plan["targets"]]
    plan["batches"] = [batch.to_dict() for batch in batches]
    if wave:
        from audit_core.extraction.ocr_waves import annotate_graph
        plan = annotate_graph(plan, wave)
    plan["target_count"] = len(plan["targets"])
    plan["batch_count"] = len(batches)
    plan["estimated_pixels"] = round(sum(batch.estimated_pixels for batch in batches), 2)
    plan["deferred_count"] = sum(target.status == "deferred" for target in
                                 [OcrTarget.from_dict(item) for item in plan["targets"]])
    return plan


__all__ = [
    "OcrBatch", "OcrBatchScheduler", "OcrResult", "OcrTarget", "OcrTargetPlanner",
    "PageGeometry", "PageGeometryBuilder", "PageGeometryCache", "TableAmountCandidateClassifier",
    "amount_columns_allowed", "plan_ocr_graph", "select_region_strategy",
]
