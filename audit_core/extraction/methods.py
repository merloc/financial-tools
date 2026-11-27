"""Canonical page extraction method identifiers."""
from __future__ import annotations

PDF_TEXT = "pdf-text"
PDF_OCR = "ocr"
REGION_OCR = "region-ocr"
TARGET_OCR = "target-ocr"
PDF_TEXT_REGION_OCR = "pdf-text+region-ocr"
DOCX = "docx"
UNREADABLE = "unreadable"
OCR_FAILED = "ocr-failed"
OCR_UNAVAILABLE = "ocr-unavailable"

OCR_METHODS = frozenset({PDF_OCR, REGION_OCR, TARGET_OCR})
PDF_METHODS = frozenset({PDF_TEXT, PDF_TEXT_REGION_OCR, PDF_OCR, REGION_OCR, TARGET_OCR, UNREADABLE})
