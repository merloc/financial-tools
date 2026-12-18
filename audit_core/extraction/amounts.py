"""Amount and unit normalization without losing original disclosure text."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


AMOUNT_PATTERN = re.compile(r"(?<![\d.])(?:\(\s*-?[\d,]+(?:\.\d+)?\s*\)|-?[\d,]+(?:\.\d+)?|[－–—―-]|/|不适用|不適用)(?![\d.])")
UNIT_PATTERN = re.compile(
    r"(?:单位|單位)\s*(?:均)?(?:为|為|是)?\s*[:：]?\s*"
    r"((?:人民币|人民幣|RMB|CNY|美元|USD|港元|港币|港幣|HKD)?\s*"
    r"(?:百万元|百萬元|千万元|千萬元|万元|萬元|亿元|億元|千元|元|"
    r"百万美元|百萬美元|千美元|百万港元|百萬港元|千港元|"
    r"million|thousand|[’']?000))",
    re.IGNORECASE,
)
UNIT_DECLARATION_PATTERN = re.compile(
    r"(?:以|按|采用|採用)\s*"
    r"((?:人民币|人民幣|RMB|CNY|美元|USD|港元|港币|港幣|HKD)\s*"
    r"(?:百万元|百萬元|千万元|千萬元|万元|萬元|亿元|億元|千元|元|"
    r"百万美元|百萬美元|千美元|百万港元|百萬港元|千港元))"
    r"\s*(?:为|為|是)?\s*(?:单位|單位|列示|列報|呈列|表示)?",
    re.IGNORECASE,
)
CURRENCY_PATTERN = re.compile(
    r"(人民币|人民幣|美元|港币|港幣|港元|欧元|歐元|日元|英镑|英鎊|"
    r"\bRMB\b|\bCNY\b|\bUSD\b|\bHKD\b)",
    re.IGNORECASE,
)
UNIT_FALLBACK_PATTERN = re.compile(
    r"(百万元|百萬元|千万元|千萬元|万元|萬元|亿元|億元|"
    r"百万美元|百萬美元|千美元|百万港元|百萬港元|千港元|"
    r"人民币\s*千元|人民幣\s*千元|人民币\s*百万元|人民幣\s*百萬元|"
    r"人民币\s*元|人民幣\s*元)"
)
ENGLISH_SCALE_PATTERN = re.compile(
    r"\b(RMB|CNY|USD|HKD)\s*[’']?\s*(000|'000|thousand|million|mn|m)\b",
    re.IGNORECASE,
)
ENGLISH_IN_UNIT_PATTERN = re.compile(
    r"\bin\s+(RMB|CNY|USD|HKD)\s+(thousands?|millions?)\b",
    re.IGNORECASE,
)
_NARRATIVE_NUMBER = r"(?:\(\s*-?\d[\d,]*(?:\.\d+)?\s*\)|-?\d[\d,]*(?:\.\d+)?)"
_NARRATIVE_UNIT = (
    r"(?:百万元|百萬元|千万元|千萬元|万元|萬元|亿元|億元|"
    r"百万美元|百萬美元|千美元|百万港元|百萬港元|千港元|"
    r"千元|元|million|thousand)"
)
_NARRATIVE_CURRENCY = (
    r"(?:人民币|人民幣|RMB|CNY|美元|USD|港元|港币|港幣|HKD)"
)
NARRATIVE_CURRENCY_AMOUNT_PATTERN = re.compile(
    rf"(?<![\d.,])(?P<currency>{_NARRATIVE_CURRENCY})\s*"
    rf"(?P<number>{_NARRATIVE_NUMBER})\s*"
    rf"(?P<unit>{_NARRATIVE_UNIT})(?![\dA-Za-z])(?!\.\d)",
    re.IGNORECASE,
)
NARRATIVE_AMOUNT_UNIT_CURRENCY_PATTERN = re.compile(
    rf"(?<![\d.,])(?P<number>{_NARRATIVE_NUMBER})\s*"
    rf"(?P<unit>{_NARRATIVE_UNIT})\s*"
    rf"(?P<currency>{_NARRATIVE_CURRENCY})(?![\dA-Za-z])(?!\.\d)",
    re.IGNORECASE,
)
NARRATIVE_NUMBER_UNIT_PATTERN = re.compile(
    rf"(?<![\d.,])(?P<number>{_NARRATIVE_NUMBER})\s*"
    rf"(?P<unit>{_NARRATIVE_UNIT})(?![\dA-Za-z])(?!\.\d)",
    re.IGNORECASE,
)

_CURRENCY_ALIASES = {
    "RMB": "人民币", "CNY": "人民币", "人民币": "人民币", "人民幣": "人民币",
    "USD": "美元", "美元": "美元",
    "HKD": "港元", "港币": "港元", "港幣": "港元", "港元": "港元",
    "EUR": "欧元", "欧元": "欧元", "歐元": "欧元",
    "GBP": "英镑", "英镑": "英镑", "英鎊": "英镑",
}
_UNIT_ALIASES = {
    "元": "元", "人民币元": "元", "人民幣元": "元", "RMB元": "元", "CNY元": "元",
    "千元": "千元", "人民币千元": "千元", "人民幣千元": "千元",
    "RMB千元": "千元", "CNY千元": "千元",
    "万元": "万元", "萬元": "万元", "人民币万元": "万元", "人民幣萬元": "万元",
    "百万元": "百万元", "百萬元": "百万元",
    "人民币百万元": "百万元", "人民幣百萬元": "百万元",
    "RMB百万元": "百万元", "CNY百万元": "百万元",
    "千万元": "千万元", "千萬元": "千万元",
    "亿元": "亿元", "億元": "亿元",
    "千美元": "千美元", "百万美元": "百万美元", "百萬美元": "百万美元",
    "千港元": "千港元", "百万港元": "百万港元", "百萬港元": "百万港元",
    "百万港币": "百万港元", "百萬港幣": "百万港元",
}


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


def _narrative_unit(unit, currency):
    compact = re.sub(r"\s+", "", str(unit or "")).casefold()
    if compact in {"million", "mn", "m"}:
        return {
            "人民币": "百万元",
            "美元": "百万美元",
            "港元": "百万港元",
        }.get(currency, "")
    if compact in {"thousand", "000", "'000"}:
        return {
            "人民币": "千元",
            "美元": "千美元",
            "港元": "千港元",
        }.get(currency, "")
    return _compact_unit(compact)


def narrative_amounts(text):
    """Return explicit currency-number-unit expressions in prose.

    The parser deliberately ignores bare numbers and unitless statements.
    Callers still need to establish a unique reporting period and subject
    before turning an expression into a fact.
    """

    text = str(text or "")
    found = []
    for pattern in (
        NARRATIVE_CURRENCY_AMOUNT_PATTERN,
        NARRATIVE_AMOUNT_UNIT_CURRENCY_PATTERN,
        NARRATIVE_NUMBER_UNIT_PATTERN,
    ):
        for match in pattern.finditer(text):
            value, _kind = parse_amount(match.group("number"))
            currency = _canonical_currency(
                match.groupdict().get("currency") or ""
            )
            unit = _narrative_unit(match.group("unit"), currency)
            if value is None or not unit:
                continue
            found.append({
                "raw": match.group(0).strip(),
                "number": match.group("number").strip(),
                "value": value,
                "currency": currency,
                "unit": unit,
                "start": match.start(),
                "end": match.end(),
            })
    found.sort(key=lambda item: (item["start"], -(item["end"] - item["start"])))
    unique = []
    last_end = -1
    for item in found:
        if item["start"] < last_end:
            continue
        unique.append(item)
        last_end = item["end"]
    return unique


def _compact_unit(value):
    text = re.sub(r"[\s\u1160\uffa0\ufff0\u200b]+", "", str(value or ""))
    return _UNIT_ALIASES.get(text, text)


def _canonical_currency(value):
    text = str(value or "").strip()
    if not text:
        return ""
    return _CURRENCY_ALIASES.get(text.upper() if text.isascii() else text, text)


def _explicit_unit_matches(text):
    matches = []
    for pattern in (UNIT_PATTERN, UNIT_DECLARATION_PATTERN):
        for match in pattern.finditer(text):
            unit = _compact_unit(match.group(1))
            currency = _canonical_currency(match.group(1).replace(unit, ""))
            if unit and unit not in {item[1] for item in matches}:
                matches.append((currency, unit))
    for pattern in (ENGLISH_SCALE_PATTERN, ENGLISH_IN_UNIT_PATTERN):
        for match in pattern.finditer(text):
            code = match.group(1).upper()
            scale = match.group(2).lower()
            if scale in {"000", "'000", "thousand", "thousands"}:
                unit = {
                    "RMB": "千元", "CNY": "千元",
                    "USD": "千美元", "HKD": "千港元",
                }[code]
            else:
                unit = {
                    "RMB": "百万元", "CNY": "百万元",
                    "USD": "百万美元", "HKD": "百万港元",
                }[code]
            currency = _canonical_currency(code)
            if unit not in {item[1] for item in matches}:
                matches.append((currency, unit))
    return matches


def detect_currency_unit(text):
    text = str(text or "")
    explicit = _explicit_unit_matches(text)
    matched_currency, unit = explicit[0] if explicit else ("", "")
    if not unit:
        fallback = UNIT_FALLBACK_PATTERN.search(text)
        if fallback:
            candidate = _compact_unit(fallback.group(1))
            # A bare "元" inside prose is not a unit declaration.  Keep the
            # fallback only for an explicit currency-qualified token or short
            # headers such as "人民币元".
            if candidate != "元" or re.search(r"(?:人民币|人民幣|RMB|CNY)\s*元", text, re.I):
                unit = candidate
    currency_match = CURRENCY_PATTERN.search(text)
    currency = _canonical_currency(
        currency_match.group(1) if currency_match else matched_currency
    )
    if not currency and ("人民币" in unit or "人民幣" in unit):
        currency = "人民币"
    if not currency and "美元" in unit:
        currency = "美元"
    if not currency and "港元" in unit:
        currency = "港元"
    return currency, unit
