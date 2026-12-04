"""Page-role evidence used before turning titles into statement ranges."""
from __future__ import annotations

import re
from typing import Any, Iterable

from audit_core.extraction.amounts import amount_tokens


MANAGEMENT_MARKERS = (
    "管理层讨论", "流动性分析", "流動性分析", "专项分析", "專項分析",
)
NOTE_MARKERS = ("财务报表附注", "財務報表附註", "财务报表项目附注", "財務報表項目附註")
SUPPLEMENT_MARKERS = (
    "财务报表补充资料", "財務報表補充資料", "补充资料", "補充資料",
    "附录", "附錄",
)
INDEX_MARKERS = ("已审财务报表", "已審財務報表")
PAGE_REFERENCE_RE = re.compile(r"^(?:P|A)\d{1,4}$", re.IGNORECASE)
DATE_PREFIX_RE = re.compile(
    r"^(?:20\d{2}(?:年\d{1,2}月\d{1,2}日|年12月31日|年度|年|年末|年末)?)"
)
SCOPE_PREFIX_RE = re.compile(r"^(?:合并及公司|合併及公司|合并|合併|母公司|本公司|公司|本集团|本集團)")


def _compact(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).replace("（", "(").replace("）", ")")


def _lines(page: dict[str, Any], limit: int | None = None) -> list[str]:
    values = [
        line.strip() for line in str(page.get("raw") or page.get("text") or "").splitlines()
        if line.strip()
    ]
    return values[:limit] if limit is not None else values


def structured_statement_target(
    line: str,
    aliases_by_target: dict[str, Iterable[str]],
) -> str:
    """Match a line as a statement title after stripping date/scope wrappers."""
    value = _compact(line).strip(":.-_")
    if not value:
        return ""
    if re.match(
        r"^(?:[（(][一二三四五六七八九十百\d]+[）)]|"
        r"[一二三四五六七八九十百\d]+[、.．])",
        value,
    ):
        return ""
    value = DATE_PREFIX_RE.sub("", value)
    changed = True
    while changed:
        updated = SCOPE_PREFIX_RE.sub("", value)
        changed = updated != value
        value = updated
    value = re.sub(r"\(续\)$|\(續\)$", "", value)
    for target, aliases in aliases_by_target.items():
        for alias in (target, *aliases):
            if value == _compact(alias):
                return target
    return ""


def statement_title_matches(
    page: dict[str, Any],
    target: str,
    aliases_by_target: dict[str, Iterable[str]],
) -> str:
    for line in _lines(page, 55):
        if len(_compact(line)) > 60:
            continue
        if structured_statement_target(line, aliases_by_target) == target:
            return line
    return ""


def page_evidence(page: dict[str, Any]) -> dict[str, Any]:
    text = str(page.get("raw") or page.get("text") or "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    numeric_rows = sum(bool(amount_tokens(line)) for line in lines)
    cjk = sum(1 for char in text if "\u3400" <= char <= "\u9fff")
    return {
        "text_characters": len(text),
        "cjk_characters": cjk,
        "numeric_rows": numeric_rows,
        "visual_regions": len(
            page.get("visual_tables") or page.get("visual_table_evidence") or []
        ),
        "words": len(page.get("words") or []),
        "lines": lines,
    }


def classify_page_role(
    page: dict[str, Any],
    *,
    aliases_by_target: dict[str, Iterable[str]],
    section_hint: str = "",
) -> dict[str, Any]:
    """Return one conservative page role and the evidence behind it."""
    evidence = page_evidence(page)
    lines = evidence["lines"]
    compact_lines = [_compact(line) for line in lines[:100]]
    matches = {
        target: line
        for target in aliases_by_target
        for line in [_title_match(page, target, aliases_by_target)]
        if line
    }
    refs = [
        token for line in compact_lines for token in [line]
        if PAGE_REFERENCE_RE.fullmatch(token)
    ]
    distinct_statements = {
        target for target in matches if target not in {"附注", "补充资料"}
    }
    index_like = (
        len(distinct_statements) >= 3
        and (
            len(refs) >= 2
            or any(marker in "".join(compact_lines[:12]) for marker in INDEX_MARKERS)
            or evidence["numeric_rows"] <= 12
        )
    )
    if index_like:
        return {
            "role": "financial_statement_index",
            "confidence": 0.95,
            "evidence": {
                "statement_titles": sorted(distinct_statements),
                "page_references": refs[:20],
                "numeric_rows": evidence["numeric_rows"],
            },
        }
    joined = "".join(compact_lines[:30])
    strong_management = any(marker in joined for marker in MANAGEMENT_MARKERS)
    if section_hint in {"management_discussion", "management_section"} or strong_management:
        return {
            "role": "management_discussion",
            "confidence": 0.85,
            "evidence": {"section_hint": section_hint},
        }
    if _supplement_heading(lines):
        return {
            "role": "supplement",
            "confidence": 0.9,
            "evidence": {"supplement_marker": True},
        }
    if any(marker in joined for marker in NOTE_MARKERS):
        return {
            "role": "notes",
            "confidence": 0.85,
            "evidence": {"note_marker": True},
        }
    if distinct_statements and evidence["numeric_rows"] >= 2:
        return {
            "role": "main_statement",
            "confidence": min(0.98, 0.7 + evidence["numeric_rows"] / 100),
            "evidence": {
                "statement_titles": sorted(distinct_statements),
                "numeric_rows": evidence["numeric_rows"],
            },
        }
    if "经营业绩" in joined or "經營業績" in joined:
        return {
            "role": "management_discussion",
            "confidence": 0.65,
            "evidence": {"weak_management_marker": True},
        }
    return {
        "role": "narrative",
        "confidence": 0.7,
        "evidence": {"numeric_rows": evidence["numeric_rows"]},
    }


def _title_match(
    page: dict[str, Any],
    target: str,
    aliases_by_target: dict[str, Iterable[str]],
) -> str:
    if target in {"附注", "补充资料"}:
        lines = _lines(page, 25)
        aliases = tuple(aliases_by_target.get(target) or (target,))
        for line in lines:
            compact = _compact(line)
            if target == "附注" and any(alias in compact for alias in aliases):
                return line
            if target == "补充资料" and any(alias in compact for alias in aliases):
                return line
        return ""
    return statement_title_matches(page, target, aliases_by_target)


def _supplement_heading(lines: list[str]) -> bool:
    for line in lines[:12]:
        compact_line = _compact(line)
        if not compact_line:
            continue
        if compact_line in {"补充资料", "補充資料", "财务报表补充资料", "財務報表補充資料"}:
            return True
        if re.fullmatch(
            r"(?:20\d{2}年度?)?(?:财务报表|財務報表)?"
            r"(?:补充资料|補充資料)(?:\(续\)|\(續\))?",
            compact_line,
        ):
            return True
        if compact_line.startswith(("附录", "附錄")):
            return True
    return False


__all__ = [
    "classify_page_role",
    "page_evidence",
    "statement_title_matches",
    "structured_statement_target",
]
