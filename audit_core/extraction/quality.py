"""Page and candidate quality checks based on both extracted and visible content."""
from __future__ import annotations

import re

from .amounts import amount_tokens
from .methods import OCR_FAILED, OCR_UNAVAILABLE, UNREADABLE


def assess_candidate(candidate, page):
    text = candidate.raw_text
    numbers = sum(len(amount_tokens(line)) for line in text.splitlines()
                  if not re.fullmatch(r"\s*20\d{2}\s*年?(?:度|末|初)?\s*", line)
                  and not re.search(r"(?:单位|單位)\s*[:：]", line))
    labels = sum(bool(re.search(r"[\u3400-\u9fffA-Za-z]", line)) for line in text.splitlines())
    visual = page.get("visual_tables", [])
    issues = []
    if page.get("method") in (UNREADABLE, OCR_FAILED, OCR_UNAVAILABLE):
        issues.append("text_layer_suspect")
    if text.count("\ufffd") > max(3, len(text) // 20):
        issues.append("text_layer_suspect")
    if (visual or "statement_title" in candidate.signals) and labels >= 4 and numbers == 0:
        issues.append("possible_missing_numbers")
    if visual and len(text.strip()) < 20:
        issues.append("visual_content_without_text")
    if page.get("ocr_conflicts"):
        issues.append("source_conflict")
    candidate.issues = list(dict.fromkeys(issues))
    candidate.quality = {"numeric_tokens": numbers, "label_lines": labels,
                         "visual_grids": len(visual), "issues": candidate.issues,
                         "status": "reading_defect" if issues else "candidate_found"}
    if issues:
        candidate.status = "reading_defect"
    return candidate
