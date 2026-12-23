"""Native OOXML DOCX reader producing a lossless Unified Document Model (UDM).

Preserves:
- Every top-level table and every logical cell after expanding gridSpan & vMerge
- Exact source coordinates (orig_row, orig_col, rowspan, colspan)
- Cell borders (top/bottom, single/double), bold, indent, leading spaces, alignment
- <w:tab/> as space separator and <w:br/> as newline
- word/numbering.xml + word/styles.xml inheritance (including lvlOverride & outlineLvl)
- Active section headers obeying evenAndOddHeaders, titlePg, and section inheritance
- Currency and monetary unit hints declared in active headers
"""
from __future__ import annotations

import re
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from lxml import etree as ET
except ImportError:  # pragma: no cover
    import xml.etree.ElementTree as ET  # type: ignore[no-redef]

from audit_v2.models.udm import (
    CellStyle,
    DocumentModel,
    ExtractionAudit,
    GridCell,
    ParagraphBlock,
    RawTable,
    SectionInfo,
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W = f"{{{W_NS}}}"
R = f"{{{R_NS}}}"
NS = {"w": W_NS, "r": R_NS}

_HEADING_STYLE_RE = re.compile(r"heading|header|标题|標題", re.IGNORECASE)
_CHINESE_DIGITS = "〇一二三四五六七八九"

_CURRENCY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"人民币|人民幣|\bRMB\b|\bCNY\b|renminbi|￥|¥", re.IGNORECASE), "人民币"),
    (re.compile(r"港元|港币|港幣|\bHKD\b|HK\$|hong\s+kong\s+dollars?", re.IGNORECASE), "港元"),
    (re.compile(r"美元|\bUSD\b|US\$|u\.?s\.?\s+dollars?|united\s+states\s+dollars?", re.IGNORECASE), "美元"),
    (re.compile(r"欧元|歐元|\bEUR\b", re.IGNORECASE), "欧元"),
)

_UNIT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"百万元|百萬元|百万美元|百萬美元|百万港元|百萬港元|百万港币|百萬港幣|百万人民币|百萬人民幣|\bin\s+millions?\b|['’]000,000|\bmillion\b|\b(?:US|HK)\$M\b", re.IGNORECASE), "百万元"),
    (re.compile(r"十万元|十萬元", re.IGNORECASE), "十万元"),
    (re.compile(r"万元|萬元", re.IGNORECASE), "万元"),
    (re.compile(r"千元|千港元|千港币|千港幣|千美元|千人民币|千人民幣|\$['’]000\b|['’]000\b|\bin\s+thousands?\b|\bthousands?\b", re.IGNORECASE), "千元"),
    (re.compile(r"单位[均为为：:\s]*(?:人民币|人民幣|港元|港币|美元)?元(?![万千百亿])|以(?:人民币|人民幣)元为单位", re.IGNORECASE), "元"),
)


def detect_currency_unit(text: str) -> tuple[str, str]:
    """Extract (currency, unit) hints from a header/caption/paragraph string."""
    raw = text or ""
    currency = ""
    unit = ""
    for pat, label in _CURRENCY_PATTERNS:
        if pat.search(raw):
            currency = label
            break
    for pat, label in _UNIT_PATTERNS:
        if pat.search(raw):
            unit = label
            break
    return currency, unit


def _int_attr(el: Any, attr: str, default: int = 0) -> int:
    if el is None:
        return default
    raw = el.get(W + attr)
    if raw is None:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _bool_rpr_flag(rpr: Any, tag: str) -> bool:
    if rpr is None:
        return False
    el = rpr.find(W + tag)
    if el is None:
        return False
    val = el.get(W + "val")
    if val is None:
        return True
    return val.lower() not in {"0", "false", "off", "none"}


