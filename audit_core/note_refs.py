"""Canonical parsing of parent and child financial-note references."""
from __future__ import annotations

import re
import unicodedata


_CHINESE_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}
_EXPLICIT_REFERENCE = re.compile(r"(?:附注|附註|注|註|Notes?)", re.IGNORECASE)
_INLINE_NOTE_TEXT = re.compile(
    r"^\s*(?:附注|附註|注|註)\s*[（(]?\s*"
    r"[一二三四五六七八九十\d]{1,3}\s*[）)]?\s*[:：]"
)
_STRUCTURAL_ADJUSTMENT_PREFIX = re.compile(r"^\s*(?:加|減|减)\s*[:：]")
_PARENTHETICAL_NOTE_REFERENCE = re.compile(
    r"[（(]\s*(?:附注|附註|注|註|Notes?)\s*"
    r"[一二三四五六七八九十\d]{1,3}",
    re.IGNORECASE,
)
_NON_REFERENCE_AMOUNT_TEXT = re.compile(
    r"(?:HK\$|RMB|CNY|USD|HKD|人民币|人民幣|港元|港币|港幣|美元|"
    r"\b(?:amounted|amounting|reached|total(?:led)?|income|was|were)\b|"
    r"\d{4}\s*年|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}\.\d{3}\b)",
    re.IGNORECASE,
)
_ENGLISH_ACCOUNTING_PHRASES = (
    (
        re.compile(
            r"\bchanges?\s+in\s+(?:the\s+)?fair\s+value\b",
            re.IGNORECASE,
        ),
        " fairvaluechange ",
    ),
    (
        re.compile(
            r"\bfair\s+value\s+changes?\b",
            re.IGNORECASE,
        ),
        " fairvaluechange ",
    ),
    (
        re.compile(
            r"\(?\s*(?:losses?|loss)\s*\)?\s*/\s*"
            r"\(?\s*(?:gains?|gain)\s*\)?",
            re.IGNORECASE,
        ),
        " gainloss ",
    ),
    (
        re.compile(
            r"\(?\s*(?:gains?|gain)\s*\)?\s*/\s*"
            r"\(?\s*(?:losses?|loss)\s*\)?",
            re.IGNORECASE,
        ),
        " gainloss ",
    ),
    (
        re.compile(
            r"\b(?:losses?|loss)\s+or\s+(?:gains?|gain)\b",
            re.IGNORECASE,
        ),
        " gainloss ",
    ),
    (
        re.compile(
            r"\b(?:gains?|gain)\s+or\s+(?:losses?|loss)\b",
            re.IGNORECASE,
        ),
        " gainloss ",
    ),
)
_ENGLISH_STOP_WORDS = re.compile(
    r"\b(?:a|an|and|as|at|by|for|from|in|of|on|the|to|with)\b",
    re.IGNORECASE,
)
_ACCOUNTING_TERMS = {
    "財務": "财务",
    "報表": "报表",
    "項目": "项目",
    "營業": "营业",
    "損失": "损失",
    "虧損": "亏损",
    "損益": "损益",
    "變動": "变动",
    "價值": "价值",
    "資產": "资产",
    "負債": "负债",
    "現金": "现金",
    "權益": "权益",
    "綜合": "综合",
    "保險": "保险",
    "準備": "准备",
    "計量": "计量",
    "攤餘": "摊余",
    "利潤": "利润",
    "淨": "净",
    "總": "总",
    "額": "额",
    "減": "减",
    "賬": "账",
    "帳": "账",
    "餘": "余",
    "壞": "坏",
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


def _reference_part(value: str) -> str:
    text = str(value or "").strip()
    numeric = _chinese_number(text)
    if numeric is not None:
        return str(numeric)
    return text.lower() if text.isascii() else text


_REFERENCE_NUMBER = r"[一二三四五六七八九十\d]{1,3}"
_REFERENCE_CHILD = r"[一二三四五六七八九十\dA-Za-z]{1,4}"
_REFERENCE_GROUP = re.compile(
    rf"^[（(]\s*({_REFERENCE_CHILD})\s*[）)]"
)


def format_reference_path(
    parent: object,
    segments: tuple[str, ...] | list[str] = (),
) -> str:
    """Format a parent plus a full child path, preserving nested subnotes."""
    root = _reference_part(str(parent or ""))
    values = tuple(
        _reference_part(value)
        for value in segments
        if str(value or "").strip()
    )
    if not root:
        if not values:
            return ""
        return values[0] + "".join(f"({value})" for value in values[1:])
    if not values:
        return root
    return root + "".join(f"({value})" for value in values)


def parse_reference_path(value: object) -> tuple[str, tuple[str, ...]]:
    """Return the parent root and every explicit child segment."""
    text = re.sub(r"\s+", "", str(value or ""))
    if not text:
        return "", ()
    match = re.search(
        rf"(?:附注|附註|注|註|Notes?)\s*({_REFERENCE_NUMBER})(.*)",
        text,
        re.IGNORECASE,
    )
    if match is None:
        match = re.match(rf"^({_REFERENCE_NUMBER})(.*)$", text)
    if not match:
        return "", ()
    parent = _chinese_number(match.group(1))
    if parent is None:
        return "", ()
    rest = str(match.group(2) or "")
    segments: list[str] = []
    while rest:
        child = _REFERENCE_GROUP.match(rest)
        if child is None:
            break
        segments.append(_reference_part(child.group(1)))
        rest = rest[child.end():]
    return str(parent), tuple(segments)


def parse_reference(value: object) -> tuple[str, str]:
    """Return ``(parent, child_path)`` from values such as ``附注十(1)``."""
    parent, segments = parse_reference_path(value)
    if not parent:
        return "", ""
    return parent, format_reference_path("", segments)


def combine_reference(parent: object, child: object = "") -> str:
    parent_root, parent_segments = parse_reference_path(parent)
    child_root, child_segments = parse_reference_path(child)
    if parent_root and child_root:
        if child_root == parent_root:
            segments = parent_segments + child_segments
        elif (
            parent_segments
            and child_root == parent_segments[-1]
            and not child_segments
        ):
            segments = parent_segments
        else:
            segments = parent_segments + (child_root,) + child_segments
        return format_reference_path(parent_root, segments)
    if parent_root:
        return format_reference_path(parent_root, parent_segments)
    if child_root:
        return format_reference_path(child_root, child_segments)
    return ""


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


def accounting_label_key(value: object) -> str:
    """Canonicalize generic accounting presentation wording for comparison.

    This is deliberately a small, controlled vocabulary for common
    accounting statement labels.  It does not resolve issuer-specific aliases
    and never uses amount values.
    """

    text = unicodedata.normalize("NFKC", identity_label(value)).casefold()
    for pattern, replacement in _ENGLISH_ACCOUNTING_PHRASES:
        text = pattern.sub(replacement, text)
    for traditional, simplified in _ACCOUNTING_TERMS.items():
        text = text.replace(traditional, simplified)
    text = _ENGLISH_STOP_WORDS.sub("", text)
    return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", text)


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
        parent, segments = parse_reference_path(part)
        if parent:
            result.append((parent, format_reference_path("", segments)))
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


def is_inline_adjustment_note_reference(value: object) -> bool:
    text = str(value or "")
    return bool(
        _STRUCTURAL_ADJUSTMENT_PREFIX.match(text)
        and _PARENTHETICAL_NOTE_REFERENCE.search(text)
    )


def looks_like_non_reference_amount_text(value: object) -> bool:
    return bool(_NON_REFERENCE_AMOUNT_TEXT.search(str(value or "")))


__all__ = [
    "accounting_label_key",
    "combine_reference",
    "format_reference_path",
    "has_explicit_reference_marker",
    "identity_label",
    "is_inline_adjustment_note_reference",
    "leading_reference",
    "looks_like_inline_note_text",
    "looks_like_non_reference_amount_text",
    "parse_reference_path",
    "parse_reference",
]
