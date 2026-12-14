"""Fusion of native text-layer labels and OCR numeric evidence."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any, Callable, Iterable

import pymupdf as fitz

from audit_core.extraction.amounts import amount_tokens
from audit_core.extraction.coverage import load_extraction_policy
from audit_core.extraction import document as document_module
from audit_core.extraction.methods import PDF_TEXT_OCR_FUSION, TARGET_OCR


SOURCE_FIELDS = ("label_source", "amount_source", "page_method", "table_id", "bbox", "region_id")
BINDING_FIELDS = ("period", "scope", "currency", "unit", "concept")


def _record_value(record: Any, field: str) -> Any:
    evidence = getattr(record, "evidence", None)
    if evidence is None and isinstance(record, dict):
        evidence = record.get("evidence")
    if isinstance(evidence, dict) and field in evidence:
        return evidence.get(field)
    if isinstance(record, dict):
        return record.get(field)
    return getattr(record, field, None)


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def _binding_present(record: Any, field: str) -> bool:
    if field == "period":
        period = getattr(record, "period", None)
        if period is not None:
            return str(getattr(period, "kind", "unknown")) != "unknown"
        value = _record_value(record, "period")
        return isinstance(value, dict) and _is_present(value.get("year") or value.get("kind"))
    if field == "scope":
        value = _record_value(record, "scope")
        return _is_present(value) and str(value) != "unknown"
    if field == "concept":
        value = (
            getattr(record, "concept_id", None)
            if not isinstance(record, dict)
            else record.get("concept_id")
        )
        return _is_present(value) and str(value) != "unknown"
    value = _record_value(record, field)
    return _is_present(value)


def _completion_metric(records: list[Any], checker) -> dict[str, Any]:
    complete = sum(bool(checker(record)) for record in records)
    total = len(records)
    return {
        "complete": complete,
        "total": total,
        "rate": round(complete / total, 4) if total else 1.0,
    }


def summarize_evidence(
    records: Iterable[Any],
) -> dict[str, Any]:
    """Summarize source and semantic completeness without changing fact status."""
    values = list(records)
    return {
        "record_count": len(values),
        "source_completion": {
            field: _completion_metric(values, lambda item, key=field: _is_present(
                _record_value(item, key)
            ))
            for field in SOURCE_FIELDS
        },
        "binding_completion": {
            field: _completion_metric(values, lambda item, key=field: _binding_present(item, key))
            for field in BINDING_FIELDS
        },
    }


def summarize_pending_reasons(records: Iterable[Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        reasons = getattr(record, "reasons", None)
        if reasons is None and isinstance(record, dict):
            reasons = record.get("reasons")
        for reason in reasons or []:
            key = str(reason or "")
            if key:
                counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def _copy_word(word: dict[str, Any], *, source: str, method: str) -> dict[str, Any]:
    result = dict(word)
    # Keep the provenance of words already attached by an earlier OCR pass.
    # Treat only missing provenance as native so repeated region calls do not
    # relabel previously fused OCR tokens as native text.
    existing_source = str(result.get("source") or "").strip()
    result["source"] = existing_source or source
    result["method"] = str(result.get("method") or method)
    return result


def _word_key(word: dict[str, Any]) -> tuple[Any, ...]:
    bbox = word.get("bbox")
    if bbox:
        return (
            str(word.get("text") or ""),
            tuple(round(float(item), 1) for item in bbox[:4]),
        )
    return (str(word.get("text") or ""), None)


def _normalized_word_text(word: dict[str, Any]) -> str:
    text = unicodedata.normalize("NFKC", str(word.get("text") or ""))
    return re.sub(r"\s+", "", text).strip()


def _word_bbox(word: dict[str, Any]) -> tuple[float, float, float, float] | None:
    bbox = word.get("bbox")
    if not bbox:
        return None
    try:
        values = tuple(float(item) for item in bbox[:4])
    except (TypeError, ValueError):
        return None
    if len(values) != 4 or values[2] <= values[0] or values[3] <= values[1]:
        return None
    return values


def _bbox_overlap_ratio(left: dict[str, Any], right: dict[str, Any]) -> float:
    """Return intersection over the smaller box for same-line duplicates."""
    left_box = _word_bbox(left)
    right_box = _word_bbox(right)
    if left_box is None or right_box is None:
        return 0.0
    x0 = max(left_box[0], right_box[0])
    y0 = max(left_box[1], right_box[1])
    x1 = min(left_box[2], right_box[2])
    y1 = min(left_box[3], right_box[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    intersection = (x1 - x0) * (y1 - y0)
    left_area = (left_box[2] - left_box[0]) * (left_box[3] - left_box[1])
    right_area = (right_box[2] - right_box[0]) * (right_box[3] - right_box[1])
    return intersection / max(1.0, min(left_area, right_area))


def _same_line_word(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_box = _word_bbox(left)
    right_box = _word_bbox(right)
    if left_box is None or right_box is None:
        return False
    left_height = left_box[3] - left_box[1]
    right_height = right_box[3] - right_box[1]
    tolerance = max(2.0, min(left_height, right_height) * 0.6)
    left_center = (left_box[1] + left_box[3]) / 2
    right_center = (right_box[1] + right_box[3]) / 2
    return abs(left_center - right_center) <= tolerance


def _duplicate_word(candidate: dict[str, Any], existing: dict[str, Any]) -> bool:
    """Match repeated OCR/native labels without merging unrelated prose."""
    candidate_text = _normalized_word_text(candidate)
    existing_text = _normalized_word_text(existing)
    if not candidate_text or not existing_text:
        return False
    if candidate_text == existing_text:
        if _word_bbox(candidate) is None or _word_bbox(existing) is None:
            # Without geometry, equal text may be two legitimate occurrences.
            return False
        return _bbox_overlap_ratio(candidate, existing) >= 0.35
    shorter, longer = sorted((candidate_text, existing_text), key=len)
    if len(shorter) < 2 or shorter not in longer:
        return False
    # OCR commonly splits a native label into two words (or combines two
    # native words). Suppress that duplicate only when the boxes overlap on
    # the same visual row; this preserves genuinely separate labels.
    return _same_line_word(candidate, existing) and _bbox_overlap_ratio(candidate, existing) >= 0.5


def _raw_line_key(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", "", text).strip()


def _append_unique_ocr_raw_lines(raw: object, ocr_text: object) -> tuple[str, int]:
    """Append only OCR lines not already represented in the native raw text."""
    base = str(raw or "").rstrip()
    seen = {
        _raw_line_key(line) for line in base.splitlines() if _raw_line_key(line)
    }
    additions = []
    for line in str(ocr_text or "").splitlines():
        compact = _raw_line_key(line)
        if not compact or compact in seen:
            continue
        seen.add(compact)
        additions.append(line.strip())
    if not additions:
        return base, 0
    return "\n".join([base, *additions] if base else additions), len(additions)


def _has_numeric_token(word: dict[str, Any]) -> bool:
    text = str(word.get("text") or "")
    return bool(amount_tokens(text))


def _numeric_values(value: Any) -> set[str]:
    return {
        str(token).replace(",", "").strip()
        for token in amount_tokens(str(value or ""))
        if str(token).strip()
    }


def _numeric_values_from_words(words: Iterable[dict[str, Any]]) -> set[str]:
    return {
        value
        for word in words
        for value in _numeric_values(word.get("text"))
    }


def _header_token_count(words: Iterable[dict[str, Any]]) -> int:
    markers = ("期末", "期初", "本期", "上期", "本年", "上年", "年度", "年末", "年初", "余额", "餘額")
    return sum(
        1 for word in words for marker in markers
        if marker in str(word.get("text") or "")
    )


def _cjk_count(words: Iterable[dict[str, Any]]) -> int:
    return sum(
        1
        for word in words
        for char in str(word.get("text") or "")
        if "\u3400" <= char <= "\u9fff"
    )


def fuse_page_evidence(
    page: dict[str, Any],
    *,
    ocr_text: str,
    confidence: float,
    method: str,
    ocr_words: list[dict[str, Any]],
    policy: dict[str, Any] | None = None,
    request: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge OCR evidence into native labels without duplicating either source."""
    policy = policy or load_extraction_policy()
    fusion_policy = policy.get("fusion") or {}
    ocr_policy = policy.get("ocr") or {}
    min_gain = int(ocr_policy.get("min_accept_numeric_gain", 2))
    min_confidence = float(ocr_policy.get("min_confidence", 0.45))
    preserve_native = bool(fusion_policy.get("preserve_native_labels", True))
    current_words = [
        _copy_word(word, source="native", method=str(page.get("method") or "pdf-text"))
        for word in page.get("words") or []
        if isinstance(word, dict)
    ]
    native_words = [word for word in current_words if str(word.get("source") or "") != "ocr"]
    prior_ocr_words = [word for word in current_words if str(word.get("source") or "") == "ocr"]
    normalized_ocr_words = [
        _copy_word(word, source="ocr", method=method)
        for word in ocr_words or []
        if isinstance(word, dict) and str(word.get("text") or "").strip()
    ]
    native_text = str(
        page.get("original_raw") or page.get("original_text")
        or page.get("raw") or page.get("text") or ""
    )
    native_cjk = _cjk_count(native_words)
    native_values = _numeric_values(native_text) | _numeric_values_from_words(native_words)
    known_values = native_values | _numeric_values_from_words(prior_ocr_words)
    native_numeric = len(native_values)
    ocr_numeric = sum(_has_numeric_token(word) for word in normalized_ocr_words)
    ocr_values = _numeric_values_from_words(normalized_ocr_words)
    region_kind = str((request or {}).get("region_kind") or "")
    sparse_native = native_cjk < int((policy.get("numeric_coverage") or {}).get("min_cjk_characters", 20))
    use_all_ocr_words = sparse_native or not native_words or region_kind == "table_header"
    if preserve_native and not use_all_ocr_words:
        selected_ocr_words = [word for word in normalized_ocr_words if _has_numeric_token(word)]
    else:
        selected_ocr_words = normalized_ocr_words

    merged = list(current_words)
    added_words: list[dict[str, Any]] = []
    for word in selected_ocr_words:
        if any(_duplicate_word(word, existing) for existing in merged):
            continue
        merged.append(word)
        added_words.append(word)
    added_values = _numeric_values_from_words(added_words) - known_values
    accepted_gain = len(added_values)
    header_evidence = region_kind == "table_header" and _header_token_count(normalized_ocr_words) >= 1
    accepted = bool(
        ocr_text
        and confidence >= min_confidence
        and (
            accepted_gain >= min_gain
            or (use_all_ocr_words and bool(added_words))
            or header_evidence
        )
    )
    diagnostic = {
        "before_amounts": native_numeric,
        "after_amounts": len(known_values | added_values),
        "native_label_tokens": native_cjk,
        "ocr_numeric_tokens": ocr_numeric,
        "novel_numeric_tokens": accepted_gain,
        "accepted_numeric_tokens": accepted_gain,
        "header_evidence": header_evidence,
        "label_source": "pdf-text" if native_cjk else "ocr",
        "numeric_source": "ocr",
        "conflicts": list(page.get("ocr_conflicts") or []),
        "accepted": accepted,
        "confidence": round(float(confidence or 0), 3),
        "method": method,
        "added_words": len(added_words),
        "duplicate_words": len(selected_ocr_words) - len(added_words),
        "preserved_native_labels": bool(preserve_native and native_cjk),
        "raw_evidence_lines_added": 0,
        "request": dict(request or {}),
    }
    page["ocr_alternative"] = {
        "text": ocr_text,
        "confidence": round(float(confidence or 0), 3),
        "method": method,
        "words": normalized_ocr_words,
    }
    if not accepted:
        return diagnostic

    page["token_sources"] = {
        "labels": "pdf-text" if native_cjk else "ocr",
        "numbers": "ocr",
    }
    page["words"] = sorted(
        merged, key=lambda word: (
            float((word.get("bbox") or [0, 0, 0, 0])[1]),
            float((word.get("bbox") or [0, 0, 0, 0])[0]),
        ),
    )
    full_page_request = not request or not (request.get("bbox") or request.get("region"))
    if use_all_ocr_words and full_page_request:
        page.setdefault("original_text", page.get("text", ""))
        page.setdefault("original_raw", page.get("raw", ""))
        page["text"] = ocr_text
        page["raw"] = ocr_text
        page["blocks"] = []
    elif region_kind in {"table_body", "table_band"}:
        # A regional OCR pass may contain numeric cells missing from the
        # native raw stream. Keep the native page text untouched and append
        # only novel evidence lines to raw for the downstream table parser.
        merged_raw, added_raw_lines = _append_unique_ocr_raw_lines(
            page.get("raw"), ocr_text,
        )
        if added_raw_lines:
            page.setdefault("original_raw", page.get("raw", ""))
            page["raw"] = merged_raw
            diagnostic["raw_evidence_lines_added"] = added_raw_lines
    page["method"] = PDF_TEXT_OCR_FUSION if native_cjk else TARGET_OCR
    page["confidence"] = round(
        max(float(page.get("confidence") or 0), float(confidence or 0)), 3,
    )
    evidence = list(page.get("ocr_evidence") or [])
    for word in normalized_ocr_words:
        if not any(_duplicate_word(word, existing) for existing in evidence):
            evidence.append(word)
    page["ocr_merge"] = diagnostic
    page["ocr_evidence"] = evidence
    return diagnostic