def _format_num(value: int, num_fmt: str) -> str:
    fmt = (num_fmt or "decimal").lower()
    if fmt in {"bullet", "none"}:
        return ""
    if fmt in {"chinese", "chinesecounting", "chinesecountingthousand"}:
        if 0 <= value < 10:
            return _CHINESE_DIGITS[value]
        if value < 20:
            return "十" + (_CHINESE_DIGITS[value - 10] if value > 10 else "")
        if value < 100:
            tens, ones = divmod(value, 10)
            return _CHINESE_DIGITS[tens] + "十" + (_CHINESE_DIGITS[ones] if ones else "")
        return str(value)
    if fmt in {"lowerletter", "upperletter"}:
        letter = chr(ord("a") + (max(1, value) - 1) % 26)
        return letter.upper() if fmt == "upperletter" else letter
    if fmt in {"lowerroman", "upperroman"}:
        pairs = (
            (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
            (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
            (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
        )
        rem = max(1, value)
        parts = []
        for amount, tok in pairs:
            while rem >= amount:
                parts.append(tok)
                rem -= amount
        res = "".join(parts)
        return res.upper() if fmt == "upperroman" else res
    return str(value)


@dataclass
class _NumLevel:
    ilvl: int
    num_fmt: str = "decimal"
    lvl_text: str = "%1."
    start: int = 1


@dataclass
class _NumberingResolver:
    levels: dict[tuple[str, int], _NumLevel] = field(default_factory=dict)
    num_to_abstract: dict[str, str] = field(default_factory=dict)
    overrides: dict[tuple[str, int], int] = field(default_factory=dict)
    counters: dict[tuple[str, int], int] = field(default_factory=dict)

    @classmethod
    def from_zip(cls, zf: zipfile.ZipFile) -> "_NumberingResolver":
        resolver = cls()
        if "word/numbering.xml" not in zf.namelist():
            return resolver
        root = ET.fromstring(zf.read("word/numbering.xml"))
        for abstract in root.findall(W + "abstractNum"):
            aid = abstract.get(W + "abstractNumId", "")
            for lvl in abstract.findall(W + "lvl"):
                ilvl = _int_attr(lvl, "ilvl", 0)
                start_el = lvl.find(W + "start")
                fmt_el = lvl.find(W + "numFmt")
                txt_el = lvl.find(W + "lvlText")
                resolver.levels[(aid, ilvl)] = _NumLevel(
                    ilvl=ilvl,
                    num_fmt=fmt_el.get(W + "val", "decimal") if fmt_el is not None else "decimal",
                    lvl_text=txt_el.get(W + "val", f"%{ilvl + 1}.") if txt_el is not None else f"%{ilvl + 1}.",
                    start=_int_attr(start_el, "val", 1),
                )
        for num in root.findall(W + "num"):
            nid = num.get(W + "numId", "")
            aid_el = num.find(W + "abstractNumId")
            aid = aid_el.get(W + "val", "") if aid_el is not None else ""
            if nid and aid:
                resolver.num_to_abstract[nid] = aid
            for ov in num.findall(W + "lvlOverride"):
                ilvl = _int_attr(ov, "ilvl", 0)
                so = ov.find(W + "startOverride")
                if so is not None:
                    resolver.overrides[(nid, ilvl)] = _int_attr(so, "val", 1)
        return resolver

    def next_label(self, num_id: str, ilvl: int) -> str:
        if not num_id or num_id == "0":
            return ""
        aid = self.num_to_abstract.get(num_id, "")
        lvl = self.levels.get((aid, ilvl))
        if lvl is None:
            return ""
        start = self.overrides.get((num_id, ilvl), lvl.start)
        key = (num_id, ilvl)
        current = self.counters.get(key, start - 1) + 1
        self.counters[key] = current
        for deeper in range(ilvl + 1, 10):
            self.counters.pop((num_id, deeper), None)
        if lvl.num_fmt.lower() in {"bullet", "none"}:
            return ""
        nums = []
        for idx in range(9):
            if idx == ilvl:
                nums.append(current)
            else:
                anc = self.levels.get((aid, idx))
                anc_start = self.overrides.get((num_id, idx), anc.start if anc else 1)
                nums.append(self.counters.get((num_id, idx), anc_start))
        label = lvl.lvl_text
        for idx, val in enumerate(nums, start=1):
            token = f"%{idx}"
            if token in label:
                fmt = self.levels.get((aid, idx - 1), lvl).num_fmt
                label = label.replace(token, _format_num(val, fmt))
        return label.strip()


@dataclass
class _StyleInfo:
    name: str = ""
    based_on: str = ""
    outline_lvl: int | None = None
    num_id: str = ""
    num_ilvl: int = 0
    bold: bool = False
    is_heading_name: bool = False


def _parse_styles(zf: zipfile.ZipFile) -> dict[str, _StyleInfo]:
    if "word/styles.xml" not in zf.namelist():
        return {}
    root = ET.fromstring(zf.read("word/styles.xml"))
    raw: dict[str, _StyleInfo] = {}
    for st in root.findall(W + "style"):
        sid = st.get(W + "styleId", "")
        name_el = st.find(W + "name")
        name = name_el.get(W + "val", "") if name_el is not None else ""
        based_el = st.find(W + "basedOn")
        based_on = based_el.get(W + "val", "") if based_el is not None else ""
        ppr = st.find(W + "pPr")
        rpr = st.find(W + "rPr")
        ol: int | None = None
        num_id = ""
        num_ilvl = 0
        if ppr is not None:
            ol_el = ppr.find(W + "outlineLvl")
            if ol_el is not None:
                ol = _int_attr(ol_el, "val", 0)
            np = ppr.find(W + "numPr")
            if np is not None:
                nid_el = np.find(W + "numId")
                il_el = np.find(W + "ilvl")
                cand = nid_el.get(W + "val", "") if nid_el is not None else ""
                if cand and cand != "0":
                    num_id = cand
                    num_ilvl = _int_attr(il_el, "val", 0)
        raw[sid] = _StyleInfo(
            name=name,
            based_on=based_on,
            outline_lvl=ol,
            num_id=num_id,
            num_ilvl=num_ilvl,
            bold=_bool_rpr_flag(rpr, "b"),
            is_heading_name=bool(_HEADING_STYLE_RE.search(name)),
        )
    resolved: dict[str, _StyleInfo] = {}
    for sid, info in raw.items():
        ol = info.outline_lvl
        num_id = info.num_id
        num_ilvl = info.num_ilvl
        bold = info.bold
        is_h = info.is_heading_name
        cur = info.based_on
        seen = {sid}
        while cur and cur in raw and cur not in seen:
            seen.add(cur)
            parent = raw[cur]
            if ol is None and parent.outline_lvl is not None:
                ol = parent.outline_lvl
            if not num_id and parent.num_id:
                num_id = parent.num_id
                num_ilvl = parent.num_ilvl
            if not bold and parent.bold:
                bold = True
            if not is_h and parent.is_heading_name:
                is_h = True
            cur = parent.based_on
        resolved[sid] = _StyleInfo(
            name=info.name,
            based_on=info.based_on,
            outline_lvl=ol,
            num_id=num_id,
            num_ilvl=num_ilvl,
            bold=bold,
            is_heading_name=is_h,
        )
    return resolved


def _para_raw_and_clean_text(p: Any) -> tuple[str, str, int]:
    """Return (raw_text_with_leading_ws, clean_text, leading_spaces)."""
    parts: list[str] = []
    wt = W + "t"
    wtab = W + "tab"
    wbr = W + "br"
    wcr = W + "cr"
    for elem in p.iter():
        tag = elem.tag
        if tag == wt:
            t = elem.text
            if t:
                parts.append(t)
        elif tag == wtab:
            parts.append(" ")
        elif tag == wbr or tag == wcr:
            parts.append("\n")
    raw = "".join(parts)
    if not raw:
        return "", "", 0
    lead = 0
    for ch in raw:
        if ch == " ":
            lead += 1
        elif ch == "\u3000" or ch == "\t":
            lead += 2
        else:
            break
    stripped = raw.strip()
    if not stripped:
        return raw, "", lead
    if "\n" not in stripped and "  " not in stripped and "\t" not in stripped:
        return raw, stripped, lead
    lines = [" ".join(line.split()) for line in raw.split("\n")]
    clean = "\n".join(line for line in lines if line).strip()
    return raw, clean, lead


def _para_bold(p: Any, style_bold: bool) -> bool:
    wt = W + "t"
    wrpr = W + "rPr"
    wb = W + "b"
    wval = W + "val"
    bold_runs = 0
    total_runs = 0
    for r in p.findall(W + "r"):
        has_txt = False
        for t in r.findall(wt):
            if t.text and t.text.strip():
                has_txt = True
                break
        if not has_txt:
            continue
        total_runs += 1
        rpr = r.find(wrpr)
        if rpr is not None:
            b_el = rpr.find(wb)
            if b_el is not None:
                val = b_el.get(wval)
                if val is None or val.lower() not in {"0", "false", "off"}:
                    bold_runs += 1
                continue
        if style_bold:
            bold_runs += 1
    if total_runs == 0:
        return False
    return bold_runs > 0 and bold_runs >= total_runs * 0.6


def _para_indent(p: Any) -> tuple[int, int, int, str]:
    ppr = p.find(W + "pPr")
    if ppr is None:
        return 0, 0, 0, ""
    ind = ppr.find(W + "ind")
    left = first_line = hanging = 0
    if ind is not None:
        left = _int_attr(ind, "left", 0) or _int_attr(ind, "start", 0)
        first_line = _int_attr(ind, "firstLine", 0)
        hanging = _int_attr(ind, "hanging", 0)
    jc = ppr.find(W + "jc")
    align = jc.get(W + "val", "") if jc is not None else ""
    return left, first_line, hanging, align


def _tc_borders(tc: Any) -> tuple[str, str]:
    tcpr = tc.find(W + "tcPr")
    if tcpr is None:
        return "", ""
    bdr = tcpr.find(W + "tcBorders")
    if bdr is None:
        return "", ""
    top_el = bdr.find(W + "top")
    bot_el = bdr.find(W + "bottom")
    top = top_el.get(W + "val", "") if top_el is not None else ""
    bot = bot_el.get(W + "val", "") if bot_el is not None else ""
    if top == "nil":
        top = "none"
    if bot == "nil":
        bot = "none"
    return top, bot


def _tc_content_and_style(tc: Any, styles: dict[str, _StyleInfo]) -> tuple[str, tuple[str, ...], CellStyle]:
    lines: list[str] = []
    bold_any = False
    max_indent = 0
    first_line = 0
    hanging = 0
    min_lead = 9999
    align = ""
    has_nonempty = False

    for p in tc.findall(W + "p"):
        _raw, clean, lead = _para_raw_and_clean_text(p)
        ppr = p.find(W + "pPr")
        sid = ""
        if ppr is not None:
            ps = ppr.find(W + "pStyle")
            if ps is not None:
                sid = ps.get(W + "val", "")
        s_info = styles.get(sid)
        il, fl, hg, al = _para_indent(p)
        if clean:
            has_nonempty = True
            lines.append(clean)
            if _para_bold(p, s_info.bold if s_info else False):
                bold_any = True
            if il > max_indent:
                max_indent = il
            if fl > first_line:
                first_line = fl
            if hg > hanging:
                hanging = hg
            if lead < min_lead:
                min_lead = lead
            if not align and al:
                align = al

    if not has_nonempty:
        min_lead = 0
    top_b, bot_b = _tc_borders(tc)
    # Sometimes Word applies bottom/top borders on paragraph pBdr inside a table cell.
    if (not top_b or not bot_b) and has_nonempty:
        wppr = W + "pPr"
        wpbdr = W + "pBdr"
        wtop = W + "top"
        wbot = W + "bottom"
        wval = W + "val"
        for p in tc.findall(W + "p"):
            ppr = p.find(wppr)
            if ppr is None:
                continue
            pbdr = ppr.find(wpbdr)
            if pbdr is None:
                continue
            if not top_b:
                te = pbdr.find(wtop)
                if te is not None:
                    tv = te.get(wval, "")
                    if tv not in {"", "none", "nil"}:
                        top_b = tv
            if not bot_b:
                be = pbdr.find(wbot)
                if be is not None:
                    bv = be.get(wval, "")
                    if bv not in {"", "none", "nil"}:
                        bot_b = bv

    text = "\n".join(lines).strip()
    style = CellStyle(
        top_border=top_b,
        bottom_border=bot_b,
        bold=bold_any,
        indent_left=max_indent,
        indent_first_line=first_line,
        indent_hanging=hanging,
        leading_spaces=min_lead,
        alignment=align,
    )
    return text, tuple(lines), style


def _expand_table(
    tbl: Any,
    table_no: int,
    section_idx: int,
    active_header: str,
    preceding_heading: str,
    styles: dict[str, _StyleInfo],
    currency: str,
    unit: str,
    context_lines: tuple[str, ...],
) -> RawTable:
    trs = tbl.findall(W + "tr")
    raw_tc_count = 0
    grid_span_gt1 = 0
    vmerge_count = 0
    active_vmerge: dict[int, GridCell] = {}
    rows_data: list[list[GridCell]] = []
    max_cols = 0

    for r_idx, tr in enumerate(trs):
        col = 0
        row_cells: list[GridCell] = []
        seen_cols: set[int] = set()
        for orig_c, tc in enumerate(tr.findall(W + "tc")):
            raw_tc_count += 1
            tcpr = tc.find(W + "tcPr")
            gspan = 1
            vm_state: str | None = None
            if tcpr is not None:
                gs_el = tcpr.find(W + "gridSpan")
                if gs_el is not None:
                    gspan = max(1, _int_attr(gs_el, "val", 1))
                    if gspan > 1:
                        grid_span_gt1 += 1
                vm_el = tcpr.find(W + "vMerge")
                if vm_el is not None:
                    vmerge_count += 1
                    val = vm_el.get(W + "val")
                    vm_state = "restart" if val == "restart" else "continue"
            text, lines, style = _tc_content_and_style(tc, styles)
            for offset in range(gspan):
                c_idx = col + offset
                seen_cols.add(c_idx)
                if vm_state == "continue" and c_idx in active_vmerge:
                    anchor = active_vmerge[c_idx]
                    anchor.rowspan = max(anchor.rowspan, r_idx - anchor.orig_row + 1)
                    cell = GridCell(
                        row=r_idx,
                        col=c_idx,
                        orig_row=anchor.orig_row,
                        orig_col=anchor.orig_col,
                        rowspan=anchor.rowspan,
                        colspan=anchor.colspan,
                        text=anchor.text,
                        lines=anchor.lines,
                        style=anchor.style,
                        is_merged_continuation=True,
                    )
                else:
                    cell = GridCell(
                        row=r_idx,
                        col=c_idx,
                        orig_row=r_idx,
                        orig_col=orig_c,
                        rowspan=1,
                        colspan=gspan,
                        text=text,
                        lines=lines,
                        style=style,
                        is_merged_continuation=(offset > 0),
                    )
                    if vm_state == "restart":
                        active_vmerge[c_idx] = cell
                    else:
                        active_vmerge.pop(c_idx, None)
                row_cells.append(cell)
            col += gspan
        for c_idx in list(active_vmerge):
            if c_idx not in seen_cols:
                active_vmerge.pop(c_idx, None)
        max_cols = max(max_cols, col)
        rows_data.append(row_cells)

    # Pad any ragged rows to a rectangular matrix.
    for r_idx, row_cells in enumerate(rows_data):
        while len(row_cells) < max_cols:
            c_idx = len(row_cells)
            row_cells.append(
                GridCell(
                    row=r_idx,
                    col=c_idx,
                    orig_row=r_idx,
                    orig_col=c_idx,
                    rowspan=1,
                    colspan=1,
                    text="",
                )
            )

    return RawTable(
        table_no=table_no,
        section_idx=section_idx,
        active_header=active_header,
        preceding_heading=preceding_heading,
        rows=len(rows_data),
        cols=max_cols,
        grid=rows_data,
        raw_tc_count=raw_tc_count,
        grid_span_gt1=grid_span_gt1,
        vmerge_count=vmerge_count,
        currency=currency,
        unit=unit,
        context_lines=context_lines,
    )


def _even_odd_enabled(zf: zipfile.ZipFile) -> bool:
    if "word/settings.xml" not in zf.namelist():
        return False
    root = ET.fromstring(zf.read("word/settings.xml"))
    el = root.find(W + "evenAndOddHeaders")
    if el is None:
        return False
    val = el.get(W + "val")
    return val is None or val.lower() not in {"0", "false", "off"}


def _resolve_headers(zf: zipfile.ZipFile) -> tuple[dict[str, str], list[str], dict[str, tuple[str, ...]]]:
    all_headers = sorted(
        n for n in zf.namelist()
        if re.fullmatch(r"word/header\d+\.xml", n)
    )
    previews: dict[str, tuple[str, ...]] = {}
    for part in all_headers:
        root = ET.fromstring(zf.read(part))
        lines: list[str] = []
        for p in root.iter(W + "p"):
            _raw, clean, _lead = _para_raw_and_clean_text(p)
            if clean:
                for sub in clean.split("\n"):
                    s = sub.strip()
                    if s:
                        lines.append(s)
        previews[part] = tuple(lines)

    rid_to_part: dict[str, str] = {}
    if "word/_rels/document.xml.rels" in zf.namelist():
        rels = ET.fromstring(zf.read("word/_rels/document.xml.rels"))
        for rel in rels:
            rid = rel.get("Id", "")
            target = rel.get("Target", "").lstrip("/")
            if not target.startswith("word/"):
                target = f"word/{target}"
            if target in previews:
                rid_to_part[rid] = target
    return rid_to_part, all_headers, previews


def read_docx(path: str | Path) -> DocumentModel:
    """Parse a DOCX annual report into a lossless UDM DocumentModel."""
    started = time.perf_counter()
    doc_path = Path(path)
    if not doc_path.is_file():
        raise FileNotFoundError(f"DOCX file not found: {doc_path}")

    with zipfile.ZipFile(doc_path) as zf:
        styles = _parse_styles(zf)
        numbering = _NumberingResolver.from_zip(zf)
        even_odd = _even_odd_enabled(zf)
        rid_to_part, all_headers, header_previews = _resolve_headers(zf)

        doc_root = ET.fromstring(zf.read("word/document.xml"))
        body = doc_root.find(W + "body")
        if body is None:
            return DocumentModel(path=str(doc_path), filename=doc_path.name)

        all_tbls = doc_root.findall(".//" + W + "tbl")
        top_tbls = body.findall(W + "tbl")
        nested_count = len(all_tbls) - len(top_tbls)

        # Group top-level blocks by OOXML section.
        raw_sections: list[tuple[Any, list[Any]]] = []
        cur: list[Any] = []
        for child in body:
            if child.tag == W + "sectPr":
                continue
            cur.append(child)
            if child.tag == W + "p":
                ppr = child.find(W + "pPr")
                sp = ppr.find(W + "sectPr") if ppr is not None else None
                if sp is not None:
                    raw_sections.append((sp, cur))
                    cur = []
        body_sp = body.find(W + "sectPr")
        if cur or body_sp is not None:
            raw_sections.append((body_sp, cur))

        sections: list[SectionInfo] = []
        blocks: list[ParagraphBlock | RawTable] = []
        tables: list[RawTable] = []
        active_header_parts: set[str] = set()

        prev_header_lines: tuple[str, ...] = ()
        prev_currency = ""
        prev_unit = ""
        last_heading = ""
        recent_lines: list[str] = []
        block_idx = 0
        tbl_no = 0
        total_rows = 0
        raw_tc_cells = 0
        nonempty_logical = 0

        for s_idx, (sect_pr, s_blocks) in enumerate(raw_sections):
            chosen_lines: tuple[str, ...] = ()
            if sect_pr is not None:
                title_pg = sect_pr.find(W + "titlePg") is not None
                by_type: dict[str, str] = {}
                for hr in sect_pr.findall(W + "headerReference"):
                    htype = hr.get(W + "type", "default")
                    rid = hr.get(R + "id", "")
                    part = rid_to_part.get(rid, "")
                    if not part:
                        continue
                    if (
                        htype == "default"
                        or (htype == "first" and title_pg)
                        or (htype == "even" and even_odd)
                    ):
                        active_header_parts.add(part)
                    if htype not in by_type:
                        by_type[htype] = part
                for candidate_type in ("default", "first", "even"):
                    if candidate_type == "even" and not even_odd:
                        continue
                    if candidate_type == "first" and not title_pg:
                        continue
                    part = by_type.get(candidate_type, "")
                    if part and header_previews.get(part):
                        chosen_lines = header_previews[part]
                        break
            if not chosen_lines:
                chosen_lines = prev_header_lines
            prev_header_lines = chosen_lines

            active_header = " | ".join(chosen_lines)
            hdr_curr, hdr_unit = detect_currency_unit(active_header)
            sec_curr = hdr_curr or prev_currency
            sec_unit = hdr_unit or prev_unit
            if hdr_curr:
                prev_currency = hdr_curr
            if hdr_unit:
                prev_unit = hdr_unit

            sections.append(
                SectionInfo(
                    section_idx=s_idx,
                    active_header=active_header,
                    header_parts=chosen_lines,
                    currency=sec_curr,
                    unit=sec_unit,
                )
            )

            for el in s_blocks:
                if el.tag == W + "p":
                    raw_text, clean_text, lead = _para_raw_and_clean_text(el)
                    ppr = el.find(W + "pPr")
                    sid = ""
                    direct_ol: int | None = None
                    num_id = ""
                    num_ilvl = 0
                    if ppr is not None:
                        ps = ppr.find(W + "pStyle")
                        if ps is not None:
                            sid = ps.get(W + "val", "")
                        ol_el = ppr.find(W + "outlineLvl")
                        if ol_el is not None:
                            direct_ol = _int_attr(ol_el, "val", 0)
                        np = ppr.find(W + "numPr")
                        if np is not None:
                            nid_el = np.find(W + "numId")
                            il_el = np.find(W + "ilvl")
                            cand = nid_el.get(W + "val", "") if nid_el is not None else ""
                            if cand and cand != "0":
                                num_id = cand
                                num_ilvl = _int_attr(il_el, "val", 0)
                    s_info = styles.get(sid)
                    eff_ol = direct_ol if direct_ol is not None else (s_info.outline_lvl if s_info else None)
                    if not num_id and s_info and s_info.num_id:
                        num_id = s_info.num_id
                        num_ilvl = s_info.num_ilvl
                    num_label = ""
                    if clean_text and num_id:
                        num_label = numbering.next_label(num_id, num_ilvl)
                    if not clean_text:
                        continue
                    is_bold = _para_bold(el, s_info.bold if s_info else False)
                    il, fl, hg, _al = _para_indent(el)
                    pb = ParagraphBlock(
                        block_idx=block_idx,
                        section_idx=s_idx,
                        text=clean_text,
                        raw_text=raw_text,
                        style_id=sid,
                        style_name=s_info.name if s_info else "",
                        outline_lvl=eff_ol,
                        num_label=num_label,
                        num_ilvl=num_ilvl if num_label else None,
                        bold=is_bold,
                        indent_left=max(0, il + fl - hg),
                        leading_spaces=lead,
                    )
                    blocks.append(pb)
                    block_idx += 1

                    # Track concise heading & recent caption lines (skip long prose).
                    flat = " ".join(clean_text.split())
                    if len(flat) <= 90:
                        recent_lines.append(flat)
                        recent_lines = recent_lines[-6:]
                        if (
                            eff_ol is not None
                            or (s_info is not None and s_info.is_heading_name)
                            or is_bold
                        ) and not flat.endswith(("。", "；", ";")):
                            last_heading = flat
                elif el.tag == W + "tbl":
                    tbl_no += 1
                    raw_tbl = _expand_table(
                        el,
                        table_no=tbl_no,
                        section_idx=s_idx,
                        active_header=active_header,
                        preceding_heading=last_heading,
                        styles=styles,
                        currency=sec_curr,
                        unit=sec_unit,
                        context_lines=tuple(recent_lines),
                    )
                    blocks.append(raw_tbl)
                    tables.append(raw_tbl)
                    block_idx += 1
                    total_rows += raw_tbl.rows
                    raw_tc_cells += raw_tbl.raw_tc_count
                    nonempty_logical += sum(
                        1 for r in raw_tbl.grid for c in r if c.text.strip()
                    )

        zombie_headers = tuple(
            (Path(part).name, " | ".join(header_previews[part])[:100])
            for part in all_headers
            if part not in active_header_parts and header_previews.get(part)
        )
        elapsed = time.perf_counter() - started
        audit = ExtractionAudit(
            source_top_tables=len(top_tbls),
            parsed_tables=len(tables),
            source_nested_tables=nested_count,
            total_rows=total_rows,
            raw_tc_cells=raw_tc_cells,
            nonempty_logical_cells=nonempty_logical,
            active_headers=len(active_header_parts),
            total_headers=len(all_headers),
            zombie_headers=zombie_headers,
            elapsed_seconds=elapsed,
        )
        return DocumentModel(
            path=str(doc_path),
            filename=doc_path.name,
            sections=sections,
            blocks=blocks,
            tables=tables,
            audit=audit,
        )
