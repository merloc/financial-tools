"""Canonical parsing of parent and child financial-note references."""
from __future__ import annotations

import re


_CHINESE_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}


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


def parse_reference(value: object) -> tuple[str, str]:
    """Return ``(parent, child)`` from values such as ``附注十(1)``."""
    text = re.sub(r"\s+", "", str(value or ""))
    if not text:
        return "", ""
    match = re.search(
        r"(?:附注|附註|注|註)\s*([一二三四五六七八九十\d]{1,3})"
        r"(?:[（(]([一二三四五六七八九十\d]{1,3})[）)])?",
        text,
    )
    if match is None:
        match = re.fullmatch(
            r"([一二三四五六七八九十\d]{1,3})"
            r"(?:[（(]([一二三四五六七八九十\d]{1,3})[）)])?",
            text,
        )
    if not match:
        return "", ""
    parent = _chinese_number(match.group(1))
    child = _chinese_number(match.group(2)) if match.group(2) else None
    return (
        str(parent) if parent is not None else "",
        str(child) if child is not None else "",
    )


def combine_reference(parent: object, child: object = "") -> str:
    parent_number, parent_child = parse_reference(parent)
    if parent_child:
        return f"{parent_number}({parent_child})"
    child_number, _ = parse_reference(child)
    if parent_number and child_number:
        return f"{parent_number}({child_number})"
    return parent_number or child_number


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


__all__ = ["combine_reference", "leading_reference", "parse_reference"]
