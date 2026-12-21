#!/usr/bin/env python3
"""Pure OOXML ground-truth inventory for Word annual report DOCX files.

Zero dependency on ``audit_core``. All rules are generic and issuer-neutral,
derived strictly from OOXML structure, active section headers, style metadata,
and standard PRC / HKFRS / IFRS financial statement terminology.
"""
from __future__ import annotations

import argparse
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W = f"{{{W_NS}}}"
R = f"{{{R_NS}}}"
NS = {"w": W_NS, "r": R_NS}

MAIN_STMT_RE = re.compile(
    r"资产负债表|資產負債表|利润表|利潤表|全面收益表|综合收益表|綜合收益表|"
    r"股东权益变动表|股東權益變動表|所有者权益变动表|現金流量表|现金流量表|"
    r"balance\s+sheet|statement\s+of\s+financial\s+position|"
    r"statement\s+of\s+profit\s+or\s+loss|income\s+statement|"
    r"statement\s+of\s+comprehensive\s+income|"
    r"statement\s+of\s+changes\s+in\s+equity|"
    r"statement\s+of\s+cash\s+flows",
    re.IGNORECASE,
)

NOTE_AREA_RE = re.compile(
    r"财务报表附注|財務報表附註|备考财务报表附注|財務報表附註|"
    r"notes?\s+to\s+(?:the\s+)?(?:consolidated\s+)?financial\s+statements|"
    r"补充资料|補充資料|supplementary\s+information",
    re.IGNORECASE,
)

NOTE_START_HEADING_RE = re.compile(
    r"^(?:1\s*[.、．]?\s*(?:一般情况|基本情况|本集团|本公司|公司基本|general\s+information)|"
    r"一[、.．]\s*(?:本集团|本公司|公司|集团)?(?:基本情况|一般情况|概况))",
    re.IGNORECASE,
)

PERIOD_TEXT_RE = re.compile(
    r"年|月|日|年度|截至|止年度|as\s+at|for\s+the\s+year|ended|"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?",
    re.IGNORECASE,
)

SIGNATURE_RE = re.compile(
    r"董事长|法定代表人|主管会计工作负责人|总会计师|精算负责人|财务负责人|"
    r"签署|authorised\s+for\s+issue|approved\s+and\s+authorised|director",
    re.IGNORECASE,
)

NOTE_HEADER_RE = re.compile(
    r"^(?:附注|附註|注|註)(?:[一二三四五六七八九十百\d]+)?$|"
    r"^notes?(?:\s*(?:no\.?|number|ref\.?))?$",
    re.IGNORECASE,
)

NOTE_REF_VALUE_RE = re.compile(
    r"^(?:附注|附註|注|註|notes?\s*)?"
    r"(?:[一二三四五六七八九十百]+[.、．])?"
    r"\d{1,3}(?:[.．]\d{1,2})?"
    r"(?:\s*[（(][A-Za-z0-9ivxIVX]{1,5}[）)])*"
    r"(?:\s*/\s*(?:[一二三四五六七八九十百]+[.、．])?\d{1,3}(?:[.．]\d{1,2})?(?:\s*[（(][A-Za-z0-9ivxIVX]{1,5}[）)])*)*$",
    re.IGNORECASE,
)

TOTAL_ROW_RE = re.compile(
    r"合计|合計|总计|總計|小计|小計|总额|總額|"
    r"\btotal\b|\bsub[- ]?total\b",
    re.IGNORECASE,
)

KEY_SUMMARY_ROW_RE = re.compile(
    r"合计|合計|总计|總計|小计|小計|总额|總額|"
    r"营业收入|營業收入|营业支出|營業支出|营业利润|營業利潤|"
    r"利润总额|利潤總額|净利润|淨利潤|综合收益|綜合收益|"
    r"经营活动产生的现金流量净额|投资活动产生的现金流量净额|筹资活动(?:产生|使用)的现金流量净额|"
    r"现金及现金等价物净增加额|年末现金及现金等价物余额|期末现金及现金等价物余额|"
    r"\btotal\b|\bsub[- ]?total\b|"
    r"operating\s+profit|profit\s+(?:before|for\s+the\s+year)|"
    r"total\s+comprehensive\s+income|"
    r"net\s+cash\s+(?:flows?\s+)?(?:generated\s+from|used\s+in|from)|"
    r"net\s+increase(?:/\(decrease\))?\s+in\s+cash|"
    r"cash\s+and\s+cash\s+equivalents\s+at\s+(?:the\s+)?end",
    re.IGNORECASE,
)

