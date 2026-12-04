"""Issuer-neutral page numeric coverage analysis."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from audit_core.config import load_config
from audit_core.extraction.amounts import amount_tokens


POLICY_PATH = Path(__file__).resolve().parents[2] / "config" / "extraction_policy.json"


def load_extraction_policy(path: str | Path | None = None) -> dict[str, Any]:
    if path:
        policy_path = Path(path)
        payload = json.loads(policy_path.read_text(encoding="utf-8"))
    else:
        payload = load_config("extraction_policy").payload
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ValueError("extraction_policy schema_version 必须为 1")
    return payload


@dataclass
class PageCoverage:
    page: int | None
    text_characters: int
    cjk_characters: int
    amount_tokens: int
    numeric_rows: int
    table_region_count: int
    image_area_ratio: float
    status: str
    reasons: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "text_characters": self.text_characters,
            "cjk_characters": self.cjk_characters,
            "amount_tokens": self.amount_tokens,
            "numeric_rows": self.numeric_rows,
            "table_region_count": self.table_region_count,
            "image_area_ratio": self.image_area_ratio,
            "status": self.status,
            "reasons": list(self.reasons),
            "evidence": dict(self.evidence),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PageCoverage":
        return cls(
            page=data.get("page"),
            text_characters=int(data.get("text_characters") or 0),
            cjk_characters=int(data.get("cjk_characters") or 0),
            amount_tokens=int(data.get("amount_tokens") or 0),
            numeric_rows=int(data.get("numeric_rows") or 0),
            table_region_count=int(data.get("table_region_count") or 0),
            image_area_ratio=float(data.get("image_area_ratio") or 0),
            status=str(data.get("status") or "sparse_text"),
            reasons=list(data.get("reasons") or []),
            evidence=dict(data.get("evidence") or {}),
        )


def _page_number(page: dict[str, Any]) -> int | None:
    return page.get("page", page.get("page_number"))


def _page_text(page: dict[str, Any]) -> str:
    return str(page.get("raw") or page.get("text") or "")


def _numeric_stats(text: str) -> tuple[int, int]:
    numeric_rows = 0
    numeric_tokens = 0
    for line in text.splitlines():
        compact = str(line or "").strip()
        if compact.startswith(("单位:", "單位:")):
            continue
        tokens = amount_tokens(compact)
        if tokens:
            numeric_rows += 1
            numeric_tokens += len(tokens)
    return numeric_tokens, numeric_rows


def _region_pages(regions: Iterable[dict[str, Any]]) -> set[int]:
    pages: set[int] = set()
    for region in regions or []:
        for number in region.get("pages") or []:
            if number is not None:
                pages.add(int(number))
    return pages


def analyze_page_coverage(
    page: dict[str, Any],
    *,
    table_region_count: int = 0,
    policy: dict[str, Any] | None = None,
) -> PageCoverage:
    policy = policy or load_extraction_policy()
    thresholds = policy.get("numeric_coverage") or {}
    text = _page_text(page)
    numeric_tokens, numeric_rows = _numeric_stats(text)
    merge = dict(page.get("ocr_merge") or {})
    if merge.get("accepted"):
        ocr_evidence = list(page.get("ocr_evidence") or [])
        if not ocr_evidence:
            ocr_evidence = list((page.get("ocr_alternative") or {}).get("words") or [])
        ocr_numeric = sum(
            len(amount_tokens(str(word.get("text") or "")))
            for word in ocr_evidence if isinstance(word, dict)
        )
        numeric_tokens = max(numeric_tokens, ocr_numeric)
        numeric_rows = max(numeric_rows, int(merge.get("added_words") or 0))
        cjk = max(
            sum(1 for char in text if "\u3400" <= char <= "\u9fff"),
            sum(
                1 for word in ocr_evidence if isinstance(word, dict)
                for char in str(word.get("text") or "") if "\u3400" <= char <= "\u9fff"
            ),
        )
    else:
        cjk = sum(1 for char in text if "\u3400" <= char <= "\u9fff")
    image_ratio = float(page.get("image_area_ratio") or 0.0)
    method = str(page.get("method") or "")
    reasons: list[str] = []
    if method == "unreadable":
        status = "unreadable"
        reasons.append("text_layer_unreadable")
    elif (
        image_ratio >= float(thresholds.get("image_area_ratio_trigger", 0.45))
        and (len("".join(text.split())) < 30 or cjk < 3)
    ):
        status = "image_dominated"
        reasons.append("image_area_dominated")
    elif len("".join(text.split())) < 30 or cjk < 3:
        status = "sparse_text"
        reasons.append("insufficient_text_layer")
    elif (
        numeric_tokens < int(thresholds.get("min_amount_tokens_for_native", 4))
        and cjk >= int(thresholds.get("min_cjk_characters", 20))
    ):
        status = "labels_without_amounts"
        reasons.append("labels_without_numeric_tokens")
    else:
        total_rows = max(1, len([line for line in text.splitlines() if line.strip()]))
        numeric_ratio = numeric_rows / total_rows
        if (
            table_region_count
            and numeric_ratio < float(thresholds.get("min_numeric_row_ratio", 0.15))
        ):
            status = "labels_without_amounts"
            reasons.append("numeric_row_ratio_low")
        else:
            status = "native_sufficient"
    return PageCoverage(
        page=_page_number(page),
        text_characters=len(text),
        cjk_characters=cjk,
        amount_tokens=numeric_tokens,
        numeric_rows=numeric_rows,
        table_region_count=table_region_count,
        image_area_ratio=round(image_ratio, 4),
        status=status,
        reasons=reasons,
        evidence={
            "method": method,
            "confidence": float(page.get("confidence") or 0),
            "has_visual_table": bool(page.get("visual_table_evidence") or page.get("visual_tables")),
            "ocr_merge": merge,
        },
    )


def analyze_document_coverage(
    pages: Iterable[dict[str, Any]],
    *,
    regions: Iterable[dict[str, Any]] | None = None,
    policy: dict[str, Any] | None = None,
) -> list[PageCoverage]:
    region_pages = _region_pages(regions or [])
    return [
        analyze_page_coverage(
            page,
            table_region_count=1 if _page_number(page) in region_pages else 0,
            policy=policy,
        )
        for page in pages
    ]


__all__ = [
    "PageCoverage",
    "analyze_document_coverage",
    "analyze_page_coverage",
    "load_extraction_policy",
]