def execute_ocr_requests(
    path: str | Path,
    pages: list[dict[str, Any]],
    plan: dict[str, Any],
    *,
    ocr_page: Callable[[int], tuple[str, float, str, list[dict[str, Any]]]] | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute planned requests and attach fused evidence to page dictionaries."""
    policy = policy or load_extraction_policy()
    page_by_number = {
        page.get("page", page.get("page_number")): page
        for page in pages
        if page.get("page", page.get("page_number")) is not None
    }
    executed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    document = None
    try:
        if Path(path).suffix.lower() == ".pdf":
            try:
                document = fitz.open(path)
            except Exception as exc:
                document = None
                plan["open_error"] = str(exc)
        for request in plan.get("requests") or []:
            number = int(request["page"])
            page = page_by_number.get(number)
            if page is None:
                failed.append({**request, "reason": "page_missing"})
                continue
            try:
                if ocr_page is not None:
                    text, confidence, method, words = ocr_page(number)
                elif document is not None:
                    clip = fitz.Rect(request["region"]) if request.get("region") else None
                    text, confidence, method, words = document_module._ocr_page(
                        document[number - 1], hint=str(page.get("raw") or page.get("text") or ""),
                        clip=clip,
                    )
                else:
                    failed.append({**request, "reason": "ocr_executor_unavailable"})
                    continue
            except Exception as exc:
                failed.append({**request, "reason": f"ocr_executor_error:{exc}"})
                continue
            if not text:
                failed.append({**request, "reason": f"ocr_empty:{method}"})
                continue
            diagnostic = fuse_page_evidence(
                page,
                ocr_text=text,
                confidence=float(confidence or 0),
                method=str(method or "ocr"),
                ocr_words=list(words or []),
                policy=policy,
                request=request,
            )
            entry = {
                **request,
                "diagnostic": diagnostic,
            }
            if diagnostic["accepted"]:
                executed.append(entry)
            else:
                failed.append({**entry, "reason": "fusion_not_accepted"})
    finally:
        if document is not None:
            document.close()
    plan["executed"] = executed
    plan["failed"] = failed
    return plan


__all__ = [
    "BINDING_FIELDS",
    "SOURCE_FIELDS",
    "execute_ocr_requests",
    "fuse_page_evidence",
    "summarize_evidence",
    "summarize_pending_reasons",
]