HAS_NUM_TOKEN_RE = re.compile(r"\d")
FIN_NUM_TOKEN_RE = re.compile(r"[-−(（]?\d{1,3}(?:[,，]\d{3})+(?:\.\d+)?[)）]?|[-−(（]?\d+\.\d+[)）]?|\d{3,}")
YEAR_ONLY_RE = re.compile(r"^(?:19|20)\d{2}$")
HEADING_STYLE_RE = re.compile(r"heading|header|标题|標題", re.IGNORECASE)


def p_text(p: ET.Element) -> str:
    parts: list[str] = []
    for elem in p.iter():
        if elem.tag == W + "t" and elem.text:
            parts.append(elem.text)
        elif elem.tag == W + "tab":
            parts.append(" ")
        elif elem.tag == W + "br":
            parts.append("\n")
    return re.sub(r"[ \t]+", " ", "".join(parts)).strip()


def tc_text(tc: ET.Element) -> str:
    lines = [p_text(p) for p in tc.findall("w:p", NS)]
    return " / ".join(line for line in lines if line)


def compact(text: str) -> str:
    return re.sub(r"[\s\u00a0\u200b]+", "", text or "")


@dataclass
class GridStats:
    row_count: int
    col_count: int
    raw_tc_count: int
    nonempty_logical_cells: int
    grid_span_gt1: int
    vmerge_count: int
    matrix: list[list[str]]


def expand_table_grid(tbl: ET.Element) -> GridStats:
    trs = tbl.findall("w:tr", NS)
    raw_tc_count = 0
    grid_span_gt1 = 0
    vmerge_count = 0
    rows_expanded: list[list[str]] = []
    # Track active vMerge anchor text per logical column.
    active_vmerge: dict[int, str] = {}
    max_cols = 0

    for tr in trs:
        col = 0
        row_cells: dict[int, str] = {}
        seen_cols_this_row: set[int] = set()
        for tc in tr.findall("w:tc", NS):
            raw_tc_count += 1
            tcPr = tc.find("w:tcPr", NS)
            gspan = 1
            vm_state: str | None = None
            if tcPr is not None:
                gs_el = tcPr.find("w:gridSpan", NS)
                if gs_el is not None:
                    try:
                        gspan = max(1, int(gs_el.get(W + "val", "1")))
                    except ValueError:
                        gspan = 1
                    if gspan > 1:
                        grid_span_gt1 += 1
                vm_el = tcPr.find("w:vMerge", NS)
                if vm_el is not None:
                    vmerge_count += 1
                    val = vm_el.get(W + "val")
                    vm_state = "restart" if val == "restart" else "continue"
            text = tc_text(tc)
            for offset in range(gspan):
                c_idx = col + offset
                seen_cols_this_row.add(c_idx)
                if vm_state == "continue":
                    row_cells[c_idx] = active_vmerge.get(c_idx, "")
                elif vm_state == "restart":
                    active_vmerge[c_idx] = text
                    row_cells[c_idx] = text
                else:
                    active_vmerge.pop(c_idx, None)
                    row_cells[c_idx] = text
            col += gspan
        # Clear any active vMerge on columns not covered by this row.
        for c_idx in list(active_vmerge):
            if c_idx not in seen_cols_this_row:
                active_vmerge.pop(c_idx, None)
        max_cols = max(max_cols, col)
        row_list = [row_cells.get(i, "") for i in range(col)]
        rows_expanded.append(row_list)

    # Pad to rectangular matrix.
    matrix = [r + [""] * (max_cols - len(r)) for r in rows_expanded]
    nonempty = sum(1 for r in matrix for cell in r if cell.strip())
    return GridStats(
        row_count=len(trs),
        col_count=max_cols,
        raw_tc_count=raw_tc_count,
        nonempty_logical_cells=nonempty,
        grid_span_gt1=grid_span_gt1,
        vmerge_count=vmerge_count,
        matrix=matrix,
    )


