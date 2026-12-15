"""Canonical parsing of parent and child financial-note references."""
from __future__ import annotations

import re


_CHINESE_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}
_EXPLICIT_REFERENCE = re.compile(r"(?:附注|附註|注|註|Notes?)", re.IGNORECASE)
_INLINE_NOTE_TEXT = re.compile(
    r"^\s*(?:附注|附註|注|註)\s*[（(]?\s*"
    r"[一二三四五六七八九十\d]{1,3}\s*[）)]?\s*[:：]"
)
_NON_REFERENCE_AMOUNT_TEXT = re.compile(
    r"(?:HK\$|RMB|CNY|USD|HKD|人民币|人民幣|港元|港币|港幣|美元|"
    r"\b(?:amounted|amounting|reached|total(?:led)?|income|was|were)\b|"
    r"\d{4}\s*年|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}\.\d{3}\b)",
    re.IGNORECASE,
)


def _chinese_number(text: str) -> int | None:
    value = str(text or "")
    if not value:
        return None
    if value.isdigit():
        return int(value)
    if "十" in value:
        left, _, right = value.partition("十")
        tens = _CHINESE_DIGITS.get(left, 1) if left else 1
        ones = _CHINESE_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    return _CHINESE_DIGITS.get(value)


def _reference_part(value: str) -> str:
    text = str(value or "").strip()
    numeric = _chinese_number(text)
    if numeric is not None:
        return str(numeric)
    return text.lower() if text.isascii() else text


def parse_reference(value: object) -> tuple[str, str]:
    """Return ``(parent, child)`` from values such as ``附注十(1)``."""
    text = re.sub(r"\s+", "", str(value or ""))
    if not text:
        return "", ""
    match = re.search(
        r"(?:附注|附註|注|註|Notes?)\s*([一二三四五六七八九十\d]{1,3})"
        r"(?:[（(]([一二三四五六七八九十\dA-Za-z]{1,4})[）)])?",
        text,
        re.IGNORECASE,
    )
    if match is None:
        match = re.fullmatch(
            r"([一二三四五六七八九十\d]{1,3})"
            r"(?:[（(]([一二三四五六七八九十\dA-Za-z]{1,4})[）)])?",
            text,
        )
    if not match:
        return "", ""
    parent = _chinese_number(match.group(1))
    child = _reference_part(match.group(2)) if match.group(2) else ""
    return (
        str(parent) if parent is not None else "",
        child,
    )


def combine_reference(parent: object, child: object = "") -> str:
    parent_number, parent_child = parse_reference(parent)
    if parent_child:
        return f"{parent_number}({parent_child})"
    child_number, _ = parse_reference(child)
    if parent_number and child_number:
        return f"{parent_number}({child_number})"
    return parent_number or child_number


def identity_label(value: object) -> str:
    """Strip presentation-only leading markers before semantic comparison."""

    text = str(value or "").strip()
    text = re.sub(
        r"^(?:[一二三四五六七八九十百]+|\d{1,3})[、.．]\s*",
        "",
        text,
    )
    text = re.sub(r"^[-–—•·]\s*", "", text)
    return re.sub(
        r"^(?:减|加|其中|包括)\s*[:：]\s*",
        "",
        text,
    ).strip()


def parse_references(value: object) -> list[tuple[str, str]]:
    """Parse slash/comma separated references, including ``8/56(1)``."""

    text = str(value or "").strip()
    if not text:
        return []
    # A Chinese enumeration comma between a chapter and child number
    # ("附注十、2") is a parent/child separator, not a composite-reference
    # separator.  Composite cells in annual reports use slash or comma forms.
    parts = re.split(r"[/,，;；]+", text)
    result = []
    for part in parts:
        parent, child = parse_reference(part)
        if parent:
            result.append((parent, child))
    return list(dict.fromkeys(result))


def leading_reference(value: object) -> tuple[str, str]:
    """Parse a leading chapter marker such as ``十、合并财务报表项目附注``."""
    text = re.sub(r"\s+", "", str(value or ""))
    match = re.match(
        r"^([一二三四五六七八九十\d]{1,3})[、.．]"
        r"(.+?)(?:[（(]续[）)])?$",
        text,
    )
    if not match:
        return "", ""
    number = _chinese_number(match.group(1))
    return (str(number) if number is not None else "", match.group(2).strip())


def has_explicit_reference_marker(value: object) -> bool:
    return bool(_EXPLICIT_REFERENCE.search(str(value or "")))


def looks_like_inline_note_text(value: object) -> bool:
    """Return whether text is explanatory body copy starting with a note marker."""
    return bool(_INLINE_NOTE_TEXT.match(str(value or "")))


def looks_like_non_reference_amount_text(value: object) -> bool:
    return bool(_NON_REFERENCE_AMOUNT_TEXT.search(str(value or "")))


__all__ = [
    "combine_reference",
    "has_explicit_reference_marker",
    "identity_label",
    "leading_reference",
    "looks_like_inline_note_text",
    "looks_like_non_reference_amount_text",
    "parse_reference",
]
