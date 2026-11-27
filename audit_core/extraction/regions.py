"""Locate financial-note regions without making statement page order mandatory."""
from __future__ import annotations

import re
import unicodedata


NOTE_SCOPE_HEADING = re.compile(
    r"^(?:\d{1,2}|[一二三四五六七八九十]+)?[.、]?"
    r"(?:合并|合併|公司|母公司|本公司)(?:财务报表|財務報表)(?:主要)?"
    r"(?:项目|項目)(?:附注|附註|注释|註釋)(?:\(续\)|\(續\))?$"
)


def _heading_page(page):
    lines = (page.get("raw") or page.get("text") or "").splitlines()
    for line in lines:
        value = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line))
        if NOTE_SCOPE_HEADING.fullmatch(value):
            return value
    return ""


def select_note_pages(pages, sections):
    """Return note pages and provenance for the legacy search window plus explicit earlier sections."""
    statement_pages = {page.get("page") for section in sections if "附注" not in section["name"]
                       for page in section["pages"]}
    last_statement = max((number or 0 for number in statement_pages), default=0)
    selected, regions = [], []
    explicit = False
    for page in pages:
        number = page.get("page") or 0
        heading = _heading_page(page)
        if number in statement_pages and not heading:
            explicit = False
        if heading:
            explicit = True
        mode = "explicit_heading" if explicit else "legacy_after_statements" if number > last_statement else ""
        if mode:
            selected.append(page)
            regions.append({"page": page.get("page"), "kind": "financial_notes",
                            "basis": mode, "heading": heading, "confidence": 1.0 if heading else 0.6})
    return selected, regions