def parse_styles(zf: zipfile.ZipFile) -> dict[str, dict[str, Any]]:
    if "word/styles.xml" not in zf.namelist():
        return {}
    root = ET.fromstring(zf.read("word/styles.xml"))
    raw: dict[str, dict[str, Any]] = {}
    for st in root.findall("w:style", NS):
        sid = st.get(W + "styleId", "")
        name_el = st.find("w:name", NS)
        sname = name_el.get(W + "val", "") if name_el is not None else ""
        based_el = st.find("w:basedOn", NS)
        based_on = based_el.get(W + "val", "") if based_el is not None else ""
        pPr = st.find("w:pPr", NS)
        ol = None
        has_num = False
        if pPr is not None:
            ol_el = pPr.find("w:outlineLvl", NS)
            if ol_el is not None:
                ol = ol_el.get(W + "val")
            np_el = pPr.find("w:numPr", NS)
            if np_el is not None:
                nid = np_el.find("w:numId", NS)
                if nid is not None and nid.get(W + "val", "0") != "0":
                    has_num = True
        raw[sid] = {
            "name": sname,
            "based_on": based_on,
            "outline_lvl": ol,
            "has_num": has_num,
        }

    resolved: dict[str, dict[str, Any]] = {}
    for sid in raw:
        ol = None
        has_num = False
        names: list[str] = []
        cur = sid
        seen: set[str] = set()
        while cur and cur in raw and cur not in seen:
            seen.add(cur)
            info = raw[cur]
            names.append(info["name"])
            if ol is None and info["outline_lvl"] is not None:
                ol = info["outline_lvl"]
            if not has_num and info["has_num"]:
                has_num = True
            cur = info["based_on"]
        resolved[sid] = {
            "name": raw[sid]["name"],
            "is_heading_name": any(HEADING_STYLE_RE.search(n) for n in names if n),
            "outline_lvl": ol,
            "has_num": has_num,
        }
    return resolved


def resolve_header_map(zf: zipfile.ZipFile) -> tuple[dict[str, str], list[str], dict[str, str]]:
    """Return (rid->zip_path, all_header_parts, header_part->preview_text)."""
    all_headers = sorted(
        n for n in zf.namelist()
        if re.fullmatch(r"word/header\d+\.xml", n)
    )
    previews: dict[str, str] = {}
    for part in all_headers:
        root = ET.fromstring(zf.read(part))
        lines = [p_text(p) for p in root.iter(W + "p")]
        lines = [line for line in lines if line]
        previews[part] = " | ".join(lines)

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


def is_financial_amount_cell(text: str) -> bool:
    """Return True if a cell looks like a numeric financial amount (not a date/period/label)."""
    raw = (text or "").strip()
    if not raw:
        return False
    if PERIOD_TEXT_RE.search(raw):
        return False
    c = compact(raw)
    if YEAR_ONLY_RE.fullmatch(c):
        return False
    return bool(re.fullmatch(r"[-−(（]?\d{1,3}(?:[,，]\d{3})+(?:\.\d+)?[)）]?|[-−(（]?\d+\.\d+[)）]?|[-−(（]?\d{3,}[)）]?", c))


def table_is_numeric(grid: GridStats) -> bool:
    fin_hits = sum(1 for row in grid.matrix for cell in row if is_financial_amount_cell(cell))
    return fin_hits >= 2


def table_has_total_row(grid: GridStats) -> bool:
    for row in grid.matrix:
        # Check first 2 non-empty cells as label candidates.
        nonempty = [c for c in row if c.strip()][:2]
        if any(TOTAL_ROW_RE.search(c) for c in nonempty):
            return True
    return False


