"""Amount and unit normalization without losing original disclosure text."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


AMOUNT_PATTERN = re.compile(r"(?<![\d.])(?:\(\s*-?[\d,]+(?:\.\d+)?\s*\)|-?[\d,]+(?:\.\d+)?|[－–—―-]|/|不适用|不適用)(?![\d.])")
UNIT_PATTERN = re.compile(r"(?:单位|單位)\s*[:：]?\s*([^\s，,；;（）()]{1,16})")
CURRENCY_PATTERN = re.compile(r"(人民币|人民幣|美元|港币|港幣|欧元|歐元|日元|英镑|英鎊)")
UNIT_FALLBACK_PATTERN = re.compile(r"(百万元|百萬港元|百万美元|千万元|千萬元|万元|萬港元|千元|元)")


def amount_tokens(text):
    return AMOUNT_PATTERN.findall(str(text or ""))


def parse_amount(raw):
    value = str(raw or "").strip().replace("，", "").replace(",", "")
    if value in ("", "/", "不适用", "不適用"):
        return None, "missing"
    if value in ("－", "–", "—", "―", "-"):
        return None, "dash"
    sign_source = "explicit"
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
        sign_source = "parentheses"
    try:
        return Decimal(value), sign_source
    except (InvalidOperation, ValueError):
        return None, "invalid"


def detect_currency_unit(text):
    text = str(text or "")
    unit_match = UNIT_PATTERN.search(text)
    unit = unit_match.group(1) if unit_match else ""
    if not unit:
        fallback = UNIT_FALLBACK_PATTERN.search(text)
        unit = fallback.group(1) if fallback else ""
    currency_match = CURRENCY_PATTERN.search(text)
    currency = currency_match.group(1) if currency_match else ""
    if not currency and ("人民币" in unit or "人民幣" in unit):
        currency = "人民币"
    if not currency and "美元" in unit:
        currency = "美元"
    for token in ("均为", "均為", "为人民币", "為人民幣", "人民币", "人民幣", "金额单位为", "金額單位為"):
        unit = unit.replace(token, "")
    unit = unit.strip()
    return currency, unit
