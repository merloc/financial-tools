"""Amount and unit normalization without losing original disclosure text."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


AMOUNT_PATTERN = re.compile(r"(?<![\d.])(?:\(\s*-?[\d,]+(?:\.\d+)?\s*\)|-?[\d,]+(?:\.\d+)?|[－–—―-]|/|不适用|不適用)(?![\d.])")
UNIT_PATTERN = re.compile(r"(?:单位|單位)\s*[:：]?\s*([^\s，,；;（）()]{1,16})")
CURRENCY_PATTERN = re.compile(
    r"(人民币|人民幣|美元|港币|港幣|港元|欧元|歐元|日元|英镑|英鎊|"
    r"\bRMB\b|\bCNY\b|\bUSD\b|\bHKD\b)",
    re.IGNORECASE,
)
UNIT_FALLBACK_PATTERN = re.compile(r"(百万元|百萬港元|百万美元|千万元|千萬元|万元|萬港元|千元|元)")
ENGLISH_SCALE_PATTERN = re.compile(
    r"\b(RMB|CNY|USD|HKD)\s*[’']?\s*(000|'000|thousand|million|mn|m)\b",
    re.IGNORECASE,
)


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
    scale_match = ENGLISH_SCALE_PATTERN.search(text)
    if scale_match:
        scale = scale_match.group(2).lower()
        suffix = "万元" if scale in {"000", "'000", "thousand"} else (
            "百万元" if scale in {"million", "mn", "m"} else ""
        )
        code = scale_match.group(1).upper()
        if code in {"RMB", "CNY"}:
            unit = ("千元" if suffix == "万元" else suffix) or unit
        elif code == "USD":
            unit = ("千美元" if suffix == "万元" else "百万美元") if suffix else unit
        elif code == "HKD":
            unit = ("千港元" if suffix == "万元" else "百萬港元") if suffix else unit
    currency_match = CURRENCY_PATTERN.search(text)
    currency = currency_match.group(1) if currency_match else ""
    currency = {
        "RMB": "人民币", "CNY": "人民币", "USD": "美元", "HKD": "港元",
        "人民币": "人民币", "人民幣": "人民币",
        "美元": "美元", "港币": "港元", "港幣": "港元", "港元": "港元",
    }.get(currency.upper() if currency.isascii() else currency, currency)
    if not currency and ("人民币" in unit or "人民幣" in unit):
        currency = "人民币"
    if not currency and "美元" in unit:
        currency = "美元"
    if not currency and "港元" in unit:
        currency = "港元"
    for token in ("均为", "均為", "为人民币", "為人民幣", "人民币", "人民幣", "金额单位为", "金額單位為"):
        unit = unit.replace(token, "")
    unit = unit.strip()
    return currency, unit