def table_has_total_col(grid: GridStats) -> bool:
    header_rows = grid.matrix[: min(4, len(grid.matrix))]
    for row in header_rows:
        for cell in row:
            if not cell.strip():
                continue
            if TOTAL_ROW_RE.search(cell):
                # Exclude rows that are actually data total rows (contain numeric amounts).
                has_amt = any(is_financial_amount_cell(x) for x in row)
                if not has_amt:
                    return True
    return False


def detect_note_columns(grid: GridStats) -> list[tuple[int, str]]:
    """Return list of (col_idx, header_text) for explicit note-reference columns."""
    header_scan = min(4, len(grid.matrix))
    found: dict[int, str] = {}
    for r in range(header_scan):
        row = grid.matrix[r]
        # Skip rows containing financial amounts (data rows).
        if any(is_financial_amount_cell(c) for c in row):
            continue
        for c_idx, cell in enumerate(row):
            c = compact(cell)
            if c and NOTE_HEADER_RE.fullmatch(c):
                found[c_idx] = cell.strip()
    return sorted(found.items())


def count_key_summary_rows(grid: GridStats) -> int:
    count = 0
    for row in grid.matrix:
        nonempty = [c for c in row if c.strip()]
        if not nonempty:
            continue
        if KEY_SUMMARY_ROW_RE.search(nonempty[0]):
            count += 1
    return count


def first_header_preview(grid: GridStats) -> str:
    for row in grid.matrix[:3]:
        vals = [c.strip()[:28] for c in row if c.strip()]
        if vals:
            return " | ".join(vals[:6])
    return ""


def is_signature_table(grid: GridStats) -> bool:
    if grid.row_count > 3:
        return False
    joined = " ".join(c for r in grid.matrix for c in r if c.strip())
    return bool(SIGNATURE_RE.search(joined))


def extract_note_refs_from_table(
    grid: GridStats,
    note_cols: list[tuple[int, str]],
) -> tuple[list[str], Counter[str]]:
    refs: list[str] = []
    patterns: Counter[str] = Counter()
    header_rows = min(3, len(grid.matrix))
    # Find first data row index (row with financial amount value or after header rows).
    start_row = 0
    for r_idx, row in enumerate(grid.matrix):
        if any(is_financial_amount_cell(c) for c in row):
            start_row = r_idx
            break
    else:
        start_row = header_rows

    for c_idx, hdr in note_cols:
        hdr_compact = compact(hdr)
        chap_match = re.fullmatch(r"(?:附注|附註|注|註)([一二三四五六七八九十百]+)", hdr_compact)
        chapter_prefix = chap_match.group(1) if chap_match else ""
        for r_idx in range(start_row, len(grid.matrix)):
            row = grid.matrix[r_idx]
            if c_idx >= len(row):
                continue
            raw = row[c_idx].strip()
            if not raw:
                continue
            val_compact = compact(raw)
            if NOTE_HEADER_RE.fullmatch(val_compact):
                continue
            if not NOTE_REF_VALUE_RE.fullmatch(val_compact):
                continue
            if "/" in val_compact:
                patterns["slash_dual_scope"] += 1
            elif chapter_prefix:
                patterns["chapter_prefix_relative"] += 1
            elif "(" in val_compact or "（" in val_compact:
                patterns["paren_subnote"] += 1
            else:
                patterns["plain_number"] += 1
            token = f"{chapter_prefix}.{val_compact}" if (chapter_prefix and "/" not in val_compact and not val_compact.startswith(chapter_prefix)) else val_compact
            refs.append(token)
    return refs, patterns


@dataclass
class MainTableInfo:
    tbl_no: int
    region_hint: str
    header_or_heading: str
    rows: int
    cols: int
    header_preview: str
    note_col_headers: list[str]
    note_ref_count: int
    summary_row_count: int


