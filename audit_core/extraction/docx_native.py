"""Native DOCX block reader with section, header and table structure evidence.

The legacy reader flattened DOCX content into isolated paragraph/page nodes and
table-row strings.  That lost section headers, numbering metadata, merged
cell geometry and the ordering needed to bind a table to its heading.  This
module keeps those source facts in the existing ``DocumentPage`` dictionary
contract under ``extra["docx"]`` so downstream extractors can consume them
without importing the audit engine.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path
from typing import Any, Iterable

from docx import Document
from docx.oxml.ns import qn

from .methods import DOCX


_HEADING_STYLE = re.compile(r"^(?:heading|header|标题|標題)\s*(\d+)$", re.IGNORECASE)
_CHINESE_DIGITS = {
    "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}


def _int_value(element: Any, default: int = 0) -> int:
    if element is None:
        return default
    value = element.get(qn("w:val"))
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _chinese_number(value: str) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CHINESE_DIGITS.get(left, 1) if left else 1
        ones = _CHINESE_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    return _CHINESE_DIGITS.get(text)


def _format_number(value: int, number_format: str) -> str:
    fmt = str(number_format or "decimal").lower()
    if fmt in {"bullet", "none"}:
        return ""
    if fmt in {"chinese", "chinesecounting", "chinesecountingthousand"}:
        numerals = "〇一二三四五六七八九"
        if value < 10:
            return numerals[value]
        if value < 20:
            return "十" + (numerals[value - 10] if value > 10 else "")
        if value < 100:
            tens, ones = divmod(value, 10)
            return numerals[tens] + "十" + (numerals[ones] if ones else "")
        return str(value)
    if fmt in {"lowerletter", "upperletter"}:
        index = max(1, value)
        letter = chr(ord("a") + (index - 1) % 26)
        return letter.upper() if fmt == "upperletter" else letter
    if fmt in {"lowerroman", "upperroman"}:
        pairs = (
            (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
            (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
            (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
        )
        remaining = max(1, value)
        parts = []
        for amount, token in pairs:
            while remaining >= amount:
                parts.append(token)
                remaining -= amount
        result = "".join(parts)
        return result.upper() if fmt == "upperroman" else result
    return str(value)


@dataclass
class _NumberingLevel:
    ilvl: int
    num_fmt: str = "decimal"
    lvl_text: str = "%1."
    start: int = 1


@dataclass
class DocxNumberingResolver:
    """Resolve explicit paragraph numbering using ``word/numbering.xml``."""

    document: Any
    levels: dict[tuple[str, int], _NumberingLevel] = field(default_factory=dict)
    num_to_abstract: dict[str, str] = field(default_factory=dict)
    counters: dict[tuple[str, int], int] = field(default_factory=dict)

    @classmethod
    def from_document(cls, document: Any) -> "DocxNumberingResolver":
        resolver = cls(document=document)
        try:
            root = document.part.numbering_part.element
        except (AttributeError, KeyError, NotImplementedError):
            return resolver
        for abstract in root.findall(qn("w:abstractNum")):
            abstract_id = str(abstract.get(qn("w:abstractNumId")) or "")
            for level in abstract.findall(qn("w:lvl")):
                ilvl = _int_value(level, 0)
                start_el = level.find(qn("w:start"))
                fmt_el = level.find(qn("w:numFmt"))
                text_el = level.find(qn("w:lvlText"))
                resolver.levels[(abstract_id, ilvl)] = _NumberingLevel(
                    ilvl=ilvl,
                    num_fmt=str(fmt_el.get(qn("w:val")) if fmt_el is not None else "decimal"),
                    lvl_text=str(text_el.get(qn("w:val")) if text_el is not None else f"%{ilvl + 1}."),
                    start=_int_value(start_el, 1),
                )
        for num in root.findall(qn("w:num")):
            num_id = str(num.get(qn("w:numId")) or "")
            abstract_el = num.find(qn("w:abstractNumId"))
            abstract_id = str(abstract_el.get(qn("w:val")) if abstract_el is not None else "")
            if num_id and abstract_id:
                resolver.num_to_abstract[num_id] = abstract_id
        return resolver

    @staticmethod
    def _style_numbering(paragraph: Any) -> tuple[str, int] | None:
        style = getattr(paragraph, "style", None)
        seen = set()
        while style is not None:
            marker = getattr(style, "style_id", "") or getattr(style, "name", "")
            if marker in seen:
                break
            seen.add(marker)
            element = getattr(style, "element", None)
            ppr = element.find(qn("w:pPr")) if element is not None else None
            num_pr = ppr.find(qn("w:numPr")) if ppr is not None else None
            if num_pr is not None:
                num_id = num_pr.find(qn("w:numId"))
                ilvl = num_pr.find(qn("w:ilvl"))
                value = str(num_id.get(qn("w:val")) if num_id is not None else "")
                if value and value != "0":
                    return value, _int_value(ilvl, 0)
            style = getattr(style, "base_style", None)
        return None

    def resolve(self, paragraph: Any) -> dict[str, Any]:
        ppr = paragraph._p.pPr
        num_pr = ppr.numPr if ppr is not None else None
        num_id = ""
        ilvl = 0
        source = ""
        if num_pr is not None:
            num_el = num_pr.find(qn("w:numId"))
            level_el = num_pr.find(qn("w:ilvl"))
            num_id = str(num_el.get(qn("w:val")) if num_el is not None else "")
            ilvl = _int_value(level_el, 0)
            source = "paragraph_numPr"
        if not num_id or num_id == "0":
            inherited = self._style_numbering(paragraph)
            if inherited is not None:
                num_id, ilvl = inherited
                source = "style_numPr"
        if not num_id or num_id == "0":
            return {}
        abstract_id = self.num_to_abstract.get(num_id, "")
        level = self.levels.get((abstract_id, ilvl))
        if level is None:
            return {
                "num_id": num_id,
                "abstract_num_id": abstract_id,
                "ilvl": ilvl,
                "level": ilvl,
                "num_fmt": "decimal",
                "label": "",
                "kind": "numbering",
                "source": source,
            }
        key = (num_id, ilvl)
        current = self.counters.get(key, level.start - 1) + 1
        self.counters[key] = current
        for deeper in range(ilvl + 1, 10):
            self.counters.pop((num_id, deeper), None)
        if level.num_fmt.lower() in {"bullet", "none"}:
            label = ""
            kind = "bullet" if level.num_fmt.lower() == "bullet" else "none"
        else:
            numbers = []
            for index in range(9):
                if index == ilvl:
                    numbers.append(current)
                else:
                    ancestor = self.levels.get((abstract_id, index))
                    value = self.counters.get((num_id, index), ancestor.start if ancestor else 1)
                    numbers.append(value)
            label = str(level.lvl_text or "")
            for index, value in enumerate(numbers, start=1):
                label = label.replace(f"%{index}", _format_number(value, level.num_fmt))
            kind = "numbering"
        return {
            "num_id": num_id,
            "abstract_num_id": abstract_id,
            "ilvl": ilvl,
            "level": ilvl,
            "num_fmt": level.num_fmt,
            "lvl_text": level.lvl_text,
            "label": label.strip(),
            "kind": kind,
            "source": source,
        }


def _text_from_paragraph_xml(element: Any) -> str:
    parts = []
    for text in element.iter(qn("w:t")):
        if text.text:
            parts.append(text.text)
    return "".join(parts).strip()


def _text_from_cell(tc: Any) -> str:
    paragraphs = []
    for paragraph in tc.findall(qn("w:p")):
        text = _text_from_paragraph_xml(paragraph)
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _header_footer_item(container: Any, kind: str) -> dict[str, Any]:
    part = getattr(container, "part", None)
    partname = str(getattr(part, "partname", "") or "")
    lines = []
    for paragraph in getattr(container, "paragraphs", []) or []:
        text = str(paragraph.text or "").strip()
        if text:
            lines.append(text)
    table_lines = []
    for table in getattr(container, "tables", []) or []:
        seen = set()
        for row in table.rows:
            cells = []
            for cell in row.cells:
                marker = id(cell._tc)
                if marker in seen:
                    continue
                seen.add(marker)
                value = str(cell.text or "").strip().replace("\n", " / ")
                if value:
                    cells.append(value)
            if cells:
                table_lines.append(" | ".join(cells))
    return {
        "kind": kind,
        "part": partname,
        "lines": lines,
        "table_lines": table_lines,
    }


def document_sections_metadata(document: Any) -> list[dict[str, Any]]:
    """Return all default/first/even header and footer variants per section."""

    result = []
    for index, section in enumerate(document.sections):
        headers = []
        footers = []
        for kind in ("header", "first_page_header", "even_page_header"):
            try:
                container = getattr(section, kind)
            except (AttributeError, KeyError, ValueError):
                continue
            item = _header_footer_item(container, kind)
            if item["lines"] or item["table_lines"]:
                headers.append(item)
        for kind in ("footer", "first_page_footer", "even_page_footer"):
            try:
                container = getattr(section, kind)
            except (AttributeError, KeyError, ValueError):
                continue
            item = _header_footer_item(container, kind)
            if item["lines"] or item["table_lines"]:
                footers.append(item)
        result.append({
            "section_index": index,
            "headers": headers,
            "footers": footers,
            "header_lines": list(dict.fromkeys(
                line for item in headers for line in (*item["lines"], *item["table_lines"])
            )),
            "footer_lines": list(dict.fromkeys(
                line for item in footers for line in (*item["lines"], *item["table_lines"])
            )),
        })
    return result


def _table_row_snapshot(table: Any) -> tuple[int, list[dict[str, Any]]]:
    ns = qn("w:tc")
    grid_columns = 0
    try:
        grid_columns = len(table.columns)
    except (AttributeError, ValueError):
        grid_columns = 0
    rows = []
    for row_index, tr in enumerate(table._tbl.findall(qn("w:tr"))):
        tr_pr = tr.find(qn("w:trPr"))
        grid_before = tr_pr.find(qn("w:gridBefore")) if tr_pr is not None else None
        column = max(0, _int_value(grid_before, 0))
        cells = []
        logical = []
        for physical_index, tc in enumerate(tr.findall(ns)):
            tc_pr = tc.find(qn("w:tcPr"))
            span = 1
            v_merge = ""
            if tc_pr is not None:
                grid_span = tc_pr.find(qn("w:gridSpan"))
                if grid_span is not None:
                    span = max(1, _int_value(grid_span, 1))
                merge = tc_pr.find(qn("w:vMerge"))
                if merge is not None:
                    v_merge = str(merge.get(qn("w:val")) or "continue")
            text = _text_from_cell(tc)
            cells.append({
                "physical_index": physical_index,
                "column": column,
                "grid_span": span,
                "v_merge": v_merge,
                "text": text,
            })
            logical.extend([text] * span)
            column += span
        grid_columns = max(grid_columns, column)
        rows.append({
            "row_index": row_index,
            "cells": cells,
            "logical_cells": logical,
        })
    if grid_columns == 0:
        grid_columns = max((len(row["logical_cells"]) for row in rows), default=0)
    return grid_columns, rows


def _paragraph_metadata(paragraph: Any, numbering: DocxNumberingResolver) -> dict[str, Any]:
    style_name = str(getattr(getattr(paragraph, "style", None), "name", "") or "")
    outline_level = None
    try:
        ppr = paragraph._p.pPr
        outline = ppr.find(qn("w:outlineLvl")) if ppr is not None else None
        if outline is not None:
            outline_level = _int_value(outline, None if outline is None else 9)
        if outline_level is None:
            style = getattr(paragraph, "style", None)
            style_element = getattr(style, "element", None)
            style_ppr = style_element.find(qn("w:pPr")) if style_element is not None else None
            style_outline = style_ppr.find(qn("w:outlineLvl")) if style_ppr is not None else None
            if style_outline is not None:
                outline_level = _int_value(style_outline, 9)
    except (AttributeError, TypeError, ValueError):
        outline_level = None
    if outline_level is not None and outline_level >= 9:
        outline_level = None
    match = _HEADING_STYLE.match(style_name.strip())
    style_level = int(match.group(1)) - 1 if match else None
    numbering_info = numbering.resolve(paragraph)
    runs = [run for run in getattr(paragraph, "runs", []) if str(run.text or "").strip()]
    bold = bool(runs) and all(bool(run.bold) for run in runs)
    return {
        "style_name": style_name,
        "outline_level": outline_level,
        "style_level": style_level,
        "numbering": numbering_info,
        "numbering_label": numbering_info.get("label", ""),
        "numbering_level": numbering_info.get("ilvl", 0) if numbering_info else None,
        "bold": bold,
    }


def _section_for_block(section_index: int, sections: list[dict[str, Any]]) -> dict[str, Any]:
    if not sections:
        return {
            "section_index": 0,
            "header_lines": [],
            "footer_lines": [],
            "headers": [],
            "footers": [],
        }
    return sections[min(max(section_index, 0), len(sections) - 1)]


def extract_docx_nodes(path: Path | str) -> list[dict[str, Any]]:
    """Read a DOCX into ordered block nodes with complete structural metadata."""

    document = Document(path)
    sections = document_sections_metadata(document)
    numbering = DocxNumberingResolver.from_document(document)
    nodes: list[dict[str, Any]] = []
    paragraph_index = 0
    table_index = 0
    block_index = 0
    section_index = 0
    body = document.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            from docx.text.paragraph import Paragraph
            paragraph = Paragraph(child, document)
            text = str(paragraph.text or "").strip()
            section = _section_for_block(section_index, sections)
            if text:
                metadata = _paragraph_metadata(paragraph, numbering)
                nodes.append({
                    "page": None,
                    "location": f"paragraph:{paragraph_index}",
                    "text": text,
                    "raw": text,
                    "confidence": 0.95,
                    "method": DOCX,
                    "blocks": [],
                    "words": [],
                    "node_type": "paragraph",
                    "source_version": "python-docx",
                    "extra": {
                        "docx": {
                            "kind": "paragraph",
                            "block_index": block_index,
                            "paragraph_index": paragraph_index,
                            "section_index": section_index,
                            "section_header_texts": list(section.get("header_lines") or []),
                            "section_footer_texts": list(section.get("footer_lines") or []),
                            **metadata,
                        },
                    },
                })
            paragraph_index += 1
            ppr = child.find(qn("w:pPr"))
            if ppr is not None and ppr.find(qn("w:sectPr")) is not None:
                section_index += 1
            block_index += 1
            continue
        if tag == "tbl":
            from docx.table import Table
            table = Table(child, document)
            grid_columns, rows = _table_row_snapshot(table)
            section = _section_for_block(section_index, sections)
            if not rows:
                rows = [{"row_index": 0, "cells": [], "logical_cells": []}]
            for row in rows:
                logical_cells = list(row.get("logical_cells") or [])
                text = " | ".join(logical_cells)
                extra = {
                    "kind": "table_row",
                    "block_index": block_index,
                    "table_index": table_index,
                    "row_index": int(row.get("row_index") or 0),
                    "section_index": section_index,
                    "grid_columns": grid_columns,
                    "row_count": len(rows),
                    "row_cells": list(row.get("cells") or []),
                    "row_logical_cells": logical_cells,
                }
                if int(row.get("row_index") or 0) == 0:
                    extra.update({
                        "section_header_texts": list(section.get("header_lines") or []),
                        "section_footer_texts": list(section.get("footer_lines") or []),
                        "header_variants": list(section.get("headers") or []),
                        "table_style": str(
                            getattr(getattr(table, "style", None), "name", "") or ""
                        ),
                    })
                nodes.append({
                    "page": None,
                    "location": f"table:{table_index}/row:{row.get('row_index')}",
                    "text": text,
                    "raw": text,
                    "confidence": 0.95,
                    "method": DOCX,
                    "blocks": [],
                    "words": [],
                    "cells": logical_cells,
                    "table_index": table_index,
                    "row_index": int(row.get("row_index") or 0),
                    "node_type": "table_row",
                    "source_version": "python-docx",
                    "extra": {"docx": extra},
                })
            table_index += 1
            block_index += 1
            continue
    document_meta = {
        "section_count": len(sections),
        "paragraph_count": paragraph_index,
        "table_count": table_index,
        "block_count": block_index,
    }
    if nodes:
        nodes[0].setdefault("extra", {}).setdefault("docx", {})["document"] = document_meta
    return nodes


def zip_blocks(*iterables: Iterable[Any]):
    """Compatibility helper for callers that need stable parallel folding."""

    return zip_longest(*iterables)


__all__ = [
    "DocxNumberingResolver",
    "document_sections_metadata",
    "extract_docx_nodes",
    "zip_blocks",
]
