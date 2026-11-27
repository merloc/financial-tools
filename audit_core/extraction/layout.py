"""Find table-shaped regions without requiring a known company or term."""
from __future__ import annotations

import re

from .amounts import amount_tokens
from .models import CandidateRegion
from .structure import statement_title


_NUMBERED = re.compile(r"^(?:[（(][一二三四五六七八九十百\d]+[）)]|[一二三四五六七八九十百\d]+、|、)")
_CAPTION = re.compile(r"(?:^下[列表].*|.*(?:如下|如下表所示|如下表列示))[：:]$")


def region_name(region):
    """Describe a page candidate using local evidence, independently of accounting rules."""
    raw_lines = [line.strip() for line in region.get("raw_text", "").splitlines() if line.strip()][:18]
    lines = [re.sub(r"\s+", "", line) for line in raw_lines]
    # An index can name several statements without containing any of their rows.
    if any(line in {"页次", "頁次", "目录", "目錄"} for line in lines[:6]) and sum(bool(statement_title(line)) for line in lines) >= 2:
        return "财务报表目录"
    if region.get("title") and region.get("statement") != "未知表格":
        return _NUMBERED.sub("", region["title"])
    heading = ""
    for index, line in enumerate(lines):
        if re.fullmatch(r"(?:单位|單位)[:：].*", line) or line in {"项目", "項目", "姓名", "指标", "指標"}:
            break
        if _CAPTION.fullmatch(line) and len(line) <= 90:
            # A broken caption ending in a fragment needs its preceding line.
            if index and lines[index - 1].startswith(("对于", "對於", "下表")) and not lines[index - 1].endswith(("：", "。", "）")):
                line = lines[index - 1] + line
            if len(line.rstrip("：:")) >= 7 and not line.startswith(("年度及", "年度未经", "年未经")):
                return "表前说明 · " + _NUMBERED.sub("", line).rstrip("：:")
        subject = _NUMBERED.sub("", line)
        if not 2 <= len(subject) <= 50 or re.search(r"[。；;：:]", subject):
            continue
        if subject.endswith(("明细表", "明細表", "情况表", "情況表", "调节表", "調節表")):
            return subject
        if index < 8 and _NUMBERED.match(line):
            heading = subject
        elif 0 < index < 8 and len(subject) <= 36:
            after_marker = re.fullmatch(r"[①-⑳]", lines[index - 1])
            before_unit = (index + 1 < len(lines) and re.match(r"(?:单位|單位)[:：]", lines[index + 1])
                           and subject.endswith(("情况", "情況", "分析", "明细", "明細", "指标", "指標")))
            if after_marker or before_unit:
                heading = subject
    return "所在小节 · " + heading if heading else "表名待确认"


def _lines(page):
    return [line.strip() for line in (page.get("raw") or page.get("text") or "").splitlines() if line.strip()]


def discover_candidates(pages):
    candidates = []
    for page_index, page in enumerate(pages):
        lines = _lines(page)
        if not lines and not page.get("visual_tables"):
            continue
        title_positions = [(index, statement_title(line)) for index, line in enumerate(lines) if statement_title(line) != "附注" and statement_title(line)]
        numeric_rows = sum(bool(amount_tokens(line)) and bool(re.search(r"[^\d\s,.()－–—―/-]", line)) for line in lines)
        aligned = _aligned_rows(page)
        visual = bool(page.get("visual_tables"))
        table_rows = sum(page.get("node_type") == "table_row" for _ in [0])
        signals = []
        if title_positions:
            signals.append("statement_title")
        if numeric_rows >= 3:
            signals.append("textual_rows")
        if aligned >= 3 or table_rows:
            signals.append("aligned_columns")
        if visual:
            signals.append("visual_grid")
        if not signals or (signals == ["statement_title"] and _looks_like_contents(lines)):
            continue
        if not (visual or aligned >= 3 or numeric_rows >= 3 or table_rows or (title_positions and page_index + 1 < len(pages) and _aligned_rows(pages[page_index + 1]) >= 3)):
            continue
        title = title_positions[0][1] if title_positions else ""
        candidate = CandidateRegion(
            id=f"region-{page.get('page') or page.get('location') or page_index + 1}",
            page=page.get("page"), location=page.get("location", ""),
            bbox=[0, 0, page.get("width", 0), page.get("height", 0)] if page.get("width") else None,
            title=lines[title_positions[0][0]] if title_positions else "",
            statement=title or "未知表格", signals=signals,
            method=page.get("method", ""), source_version=page.get("source_version", ""),
            confidence=min(0.95, 0.35 + 0.15 * len(signals)), raw_text="\n".join(lines[:120]),
        )
        candidates.append(candidate)
    return candidates


def _aligned_rows(page):
    bins = {}
    for word in page.get("words", []):
        bbox = word.get("bbox")
        if not bbox:
            continue
        y = round(bbox[1] / 5) * 5
        bins.setdefault(y, []).append(bbox[0])
    return sum(len(values) >= 2 and max(values) - min(values) > 80 for values in bins.values())


def _looks_like_contents(lines):
    sample = " ".join(lines[:35])
    return bool(re.search(r"目\s*录|目\s*錄|\.\s*\.\s*\.|…{2,}", sample))