@dataclass
class DocReport:
    filename: str
    body_paras: int = 0
    nonempty_paras: int = 0
    top_tables: int = 0
    nested_tables: int = 0
    total_rows: int = 0
    raw_tc_cells: int = 0
    nonempty_logical_cells: int = 0
    grid_span_gt1: int = 0
    vmerge_count: int = 0
    total_header_parts: int = 0
    active_header_parts: int = 0
    zombie_headers: list[tuple[str, str]] = field(default_factory=list)
    direct_numpr_paras: int = 0
    style_numpr_paras: int = 0
    outline_lvl_paras: int = 0
    heading_style_paras: int = 0
    audit_or_cover_tables: int = 0
    main_tables: list[MainTableInfo] = field(default_factory=list)
    note_tables_total: int = 0
    note_tables_numeric: int = 0
    note_tables_non_numeric: int = 0
    note_tables_with_total_row: int = 0
    note_tables_with_total_col: int = 0
    note_ref_cells: int = 0
    unique_note_refs: list[str] = field(default_factory=list)
    note_ref_patterns: Counter[str] = field(default_factory=Counter)
    note_col_headers_seen: list[str] = field(default_factory=list)


def parse_even_odd_headers(zf: zipfile.ZipFile) -> bool:
    if "word/settings.xml" not in zf.namelist():
        return False
    root = ET.fromstring(zf.read("word/settings.xml"))
    el = root.find("w:evenAndOddHeaders", NS)
    if el is None:
        return False
    val = el.get(W + "val")
    return val is None or val not in {"0", "false", "off"}


