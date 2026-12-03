"""Fusion of native text-layer labels and OCR numeric evidence."""
from __future__ import annotations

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
    result["source"] = source
    result["method"] = method
    return result


def _word_key(word: dict[str, Any]) -> tuple[Any, ...]:
    bbox = word.get("bbox")
    if bbox:
        return (
            str(word.get("text") or ""),
            tuple(round(float(item), 1) for item in bbox[:4]),
        )
    return (str(word.get("text") or ""), None)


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
    """Merge OCR numbers into native labels without replacing good labels."""
    policy = policy or load_extraction_policy()
    fusion_policy = policy.get("fusion") or {}
    ocr_policy = policy.get("ocr") or {}
    min_gain = int(ocr_policy.get("min_accept_numeric_gain", 2))
    min_confidence = float(ocr_policy.get("min_confidence", 0.45))
    preserve_native = bool(fusion_policy.get("preserve_native_labels", True))
    native_text = str(page.get("raw") or page.get("text") or "")
    native_words = [
        _copy_word(word, source="native", method=str(page.get("method") or "pdf-text"))
        for word in page.get("words") or []
        if isinstance(word, dict)
    ]
    normalized_ocr_words = [
        _copy_word(word, source="ocr", method=method)
        for word in ocr_words or []
        if isinstance(word, dict) and str(word.get("text") or "").strip()
    ]
    native_cjk = _cjk_count(native_words)
    native_values = _numeric_values(native_text) | _numeric_values_from_words(native_words)
    native_numeric = len(native_values)
    ocr_numeric = sum(_has_numeric_token(word) for word in normalized_ocr_words)
    ocr_values = _numeric_values_from_words(normalized_ocr_words)
    novel_values = ocr_values - native_values
    region_kind = str((request or {}).get("region_kind") or "")
    sparse_native = native_cjk < int((policy.get("numeric_coverage") or {}).get("min_cjk_characters", 20))
    use_all_ocr_words = sparse_native or not native_words or region_kind == "table_header"
    if preserve_native and not use_all_ocr_words:
        selected_ocr_words = [word for word in normalized_ocr_words if _has_numeric_token(word)]
    else:
        selected_ocr_words = normalized_ocr_words
    merged = list(native_words)
    seen = {_word_key(word) for word in merged}
    added = 0
    for word in selected_ocr_words:
        key = _word_key(word)
        if key in seen:
            continue
        seen.add(key)
        merged.append(word)
        added += 1
    accepted_gain = len(novel_values)
    header_evidence = region_kind == "table_header" and _header_token_count(normalized_ocr_words) >= 1
    accepted = bool(
        ocr_text
        and confidence >= min_confidence
        and (
            accepted_gain >= min_gain
            or (use_all_ocr_words and selected_ocr_words)
            or header_evidence
        )
    )
    diagnostic = {
        "before_amounts": native_numeric,
        "after_amounts": native_numeric + accepted_gain,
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
        "added_words": added,
        "preserved_native_labels": bool(preserve_native and native_cjk),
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
    if use_all_ocr_words:
        page.setdefault("original_text", page.get("text", ""))
        page.setdefault("original_raw", page.get("raw", ""))
        page["text"] = ocr_text
        page["raw"] = ocr_text
        page["blocks"] = []
    page["method"] = PDF_TEXT_OCR_FUSION if native_cjk else TARGET_OCR
    page["confidence"] = round(
        max(float(page.get("confidence") or 0), float(confidence or 0)), 3,
    )
    page["ocr_merge"] = diagnostic
    page["ocr_evidence"] = normalized_ocr_words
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