def analyze_docx(path: Path) -> DocReport:
    report = DocReport(filename=path.name)
    with zipfile.ZipFile(path) as zf:
        styles = parse_styles(zf)
        even_odd = parse_even_odd_headers(zf)
        rid_to_part, all_headers, header_previews = resolve_header_map(zf)
        report.total_header_parts = len(all_headers)

        doc = ET.fromstring(zf.read("word/document.xml"))
        body = doc.find("w:body", NS)
        if body is None:
            return report

        all_tbls = doc.findall(".//w:tbl", NS)
        top_tbls = body.findall("w:tbl", NS)
        report.top_tables = len(top_tbls)
        report.nested_tables = len(all_tbls) - len(top_tbls)

        # Group body children into OOXML sections so we bind active headers accurately.
        sections: list[tuple[ET.Element | None, list[ET.Element]]] = []
        cur_blocks: list[ET.Element] = []
        for child in body:
            if child.tag == W + "sectPr":
                continue
            cur_blocks.append(child)
            if child.tag == W + "p":
                pPr = child.find("w:pPr", NS)
                if pPr is not None:
                    sp = pPr.find("w:sectPr", NS)
                    if sp is not None:
                        sections.append((sp, cur_blocks))
                        cur_blocks = []
        body_sectPr = body.find("w:sectPr", NS)
        if cur_blocks or body_sectPr is not None:
            sections.append((body_sectPr, cur_blocks))

        active_parts_used: set[str] = set()
        prev_default_header = ""
        area = "audit_or_cover"
        seen_main_table = False
        last_heading = ""
        tbl_no = 0
        seen_note_refs: list[str] = []
        seen_note_refs_set: set[str] = set()
        seen_note_col_hdrs: list[str] = []
        prev_main_note_cols: list[tuple[int, str]] = []
        prev_main_col_count = 0
        prev_main_tbl_no = -99

        for sectPr, blocks in sections:
            sect_header = ""
            if sectPr is not None:
                title_pg = sectPr.find("w:titlePg", NS) is not None
                by_type: dict[str, str] = {}
                for hr in sectPr.findall("w:headerReference", NS):
                    htype = hr.get(W + "type", "default")
                    rid = hr.get(R + "id", "")
                    part = rid_to_part.get(rid, "")
                    if not part:
                        continue
                    # Only treat active header types as used (even only if evenAndOddHeaders enabled).
                    if htype == "default" or (htype == "first" and title_pg) or (htype == "even" and even_odd):
                        active_parts_used.add(part)
                    if htype not in by_type:
                        by_type[htype] = part
                # Prefer non-empty default, then first (if titlePg), then any non-empty referenced header.
                chosen_text = ""
                for candidate_type in ("default", "first", "even"):
                    if candidate_type == "even" and not even_odd:
                        continue
                    if candidate_type == "first" and not title_pg:
                        continue
                    part = by_type.get(candidate_type, "")
                    if part and header_previews.get(part, "").strip():
                        chosen_text = header_previews[part]
                        break
                sect_header = chosen_text if chosen_text else prev_default_header
            else:
                sect_header = prev_default_header
            prev_default_header = sect_header

            # Update area from active section header.
            if sect_header and NOTE_AREA_RE.search(sect_header) and seen_main_table:
                area = "notes"
            elif sect_header and MAIN_STMT_RE.search(sect_header) and area != "notes":
                area = "main"

            for block in blocks:
                if block.tag == W + "p":
                    report.body_paras += 1
                    txt = p_text(block)
                    pPr = block.find("w:pPr", NS)
                    sid = ""
                    direct_num = False
                    direct_ol = None
                    if pPr is not None:
                        ps = pPr.find("w:pStyle", NS)
                        if ps is not None:
                            sid = ps.get(W + "val", "")
                        np = pPr.find("w:numPr", NS)
                        if np is not None:
                            nid = np.find("w:numId", NS)
                            if nid is not None and nid.get(W + "val", "0") != "0":
                                direct_num = True
                        ol_el = pPr.find("w:outlineLvl", NS)
                        if ol_el is not None:
                            direct_ol = ol_el.get(W + "val")
                    s_info = styles.get(sid, {})
                    if txt:
                        report.nonempty_paras += 1
                        if direct_num:
                            report.direct_numpr_paras += 1
                        elif s_info.get("has_num"):
                            report.style_numpr_paras += 1
                        eff_ol = direct_ol if direct_ol is not None else s_info.get("outline_lvl")
                        if eff_ol is not None:
                            report.outline_lvl_paras += 1
                        if s_info.get("is_heading_name"):
                            report.heading_style_paras += 1

                        is_sentence = txt.endswith(("。", "；", ";")) or len(txt) > 65
                        if len(txt) <= 80:
                            compact_t = compact(txt)
                            if seen_main_table and NOTE_START_HEADING_RE.search(compact_t):
                                area = "notes"
                                last_heading = txt
                            elif area != "notes" and MAIN_STMT_RE.search(txt) and not is_sentence:
                                area = "main"
                                last_heading = txt
                            elif not is_sentence and (eff_ol is not None or s_info.get("is_heading_name")):
                                last_heading = txt

                elif block.tag == W + "tbl":
                    tbl_no += 1
                    grid = expand_table_grid(block)
                    report.total_rows += grid.row_count
                    report.raw_tc_cells += grid.raw_tc_count
                    report.nonempty_logical_cells += grid.nonempty_logical_cells
                    report.grid_span_gt1 += grid.grid_span_gt1
                    report.vmerge_count += grid.vmerge_count

                    if area == "main" and not is_signature_table(grid) and grid.row_count >= 5:
                        seen_main_table = True
                        note_cols = detect_note_columns(grid)
                        inherited = False
                        if (
                            not note_cols
                            and prev_main_note_cols
                            and tbl_no == prev_main_tbl_no + 1
                            and grid.col_count == prev_main_col_count
                        ):
                            note_cols = prev_main_note_cols
                            inherited = True
                        refs, pats = extract_note_refs_from_table(grid, note_cols)
                        report.note_ref_cells += len(refs)
                        report.note_ref_patterns.update(pats)
                        for _, hdr in note_cols:
                            if hdr not in seen_note_col_hdrs:
                                seen_note_col_hdrs.append(hdr)
                        for ref in refs:
                            if ref not in seen_note_refs_set:
                                seen_note_refs_set.add(ref)
                                seen_note_refs.append(ref)
                        report.main_tables.append(
                            MainTableInfo(
                                tbl_no=tbl_no,
                                region_hint=area,
                                header_or_heading=(
                                    sect_header if MAIN_STMT_RE.search(sect_header) else last_heading
                                )[:70],
                                rows=grid.row_count,
                                cols=grid.col_count,
                                header_preview=first_header_preview(grid),
                                note_col_headers=[
                                    f"{hdr}(继承)" if inherited else hdr
                                    for _, hdr in note_cols
                                ],
                                note_ref_count=len(refs),
                                summary_row_count=count_key_summary_rows(grid),
                            )
                        )
                        prev_main_note_cols = note_cols
                        prev_main_col_count = grid.col_count
                        prev_main_tbl_no = tbl_no
                    elif area == "notes":
                        report.note_tables_total += 1
                        if table_is_numeric(grid):
                            report.note_tables_numeric += 1
                            if table_has_total_row(grid):
                                report.note_tables_with_total_row += 1
                            if table_has_total_col(grid):
                                report.note_tables_with_total_col += 1
                        else:
                            report.note_tables_non_numeric += 1
                    else:
                        report.audit_or_cover_tables += 1

        report.active_header_parts = len(active_parts_used)
        report.zombie_headers = [
            (Path(part).name, header_previews[part][:80])
            for part in all_headers
            if part not in active_parts_used and header_previews[part]
        ]
        report.unique_note_refs = seen_note_refs
        report.note_col_headers_seen = seen_note_col_hdrs
    return report


def render_markdown(reports: list[DocReport]) -> str:
    lines: list[str] = [
        "# 4 份 Word 年报客观真值盘点基线（纯 OOXML）",
        "",
        "- 生成方式：`python3 tools/v2_word_ground_truth.py --input-dir 年报/word --output docs/v2/02-4份Word真值盘点基线.md`",
        "- 依赖说明：纯 Python 标准库（`zipfile` + `xml.etree.ElementTree`），**零依赖 `audit_core`**，纯通用 OOXML 规则。",
        "- 用途：作为 V2 重构 Phase 1~4 的客观抽取与核对分母参考，彻底独立于旧版 V1（DeepSeek）结果。",
        "",
        "## 一、文档物理结构总览",
        "",
        "| 文档 | 正文段落 | 顶层表 | 嵌套表 | 总行数 | 原始 `<w:tc>` | 非空逻辑格 | `gridSpan>1` | `vMerge` | 页眉部件(生效/总) | 直接 `numPr` | 样式 `numPr` | `outlineLvl` | Heading样式 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    tot = Counter()
    for r in reports:
        lines.append(
            f"| {r.filename} | {r.body_paras} | {r.top_tables} | {r.nested_tables} | "
            f"{r.total_rows} | {r.raw_tc_cells} | {r.nonempty_logical_cells} | "
            f"{r.grid_span_gt1} | {r.vmerge_count} | {r.active_header_parts}/{r.total_header_parts} | "
            f"{r.direct_numpr_paras} | {r.style_numpr_paras} | {r.outline_lvl_paras} | {r.heading_style_paras} |"
        )
        for k in (
            "body_paras", "top_tables", "nested_tables", "total_rows", "raw_tc_cells",
            "nonempty_logical_cells", "grid_span_gt1", "vmerge_count", "active_header_parts",
            "total_header_parts", "direct_numpr_paras", "style_numpr_paras",
            "outline_lvl_paras", "heading_style_paras", "audit_or_cover_tables",
            "note_tables_total", "note_tables_numeric", "note_tables_non_numeric",
            "note_tables_with_total_row", "note_tables_with_total_col", "note_ref_cells",
        ):
            tot[k] += getattr(r, k)
        tot["main_tables"] += len(r.main_tables)
        tot["unique_refs"] += len(r.unique_note_refs)

    lines.append(
        f"| **合计** | **{tot['body_paras']}** | **{tot['top_tables']}** | **{tot['nested_tables']}** | "
        f"**{tot['total_rows']}** | **{tot['raw_tc_cells']}** | **{tot['nonempty_logical_cells']}** | "
        f"**{tot['grid_span_gt1']}** | **{tot['vmerge_count']}** | **{tot['active_header_parts']}/{tot['total_header_parts']}** | "
        f"**{tot['direct_numpr_paras']}** | **{tot['style_numpr_paras']}** | **{tot['outline_lvl_paras']}** | **{tot['heading_style_paras']}** |"
    )

    lines.extend([
        "",
        "## 二、区域与表格分布总览",
        "",
        "| 文档 | 审计/封面/签字表 | 主表物理表 | 附注表(总) | 附注数值表 | 附注非数值表 | 附注含纵向合计/小计表 | 附注含横向合计/小计表 | 主表注号格 | 主表唯一注号 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for r in reports:
        lines.append(
            f"| {r.filename} | {r.audit_or_cover_tables} | {len(r.main_tables)} | "
            f"{r.note_tables_total} | {r.note_tables_numeric} | {r.note_tables_non_numeric} | "
            f"{r.note_tables_with_total_row} | {r.note_tables_with_total_col} | "
            f"{r.note_ref_cells} | {len(r.unique_note_refs)} |"
        )
    lines.append(
        f"| **合计** | **{tot['audit_or_cover_tables']}** | **{tot['main_tables']}** | "
        f"**{tot['note_tables_total']}** | **{tot['note_tables_numeric']}** | **{tot['note_tables_non_numeric']}** | "
        f"**{tot['note_tables_with_total_row']}** | **{tot['note_tables_with_total_col']}** | "
        f"**{tot['note_ref_cells']}** | **{tot['unique_refs']}** |"
    )

    lines.extend(["", "## 三、逐文档主表清单、残留页眉与注号样本", ""])
    for r in reports:
        lines.append(f"### {r.filename}")
        lines.append("")
        if r.zombie_headers:
            lines.append(f"- **未被引用的残留页眉（僵尸部件）**：{len(r.zombie_headers)} 个")
            for name, preview in r.zombie_headers[:10]:
                lines.append(f"  - `{name}`: {preview}")
        else:
            lines.append("- **未被引用的残留页眉（僵尸部件）**：0 个")

        pat_str = ", ".join(f"`{k}`={v}" for k, v in r.note_ref_patterns.most_common()) or "无"
        hdr_str = ", ".join(f"`{h}`" for h in r.note_col_headers_seen) or "无"
        lines.append(f"- **主表注号列头**：{hdr_str}")
        lines.append(f"- **主表注号形态分布**：{pat_str}")
        lines.append(f"- **主表唯一注号清单（共 {len(r.unique_note_refs)} 个）**：")
        if r.unique_note_refs:
            lines.append("  `" + "`, `".join(r.unique_note_refs) + "`")
        else:
            lines.append("  （无）")
        lines.append("")
        lines.append("| 物理表# | 生效页眉 / 就近标题 | 行×列 | 首行表头摘要 | 注号列头 | 注号格数 | 关键汇总行数 |")
        lines.append("| ---: | --- | --- | --- | --- | ---: | ---: |")
        for mt in r.main_tables:
            hdrs = ", ".join(mt.note_col_headers) if mt.note_col_headers else "—"
            safe_title = (mt.header_or_heading or "—").replace("|", "\\|")
            safe_preview = (mt.header_preview or "—").replace("|", "\\|")
            lines.append(
                f"| #{mt.tbl_no:03d} | {safe_title} | {mt.rows}×{mt.cols} | "
                f"{safe_preview} | {hdrs} | {mt.note_ref_count} | {mt.summary_row_count} |"
            )
        lines.append("")

    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Pure OOXML ground truth inventory for Word DOCX reports")
    parser.add_argument("--input-dir", required=True, help="Directory containing .docx files")
    parser.add_argument("--output", required=True, help="Output Markdown path")
    args = parser.parse_args()

    input_dir = Path(args.input_dir)
    files = sorted(p for p in input_dir.glob("*.docx") if not p.name.startswith("~$"))
    if not files:
        raise SystemExit(f"No .docx files found in {input_dir}")

    reports = [analyze_docx(p) for p in files]
    md = render_markdown(reports)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    print(f"Wrote ground truth report for {len(reports)} documents to {out_path}")


if __name__ == "__main__":
    main()
