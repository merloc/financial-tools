"""Pure-deterministic vector PDF adapter producing format-agnostic UDM DocumentModel.

Zero issuer-specific hardcoding. Built for borderless three-line financial tables
common in annual reports across Chinese/HK/IFRS publishers:
- Stage P1: Financial-report window detection via PDF TOC + main-statement anchor.
- Stage P2: Running header/footer denoising + ``origin_y`` baseline row clustering.
- Stage P3: Vector horizontal-rule extraction (incl. double bottoms) + table segmentation.
- Stage P4: Two-tier column grid reconstruction (segmented rules > numeric x1 anchors),
            multi-level header colspan inference, wrapped-label folding, style mapping.
- Stage P5: Standard ``DocumentModel`` stream reusing the full V2 structure & L1/L2/L3 engines.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from audit_v2.adapters.docx_reader import detect_currency_unit
from audit_v2.structure.text_utils import to_simplified_chars
from audit_v2.models.udm import (
    CellStyle,
    DocumentModel,
    ExtractionAudit,
    GridCell,
    ParagraphBlock,
    RawTable,
    SectionInfo,
)

# ---------------------------------------------------------------------------
# Generic regexes (issuer-neutral, bilingual)
# ---------------------------------------------------------------------------
_FIN_TOC_START_RE = re.compile(
    r"财务报告|财务报表|财务会计(?:报告|信息)|审计报告|独立核数师报告|"
    r"合并财务状况表|综合财务状况表|合并利润表|综合损益表|财务报表及附注|"
    r"financial\s+statements|independent\s+auditor",
    re.IGNORECASE,
)
_FIN_TOC_END_RE = re.compile(
    r"备查文件|释义|公司资料|5年财务概要|五年财务概要|财务概要|内涵价值补充资料|内含价值补充资料|"
    r"documents?\s+available\s+for\s+inspection|definitions|corporate\s+information|"
    r"five[- ]year\s+financial\s+summary|embedded\s+value",
    re.IGNORECASE,
)
_AUDITOR_START_RE = re.compile(
    r"^(?:独立核数师报告|审计报告|independent\s+auditor['’]?s?\s+report)$",
    re.IGNORECASE,
)
_NON_FIN_END_BANNER_RE = re.compile(
    r"^(?:内涵价值补充资料|内含价值补充资料|内涵价值补充资料的独立核数师报告|内含价值补充资料的独立核数师报告|"
    r"5年财务概要|五年财务概要|释义|备查文件)$",
    re.IGNORECASE,
)
_SUMMARY_VAR_HDR_RE = re.compile(r"变动[（(]实质汇率[)）]|变动[（(]固定汇率[)）]|%\s*change", re.IGNORECASE)
_BS_BODY_MARKER_RE = re.compile(
    r"货币资金|现金及|资产总计|总资产|负债合计|定期存款|金融投资|cash\s+and\s+cash|total\s+assets",
    re.IGNORECASE,
)
_DOT_LEADER_RE = re.compile(r"[.·…]{4,}")
_MAIN_TITLE_RE = re.compile(
    r"^(?:[（(][一二三四五六七八九十]+[)）]\s*)?"
    r"(?:(?:\d{4}\s*年\s*(?:\d{1,2}\s*月\s*\d{1,2}\s*日|度))?\s*)?"
    r"(?:合并及公司|合并及母公司|合并及银行|合并|综合|公司|母公司|银行)?"
    r"(?:资产负债表|财务状况表|利润表|损益表|收入表|损益及其他综合收益表|全面收益表|全面收入表|综合收益表|股东权益变动表|所有者权益变动表|权益变动表|现金流量表)"
    r"(?:\s*[（(]续[)）])?$"
    r"|^(?:consolidated\s+)?(?:balance\s+sheet|statement\s+of\s+(?:financial\s+position|profit\s+or\s+loss(?:\s+and\s+other\s+comprehensive\s+income)?|comprehensive\s+income|changes\s+in\s+equity|cash\s+flows))",
    re.IGNORECASE,
)
_NOTE_SECTION_BANNER_RE = re.compile(
    r"财务报表附注|财务报表主要项目附注|notes?\s+to\s+(?:the\s+)?(?:consolidated\s+)?financial\s+statements",
    re.IGNORECASE,
)
_GROUP_HEADER_HINT_RE = re.compile(
    r"归属于母公司|合并|公司|本集团|本公司|本行|集团|20\d{2}|consolidated|group|company|equity\s+attributable",
    re.IGNORECASE,
)
_TRAILING_TOTAL_RE = re.compile(r"^(?:减|加)\s*[：:]|合计|总计|小计|^(?:其中)\s*[：:]")
_UNIT_LINE_RE = re.compile(
    r"金额单位|除特别注明外|除另有说明外|人民币(?:百万元|万元|千元|亿元|元)|"
    r"以港元列示|以美元列示|以人民币列示|"
    r"expressed\s+in\s+(?:hong\s+kong\s+dollars?|u\.?s\.?\s+dollars?|renminbi)|"
    r"in\s+(?:rmb|hkd|usd)\s*(?:millions?|thousands?)",
    re.IGNORECASE,
)
_PAGE_UNIT_DETECT_RE = re.compile(
    r"金额单位|除特别注明外|除另有说明外|人民币(?:百万元|万元|千元|亿元|元)|"
    r"百万美元|百万港元|千美元|千港元|以港元列示|以美元列示|以人民币列示|"
    r"expressed\s+in\s+(?:hong\s+kong\s+dollars?|u\.?s\.?\s+dollars?|renminbi)|"
    r"in\s+(?:rmb|hkd|usd)\s*(?:millions?|thousands?)|\$['’]000",
    re.IGNORECASE,
)
_FOOTNOTE_SIGN_RE = re.compile(
    r"^(?:后附财务报表附注|法定代表人|董事长|主管会计工作|总精算师|会计机构负责人|财务负责人|"
    r"the\s+accompanying\s+notes)",
    re.IGNORECASE,
)
_CONTINUATION_TAIL_RE = re.compile(r"[（(]\s*续\s*[)）]\s*$|[(（]continued[)）]\s*$", re.IGNORECASE)
_PAGE_NUM_ONLY_RE = re.compile(r"^\s*[-–—]?\s*\d{1,4}\s*[-–—]?\s*$")
_NUM_CELL_RE = re.compile(
    r"^[（(]?\s*[-−+]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*%?\s*[)）]?$"
    r"|^[–—\-－]+$"
    r"|^不适用$|^N/?A$",
    re.IGNORECASE,
)
_NOTE_REF_NUM_RE = re.compile(r"^\d{1,3}(?:\(\d{1,2}\))?(?:/\d{1,3}(?:\(\d{1,2}\))?)?$")
_BOLD_FONT_RE = re.compile(r"bold|bol\b|black|heavy|medi|semi|-65|-75|-85|w6|w7|w8", re.IGNORECASE)
_WS_TRANS = str.maketrans({"\uffa0": " ", "\u00a0": " ", "\u3000": " ", "\u200b": "", "\ufeff": ""})

_NON_WRAP_PREV_RE = re.compile(
    r"(?:[：:]\s*$|^资产$|^负债$|^股东权益$|^所有者权益$|^原值$|^原价$|^成本$|"
    r"^净额$|^净值$|^累计折旧|^累计摊销|^减值准备|^账面价值$|^账面净值$|^其中[：:]?$|^包括|"
    r"^[一二三四五六七八九十]+[、.．]|^加[：:]|^减[：:]|合计$|总计$|小计$|其他综合收益$|"
    r"综合收益总额$|全面收益总额$|total\s+comprehensive\s+income$|"
    r"^assets$|^liabilities$|^equity$|^total\b|^cost$)",
    re.IGNORECASE,
)

# Headings that must remain standalone ParagraphBlocks for outline.py.
_STANDALONE_HEADING_RE = re.compile(
    r"^(?:[一二三四五六七八九十百]+[、.．]\s*\S|"
    r"\d{1,3}(?:\.\d{1,2}){0,3}[.、．]\s*\S|"
    r"[（(]\s*(?:\d{1,2}|[a-zA-Z]|[一二三四五六七八九十]{1,3})\s*[)）]\s*\S|"
    r"\d{4}年度财务报表附注)",
    re.IGNORECASE,
)
_HEADER_KEYWORD_RE = re.compile(
    r"项目|资产|负债|权益|附注|注释|金额|余额|合计|总计|小计|20\d{2}年|20\d{2}年度|"
    r"占比|比例|利率|汇率|币种|原币|折合人民币|人民币|性质|期间|期限|年初|年末|期初|期末|本年|上年|当期|上期|"
    r"原值|折旧|摊销|减值|变动|增减|其他|"
    r"百万美元|百万港元|千美元|千港元|\$['’]000|千元|百万元|万元|总额|溢利|开支|收入|费用|储备|公允价值|公平值|"
    r"notes?|items?|total|balance|20\d{2}|december|january|amount|cost|carrying|"
    r"profit|equity|revenue|expense|reserve|fair\s+value",
    re.IGNORECASE,
)
_FOOTNOTE_SUP_TOKEN_RE = re.compile(r"^[（(]\d{1,2}[)）]$")
_BILINGUAL_HEADING_BREAK_RE = re.compile(
    r"^(\d{1,3})\s+[A-Z][A-Za-z0-9\s,&'’/\-()]{2,80}\s+\1\s+[\u3400-\u9fff]"
)
_LEADIN_END_RE = re.compile(r"(?:如下|包括|呈列为|列示如下|明细如下|below|follows)[：:]\s*$", re.IGNORECASE)
_EN_PROSE_END_RE = re.compile(r"[a-z]{2,}\.\s*$")
_EN_ABBREV_END_RE = re.compile(r"\b(?:no|ltd|co|inc|etc)\.\s*$", re.IGNORECASE)
_REPEATED_TABLE_HDR_RE = re.compile(
    r"截至20\d{2}|于20\d{2}|20\d{2}\s*年|百万美元|百万港元|\$['’]000|千元|百万元|"
    r"year\s+ended|at\s+31\s+december|(?:如下|包括|呈列为|列示如下|below|follows)[：:]\s*$",
    re.IGNORECASE,
)


def _display_width(text: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def _is_footnote_marker_row(vr: VisualRow) -> bool:
    if not vr.tokens:
        return False
    return all(
        _FOOTNOTE_SUP_TOKEN_RE.match(t.text.strip()) and t.font_size <= 7.5
        for t in vr.tokens
    )


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", to_simplified_chars((s or "").translate(_WS_TRANS))).strip()


def _is_bold_span(font_name: str, flags: int) -> bool:
    if flags & 16:
        return True
    return bool(_BOLD_FONT_RE.search(font_name or ""))


def _is_numeric_like(text: str) -> bool:
    t = text.replace(" ", "")
    return bool(t and _NUM_CELL_RE.match(t))


# ---------------------------------------------------------------------------
# Internal geometric structures
# ---------------------------------------------------------------------------
@dataclass
class LineToken:
    x0: float
    x1: float
    text: str
    bold: bool
    font_size: float
    y0: float
    y1: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2.0


@dataclass
class VisualRow:
    origin_y: float
    y0: float
    y1: float
    tokens: list[LineToken] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(t.text for t in self.tokens if t.text).strip()

    @property
    def bold(self) -> bool:
        return bool(self.tokens) and all(t.bold for t in self.tokens if t.text)

    @property
    def max_font(self) -> float:
        return max((t.font_size for t in self.tokens), default=0.0)


@dataclass
class HLineBand:
    y: float
    segments: list[tuple[float, float]]
    is_double: bool = False

    @property
    def x0(self) -> float:
        return min(s[0] for s in self.segments)

    @property
    def x1(self) -> float:
        return max(s[1] for s in self.segments)

    @property
    def merged_segments(self) -> list[tuple[float, float]]:
        segs = sorted(self.segments)
        out: list[tuple[float, float]] = []
        for a, b in segs:
            if out and a - out[-1][1] <= 3.5:
                out[-1] = (out[-1][0], max(out[-1][1], b))
            else:
                out.append((a, b))
        return out

    @property
    def total_width(self) -> float:
        return sum(b - a for a, b in self.merged_segments)

    def covers(self, col_x0: float, col_x1: float) -> bool:
        cw = max(1.0, col_x1 - col_x0)
        for a, b in self.segments:
            ov = min(b, col_x1) - max(a, col_x0)
            if ov >= cw * 0.45:
                return True
        return False


# ---------------------------------------------------------------------------
# Stage P1: Financial report window detection
# ---------------------------------------------------------------------------
def _locate_financial_window(doc: pymupdf.Document) -> tuple[int, int]:
    """Return 0-based inclusive (start_idx, end_idx) for the financial report section."""
    n = len(doc)
    if n == 0:
        return 0, -1
    start_idx: int | None = None
    end_idx = n - 1
    toc = doc.get_toc() or []
    for lvl, title, page_no in toc:
        pidx = max(0, min(n - 1, int(page_no) - 1))
        t_clean = _norm_text(title)
        if start_idx is None and _FIN_TOC_START_RE.search(t_clean):
            start_idx = pidx
        elif start_idx is not None and lvl == 1 and pidx > start_idx + 2 and _FIN_TOC_END_RE.search(t_clean):
            end_idx = pidx - 1
            break

    if start_idx is None:
        # Fallback for PDFs without bookmarks: distinguish formal audited statements
        # from management-discussion IFRS summary tables.
        auditor_starts: list[int] = []
        bs_pages: list[tuple[int, bool]] = []
        title_pages: list[int] = []
        for i in range(n):
            raw_txt = doc[i].get_text("text")
            if _DOT_LEADER_RE.search(raw_txt):
                continue
            txt_simp = to_simplified_chars(raw_txt)
            top_lines = [_norm_text(line) for line in txt_simp.splitlines()[:25]]
            nonempty_top = [ln for ln in top_lines if ln]
            head15 = nonempty_top[:15]
            head15_join = " ".join(head15)
            if (
                any(_AUDITOR_START_RE.match(ln) for ln in head15)
                and not re.search(r"内涵价值|内含价值|审阅报告|embedded\s+value", head15_join, re.IGNORECASE)
            ):
                auditor_starts.append(i)
            has_main_title = any(
                0 < len(ln) <= 45 and not re.search(r"[。；，]", ln) and _MAIN_TITLE_RE.match(ln)
                for ln in nonempty_top[:18]
            )
            if has_main_title:
                title_pages.append(i)
            if has_main_title and _BS_BODY_MARKER_RE.search(txt_simp):
                has_note_col = any(
                    re.fullmatch(r"(?:附注|notes?)", ln, re.IGNORECASE) for ln in nonempty_top
                ) and not bool(_SUMMARY_VAR_HDR_RE.search(txt_simp[:500]))
                bs_pages.append((i, has_note_col))

        # Priority 1: first formal main statement immediately after an Independent Auditor's Report.
        for aud_p in auditor_starts:
            nearby_bs = [bp for bp in bs_pages if aud_p < bp[0] <= aud_p + 20]
            if not nearby_bs:
                continue
            target_bs = next((bp[0] for bp in nearby_bs if bp[1]), nearby_bs[0][0])
            post_titles = [tp for tp in title_pages if aud_p < tp <= target_bs]
            start_idx = post_titles[0] if post_titles else target_bs
            break

        # Priority 2: formal balance sheet with explicit note-ref column.
        if start_idx is None:
            noted_bs = [bp[0] for bp in bs_pages if bp[1]]
            if noted_bs:
                start_idx = max(0, noted_bs[0] - 6)
            elif bs_pages:
                start_idx = max(0, bs_pages[0][0] - 6)

        # Truncate trailing non-statutory sections (e.g. Embedded Value supplementary report).
        if start_idx is not None:
            for j in range(start_idx + 20, n):
                raw_txt = doc[j].get_text("text")
                if _DOT_LEADER_RE.search(raw_txt):
                    continue
                txt_simp = to_simplified_chars(raw_txt)
                head10 = [_norm_text(line) for line in txt_simp.splitlines()[:12]]
                if any(_NON_FIN_END_BANNER_RE.match(ln) for ln in head10 if ln):
                    end_idx = j - 1
                    break
    if start_idx is None:
        start_idx = 0
    return start_idx, end_idx


def is_vector_text_pdf_for_v2(path: str | Path) -> tuple[bool, str]:
    """Fast pre-check determining whether a PDF is suitable for V2 native vector parsing.

    Returns ``(eligible, reason)``. Never raises on corrupt/unreadable/missing files so
    callers (e.g. coordinator routing and mock tests) can cleanly fall back to V1 OCR.
    """
    try:
        doc = pymupdf.open(str(path))
    except Exception:
        return False, "unreadable_pdf"
    try:
        n_pages = len(doc)
        if n_pages < 2:
            return False, "too_few_pages"
        start_idx, end_idx = _locate_financial_window(doc)
        win_len = max(1, end_idx - start_idx + 1)
        step = max(1, win_len // 25)
        sampled = list(range(start_idx, end_idx + 1, step))[:25]
        text_ok = 0
        numeric_ok = 0
        for pno in sampled:
            txt = doc[pno].get_text("text").strip()
            if len(txt) >= 80:
                text_ok += 1
            if re.search(r"\d{1,3}(?:,\d{3})+", txt) or len(re.findall(r"\b\d{3,}\b", txt)) >= 5:
                numeric_ok += 1
        denom = max(1, len(sampled))
        if text_ok / denom < 0.40:
            return False, "low_text_density_scanned"
        if numeric_ok / denom < 0.30:
            return False, "missing_numeric_text_layer"
        return True, "vector_text_pdf"
    except Exception:
        return False, "unreadable_pdf"
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Stage P2: Baseline row clustering & vector horizontal-rule extraction
# ---------------------------------------------------------------------------
def _build_hline_bands(raw_segs: list[tuple[float, float, float]]) -> list[HLineBand]:
    if not raw_segs:
        return []
    raw_segs.sort(key=lambda s: (s[0], s[1]))
    bands: list[HLineBand] = []
    for y, x0, x1 in raw_segs:
        if bands and abs(y - bands[-1].y) <= 0.8:
            # Avoid exact duplicate overlapping segments.
            if not any(abs(x0 - a) <= 1.0 and abs(x1 - b) <= 1.0 for a, b in bands[-1].segments):
                bands[-1].segments.append((x0, x1))
        else:
            bands.append(HLineBand(y=y, segments=[(x0, x1)]))

    # Sort each band's segments left-to-right and merge collinear double lines (0.4..3.5 pt gap).
    for b in bands:
        b.segments.sort()
    collapsed: list[HLineBand] = []
    for b in bands:
        if collapsed and 0.4 <= b.y - collapsed[-1].y <= 3.5:
            prev = collapsed[-1]
            ov = min(prev.x1, b.x1) - max(prev.x0, b.x0)
            min_w = max(1.0, min(prev.x1 - prev.x0, b.x1 - b.x0))
            if ov / min_w >= 0.6:
                prev.is_double = True
                prev.segments.extend(b.segments)
                prev.segments.sort()
                continue
        collapsed.append(b)
    return collapsed


def _extract_hlines(page: pymupdf.Page) -> list[HLineBand]:
    raw_segs: list[tuple[float, float, float]] = []
    drawings = page.get_cdrawings()
    if len(drawings) > 5000:
        return []
    for d in drawings:
        rx0, ry0, rx1, ry1 = d["rect"]
        # Accept thin horizontal rectangles and zero-height stroked lines (cdrawings uses plain tuples).
        if (ry1 - ry0) <= 2.8 and (rx1 - rx0) >= 10.0:
            raw_segs.append(((ry0 + ry1) / 2.0, rx0, rx1))
            continue
        for item in d.get("items") or ():
            if item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1[1] - p2[1]) <= 1.0 and abs(p2[0] - p1[0]) >= 10.0:
                    raw_segs.append(((p1[1] + p2[1]) / 2.0, min(p1[0], p2[0]), max(p1[0], p2[0])))
    return _build_hline_bands(raw_segs)


def _cluster_spans_to_visual_rows(
    raw_spans: list[tuple[float, float, float, float, float, str, bool, float]],
    *,
    y_tol: float = 2.0,
    gap_tol: float = 3.5,
) -> list[VisualRow]:
    if not raw_spans:
        return []
    raw_spans.sort(key=lambda s: (s[0], s[3]))

    # Cluster spans by baseline origin_y (immune to CJK vs Latin bbox.y0 drift).
    row_groups: list[tuple[float, list[tuple[float, float, float, float, float, str, bool, float]]]] = []
    for sp in raw_spans:
        oy = sp[0]
        if row_groups and abs(oy - row_groups[-1][0]) <= y_tol:
            grp = row_groups[-1][1]
            grp.append(sp)
            # Keep running average baseline.
            avg = sum(x[0] for x in grp) / len(grp)
            row_groups[-1] = (avg, grp)
        else:
            row_groups.append((oy, [sp]))

    visual_rows: list[VisualRow] = []
    for oy, grp in row_groups:
        grp.sort(key=lambda s: s[3])
        tokens: list[LineToken] = []
        for _oy, y0, y1, x0, x1, txt, is_bold, fsz in grp:
            if tokens and x0 - tokens[-1].x1 <= gap_tol:
                prev = tokens[-1]
                # Separate distinct numeric tokens jammed right next to a label if font switches & gap >= 1.5.
                prev_num = _is_numeric_like(prev.text)
                cur_num = _is_numeric_like(txt)
                sep = " " if (x0 - prev.x1 >= 1.8 and not (prev_num and cur_num)) else ""
                if sep == " " and prev.text[-1:].isdigit() and txt[:1].isdigit():
                    tokens.append(LineToken(x0=x0, x1=x1, text=txt, bold=is_bold, font_size=fsz, y0=y0, y1=y1))
                elif (x0 - prev.x1 >= 2.2) and (
                    (prev_num and not cur_num)
                    or (cur_num and not prev_num and not re.search(r"[年月(\[]$", prev.text))
                    or (prev_num and cur_num)
                ):
                    tokens.append(LineToken(x0=x0, x1=x1, text=txt, bold=is_bold, font_size=fsz, y0=y0, y1=y1))
                else:
                    prev.x1 = max(prev.x1, x1)
                    prev.y0 = min(prev.y0, y0)
                    prev.y1 = max(prev.y1, y1)
                    prev.text = prev.text + sep + txt
                    prev.bold = prev.bold and is_bold
                    prev.font_size = max(prev.font_size, fsz)
            else:
                tokens.append(LineToken(x0=x0, x1=x1, text=txt, bold=is_bold, font_size=fsz, y0=y0, y1=y1))
        vr = VisualRow(
            origin_y=oy,
            y0=min(t.y0 for t in tokens),
            y1=max(t.y1 for t in tokens),
            tokens=tokens,
        )
        visual_rows.append(vr)
    return visual_rows


def _extract_visual_rows(page: pymupdf.Page, *, y_tol: float = 2.0, gap_tol: float = 3.5) -> list[VisualRow]:
    raw_spans: list[tuple[float, float, float, float, float, str, bool, float]] = []
    info = page.get_text("dict")
    for block in info.get("blocks", ()):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", ()):
            for sp in line.get("spans", ()):
                txt = to_simplified_chars((sp.get("text") or "").translate(_WS_TRANS))
                if not txt.strip():
                    continue
                x0, y0, x1, y1 = sp["bbox"]
                oy = float(sp["origin"][1])
                raw_spans.append((
                    oy, y0, y1, x0, x1, txt.strip(),
                    _is_bold_span(sp.get("font", ""), int(sp.get("flags", 0))),
                    float(sp.get("size", 9.0)),
                ))
    return _cluster_spans_to_visual_rows(raw_spans, y_tol=y_tol, gap_tol=gap_tol)


def _detect_content_rotation(info: dict, drawings: list) -> int:
    """Detect 90°/270° rotated table content inside a rot=0 portrait PDF page."""
    n_ccw = 0
    n_cw = 0
    n_horiz = 0
    for block in info.get("blocks", ()):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", ()):
            dx, dy = line.get("dir", (1.0, 0.0))
            if dy < -0.8:
                n_ccw += 1
            elif dy > 0.8:
                n_cw += 1
            elif abs(dx) > 0.8:
                n_horiz += 1
    n_vert = n_ccw + n_cw
    if n_vert < 15 or n_vert / max(1, n_vert + n_horiz) < 0.60:
        return 0
    if not drawings or len(drawings) > 5000:
        return 0
    h_cnt = 0
    v_cnt = 0
    for d in drawings:
        rx0, ry0, rx1, ry1 = d["rect"]
        w, h = rx1 - rx0, ry1 - ry0
        if h <= 2.8 and w >= 10.0:
            h_cnt += 1
        elif w <= 2.8 and h >= 10.0:
            v_cnt += 1
        else:
            for item in d.get("items") or ():
                if item[0] == "l":
                    p1, p2 = item[1], item[2]
                    if abs(p1[1] - p2[1]) <= 1.0 and abs(p2[0] - p1[0]) >= 10.0:
                        h_cnt += 1
                    elif abs(p1[0] - p2[0]) <= 1.0 and abs(p2[1] - p1[1]) >= 10.0:
                        v_cnt += 1
    if v_cnt >= 8 and v_cnt > h_cnt * 3:
        return 90 if n_ccw >= n_cw else 270
    return 0


def _is_nonwhite_fill(fill: object) -> bool:
    """Return True if a PDF drawing fill color is meaningfully non-white."""
    if fill is None or not isinstance(fill, (tuple, list)):
        return False
    if len(fill) == 1:
        return float(fill[0]) < 0.96
    if len(fill) == 3:
        return not all(float(c) >= 0.96 for c in fill)
    if len(fill) == 4:
        return any(float(c) > 0.04 for c in fill)
    return False


def _extract_header_fill_bands(
    drawings: list,
    vrows: list[VisualRow],
    eff_w: float,
    *,
    rot_dir: int = 0,
    orig_w: float = 0.0,
    orig_h: float = 0.0,
) -> list[tuple[float, float, float]]:
    """Detect wide non-white header fill bars and emit virtual top/bottom rule segments.

    Strictly excludes alternating zebra data rows and decorative non-table banners.
    """
    if not drawings or len(drawings) > 5000 or not vrows:
        return []

    raw_rects: list[tuple[float, float, float, float]] = []
    for d in drawings:
        if not _is_nonwhite_fill(d.get("fill")):
            continue
        rx0, ry0, rx1, ry1 = d["rect"]
        if rot_dir == 90:
            x0, y0, x1, y1 = orig_h - ry1, rx0, orig_h - ry0, rx1
        elif rot_dir == 270:
            x0, y0, x1, y1 = ry0, orig_w - rx1, ry1, orig_w - rx0
        else:
            x0, y0, x1, y1 = rx0, ry0, rx1, ry1
        w, h = x1 - x0, y1 - y0
        if 8.0 <= h <= 75.0 and w >= 30.0:
            raw_rects.append((y0, y1, x0, x1))

    if not raw_rects:
        return []

    # Group by (y0 ± 1.5, y1 ± 1.5) and merge horizontally adjacent/overlapping rects.
    raw_rects.sort(key=lambda r: (r[0], r[1], r[2]))
    groups: list[list[tuple[float, float, float, float]]] = []
    for rect in raw_rects:
        y0, y1, _x0, _x1 = rect
        placed = False
        for grp in groups:
            gy0 = sum(r[0] for r in grp) / len(grp)
            gy1 = sum(r[1] for r in grp) / len(grp)
            if abs(y0 - gy0) <= 1.5 and abs(y1 - gy1) <= 1.5:
                grp.append(rect)
                placed = True
                break
        if not placed:
            groups.append([rect])

    min_bar_w = max(160.0, eff_w * 0.45)
    virtual_segs: list[tuple[float, float, float]] = []
    for grp in groups:
        gy0 = sum(r[0] for r in grp) / len(grp)
        gy1 = sum(r[1] for r in grp) / len(grp)
        xs = sorted((r[2], r[3]) for r in grp)
        merged_xs: list[tuple[float, float]] = []
        for a, b in xs:
            if merged_xs and a - merged_xs[-1][1] <= 4.0:
                merged_xs[-1] = (merged_xs[-1][0], max(merged_xs[-1][1], b))
            else:
                merged_xs.append((a, b))
        for rx0, rx1 in merged_xs:
            if rx1 - rx0 < min_bar_w:
                continue
            inside = [
                r for r in vrows
                if (gy0 - 1.5) <= (r.y0 + r.y1) / 2.0 <= (gy1 + 1.5)
                and any(t.x1 >= rx0 - 5.0 and t.x0 <= rx1 + 5.0 for t in r.tokens)
            ]
            if not (1 <= len(inside) <= 6):
                continue
            if any(_has_data_amount_token(r) for r in inside):
                continue
            if any(_is_break_line(r) for r in inside):
                continue
            hdr_ok = any(
                _row_is_header_like(r)
                or (
                    len(r.tokens) >= 2
                    and not r.text.strip().endswith(("。", "；", ";"))
                    and len(r.text.strip()) <= 60
                )
                for r in inside
            )
            if not hdr_ok:
                continue
            below_has_num = any(
                gy1 < r.origin_y <= gy1 + 65.0 and _row_has_numeric(r)
                for r in vrows
            )
            if not below_has_num:
                continue
            virtual_segs.append((gy0, rx0, rx1))
            virtual_segs.append((gy1, rx0, rx1))

    return virtual_segs


def _filter_redundant_fill_segs(
    fill_segs: list[tuple[float, float, float]],
    real_segs: list[tuple[float, float, float]],
    *,
    y_tol: float = 2.5,
) -> list[tuple[float, float, float]]:
    """Keep virtual fill-bar edge segments only where no real horizontal rule already exists."""
    if not fill_segs:
        return []
    out: list[tuple[float, float, float]] = []
    for vy, vx0, vx1 in fill_segs:
        vw = max(1.0, vx1 - vx0)
        covered_w = 0.0
        intervals: list[tuple[float, float]] = []
        for ry, rx0, rx1 in real_segs:
            if abs(ry - vy) <= y_tol:
                lo, hi = max(vx0, rx0), min(vx1, rx1)
                if hi > lo:
                    intervals.append((lo, hi))
        if intervals:
            intervals.sort()
            cur_a, cur_b = intervals[0]
            for a, b in intervals[1:]:
                if a <= cur_b + 3.5:
                    cur_b = max(cur_b, b)
                else:
                    covered_w += cur_b - cur_a
                    cur_a, cur_b = a, b
            covered_w += cur_b - cur_a
        if covered_w / vw < 0.50:
            out.append((vy, vx0, vx1))
    return out


def _extract_page_visual_data(
    page: pymupdf.Page,
) -> tuple[float, float, list[VisualRow], list[HLineBand]]:
    """Extract (eff_w, eff_h, visual_rows, hline_bands), normalizing 90°/270° rotated content."""
    W, H = float(page.rect.width), float(page.rect.height)
    info = page.get_text("dict")
    drawings = page.get_cdrawings()
    rot_dir = _detect_content_rotation(info, drawings)
    if rot_dir == 0:
        raw_spans: list[tuple[float, float, float, float, float, str, bool, float]] = []
        for block in info.get("blocks", ()):
            if block.get("type", 0) != 0:
                continue
            for line in block.get("lines", ()):
                for sp in line.get("spans", ()):
                    txt = to_simplified_chars((sp.get("text") or "").translate(_WS_TRANS))
                    if not txt.strip():
                        continue
                    x0, y0, x1, y1 = sp["bbox"]
                    oy = float(sp["origin"][1])
                    raw_spans.append((
                        oy, y0, y1, x0, x1, txt.strip(),
                        _is_bold_span(sp.get("font", ""), int(sp.get("flags", 0))),
                        float(sp.get("size", 9.0)),
                    ))
        vrows = _cluster_spans_to_visual_rows(raw_spans)
        if not vrows or len(drawings) > 5000:
            return W, H, vrows, []
        raw_segs: list[tuple[float, float, float]] = []
        for d in drawings:
            rx0, ry0, rx1, ry1 = d["rect"]
            if (ry1 - ry0) <= 2.8 and (rx1 - rx0) >= 10.0:
                raw_segs.append(((ry0 + ry1) / 2.0, rx0, rx1))
                continue
            for item in d.get("items") or ():
                if item[0] == "l":
                    p1, p2 = item[1], item[2]
                    if abs(p1[1] - p2[1]) <= 1.0 and abs(p2[0] - p1[0]) >= 10.0:
                        raw_segs.append(((p1[1] + p2[1]) / 2.0, min(p1[0], p2[0]), max(p1[0], p2[0])))
        raw_segs.extend(
            _filter_redundant_fill_segs(_extract_header_fill_bands(drawings, vrows, W), raw_segs)
        )
        clipped_segs = []
        for ry, sx0, sx1 in raw_segs:
            cx0 = max(0.0, min(sx0, sx1))
            cx1 = min(W, max(sx0, sx1))
            if cx1 - cx0 >= 10.0:
                clipped_segs.append((ry, cx0, cx1))
        return W, H, vrows, _build_hline_bands(clipped_segs)

    # Normalize rotated spans and vertical rules into horizontal reading coordinates.
    eff_w, eff_h = H, W
    rot_spans: list[tuple[float, float, float, float, float, str, bool, float]] = []
    upright_top_spans: list[tuple[float, float, float, float, float, str, bool, float]] = []
    for block in info.get("blocks", ()):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", ()):
            dx, dy = line.get("dir", (1.0, 0.0))
            for sp in line.get("spans", ()):
                txt = to_simplified_chars((sp.get("text") or "").translate(_WS_TRANS))
                if not txt.strip():
                    continue
                x0, y0, x1, y1 = sp["bbox"]
                ox, oy = float(sp["origin"][0]), float(sp["origin"][1])
                bold = _is_bold_span(sp.get("font", ""), int(sp.get("flags", 0)))
                fsz = float(sp.get("size", 9.0))
                if abs(dy) > 0.8:
                    if rot_dir == 90:
                        nx0, nx1 = H - y1, H - y0
                        ny0, ny1 = x0, x1
                        noy = ox
                    else:
                        nx0, nx1 = y0, y1
                        ny0, ny1 = W - x1, W - x0
                        noy = W - ox
                    rot_spans.append((noy, ny0, ny1, nx0, nx1, txt.strip(), bold, fsz))
                elif abs(dx) > 0.8 and y0 <= H * 0.20 and y0 < H * 0.88:
                    upright_top_spans.append((oy, y0, y1, x0, x1, txt.strip(), bold, fsz))

    rot_rows = _cluster_spans_to_visual_rows(rot_spans)
    upright_rows = _cluster_spans_to_visual_rows(upright_top_spans)
    kept_upright: list[VisualRow] = []
    for ur in upright_rows:
        t = _norm_text(ur.text)
        if not t:
            continue
        if _MAIN_TITLE_RE.match(t) or _UNIT_LINE_RE.search(t) or re.search(r"截至.*止年度", t):
            kept_upright.append(ur)

    vrows = rot_rows
    if kept_upright and rot_rows:
        min_rot_y = min(r.origin_y for r in rot_rows)
        gap_step = min(10.0, max(4.0, (min_rot_y - 14.0) / max(1, len(kept_upright))))
        top_start = max(2.0, min(6.0, min_rot_y - 12.0 - gap_step * len(kept_upright)))
        synth_rows: list[VisualRow] = []
        for k, ur in enumerate(kept_upright):
            sy = top_start + k * gap_step
            shifted_toks = [
                LineToken(
                    x0=t.x0, x1=t.x1, text=t.text, bold=t.bold,
                    font_size=t.font_size, y0=sy - 8.0, y1=sy + 2.0,
                )
                for t in ur.tokens
            ]
            synth_rows.append(VisualRow(origin_y=sy, y0=sy - 8.0, y1=sy + 2.0, tokens=shifted_toks))
        vrows = synth_rows + rot_rows

    raw_segs = []
    for d in drawings:
        rx0, ry0, rx1, ry1 = d["rect"]
        if (rx1 - rx0) <= 2.8 and (ry1 - ry0) >= 10.0:
            if rot_dir == 90:
                raw_segs.append(((rx0 + rx1) / 2.0, H - ry1, H - ry0))
            else:
                raw_segs.append((W - (rx0 + rx1) / 2.0, ry0, ry1))
            continue
        for item in d.get("items") or ():
            if item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1[0] - p2[0]) <= 1.0 and abs(p2[1] - p1[1]) >= 10.0:
                    if rot_dir == 90:
                        raw_segs.append(((p1[0] + p2[0]) / 2.0, H - max(p1[1], p2[1]), H - min(p1[1], p2[1])))
                    else:
                        raw_segs.append((W - (p1[0] + p2[0]) / 2.0, min(p1[1], p2[1]), max(p1[1], p2[1])))
    raw_segs.extend(
        _filter_redundant_fill_segs(
            _extract_header_fill_bands(drawings, rot_rows, eff_w, rot_dir=rot_dir, orig_w=W, orig_h=H),
            raw_segs,
        )
    )
    clipped_rot_segs = []
    for ry, sx0, sx1 in raw_segs:
        cx0 = max(0.0, min(sx0, sx1))
        cx1 = min(eff_w, max(sx0, sx1))
        if cx1 - cx0 >= 10.0:
            clipped_rot_segs.append((ry, cx0, cx1))
    return eff_w, eff_h, vrows, _build_hline_bands(clipped_rot_segs)


def _margin_key(txt: str) -> str:
    return re.sub(r"\d+", "#", txt)


def _detect_running_headers_footers(
    pages_rows: list[tuple[float, list[VisualRow]]],
) -> tuple[set[str], set[str]]:
    """Return digit-normalized sets of texts recurring at top/bottom margins across >= 30% of pages."""
    top_counts: Counter[str] = Counter()
    bot_counts: Counter[str] = Counter()
    n_pages = max(1, len(pages_rows))
    for page_h, rows in pages_rows:
        seen_top: set[str] = set()
        seen_bot: set[str] = set()
        for r in rows:
            txt = _norm_text(r.text)
            if not txt:
                continue
            key = _margin_key(txt)
            if r.origin_y <= page_h * 0.08:
                seen_top.add(key)
            elif r.origin_y >= page_h * 0.92:
                seen_bot.add(key)
        top_counts.update(seen_top)
        bot_counts.update(seen_bot)
    thresh = max(3, int(n_pages * 0.30))
    return (
        {t for t, c in top_counts.items() if c >= thresh},
        {t for t, c in bot_counts.items() if c >= thresh},
    )


def _strip_margin_noise(
    rows: list[VisualRow],
    page_h: float,
    running_top: set[str],
    running_bot: set[str],
    page_w: float = 595.0,
) -> list[VisualRow]:
    out: list[VisualRow] = []
    for r in rows:
        # Strip extreme-margin narrow non-numeric vertical thumb-index tabs (even when sharing origin_y with a body row).
        if page_w >= 400.0 and r.tokens:
            kept_toks = [
                tok for tok in r.tokens
                if not (
                    (tok.x0 >= page_w * 0.955 or tok.x1 <= page_w * 0.045)
                    and (tok.x1 - tok.x0) <= 16.0
                    and not _is_numeric_like(tok.text)
                    and 1 <= len(tok.text) <= 6
                )
            ]
            if not kept_toks:
                continue
            if len(kept_toks) != len(r.tokens):
                r = VisualRow(
                    origin_y=r.origin_y,
                    y0=min(t.y0 for t in kept_toks),
                    y1=max(t.y1 for t in kept_toks),
                    tokens=kept_toks,
                )
        txt = _norm_text(r.text)
        if not txt:
            continue
        key = _margin_key(txt)
        if r.origin_y <= page_h * 0.08 and (key in running_top or _PAGE_NUM_ONLY_RE.match(txt)):
            continue
        if r.origin_y >= page_h * 0.92:
            if key in running_bot or _PAGE_NUM_ONLY_RE.match(txt):
                continue
            # Also drop common footer combo like "87 二零二五年年报 | 财务报告".
            if "|" in txt and re.search(r"年报|财务报告|年度报告|annual\s+report", txt, re.IGNORECASE):
                continue
        out.append(r)
    return out


# ---------------------------------------------------------------------------
# Stage P4: Two-tier column grid & RawTable reconstruction
# ---------------------------------------------------------------------------
def _cluster_values_1d(vals: list[float], tol: float = 10.0) -> list[float]:
    if not vals:
        return []
    sv = sorted(vals)
    clusters: list[list[float]] = [[sv[0]]]
    for v in sv[1:]:
        if v - clusters[-1][-1] <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [sum(c) / len(c) for c in clusters]


def _infer_col_bounds(
    header_rows: list[VisualRow],
    body_rows: list[VisualRow],
    bands: list[HLineBand],
    table_x0: float,
    table_x1: float,
) -> list[tuple[float, float]]:
    """Infer exact leaf column (x0, x1) boundaries.

    Tier 1: Segmented vector h_lines covering full table width (0.1 pt precision).
    Tier 2: Right-aligned numeric anchor clustering + whitespace valley projection.
    """
    full_w = max(50.0, table_x1 - table_x0)

    # Drop any spanning segment that fully wraps >= 2 smaller leaf segments inside the same band.
    def _leaf_segments(segs: list[tuple[float, float]]) -> list[tuple[float, float]]:
        dedup: list[tuple[float, float]] = []
        for a, b_end in sorted(segs):
            if dedup and abs(a - dedup[-1][0]) <= 2.5 and abs(b_end - dedup[-1][1]) <= 2.5:
                dedup[-1] = (min(dedup[-1][0], a), max(dedup[-1][1], b_end))
            else:
                dedup.append((a, b_end))
        if len(dedup) <= 2:
            return dedup
        leaves: list[tuple[float, float]] = []
        for idx, (a, b_end) in enumerate(dedup):
            wrapped = sum(
                1 for j, (oa, ob) in enumerate(dedup)
                if j != idx and oa >= a - 1.5 and ob <= b_end + 1.5 and (ob - oa) < (b_end - a) - 2.0
            )
            if wrapped < 2:
                leaves.append((a, b_end))
        return sorted(leaves)

    # Tier 1a: Look for a full-width segmented band (like header-bottom or table-bottom with N >= 2 segments).
    best_full_segs: list[tuple[float, float]] = []
    for b in bands:
        segs = _leaf_segments(b.segments)
        if len(segs) >= 2 and b.total_width >= full_w * 0.80:
            # Prefer the band with the MOST leaf segments (breaks down spanning parent headers).
            if len(segs) > len(best_full_segs):
                best_full_segs = segs
    if len(best_full_segs) >= 2:
        # Ensure first column starts at table_x0 and last ends at table_x1, closing tiny inter-segment gutters evenly.
        bounds: list[tuple[float, float]] = []
        for idx, (a, b_end) in enumerate(best_full_segs):
            left = table_x0 if idx == 0 else (best_full_segs[idx - 1][1] + a) / 2.0
            right = table_x1 if idx == len(best_full_segs) - 1 else (b_end + best_full_segs[idx + 1][0]) / 2.0
            bounds.append((left, right))
        return bounds

    # Tier 1b: Data-column short subtotal segments (e.g. [(396.9, 473.4), (484.7, 561.3)]) + left label column.
    best_sub_segs: list[tuple[float, float]] = []
    for b in bands:
        if len(b.segments) >= 2 and b.x0 > table_x0 + 60.0:
            if len(b.segments) > len(best_sub_segs):
                best_sub_segs = list(b.segments)
    if len(best_sub_segs) >= 2:
        bounds = [(table_x0, best_sub_segs[0][0] - 2.0)]
        for idx, (a, b_end) in enumerate(best_sub_segs):
            left = (best_sub_segs[idx - 1][1] + a) / 2.0 if idx > 0 else a - 2.0
            right = (b_end + best_sub_segs[idx + 1][0]) / 2.0 if idx + 1 < len(best_sub_segs) else max(table_x1, b_end + 2.0)
            bounds.append((left, right))
        return bounds

    # Tier 2: Right-aligned numeric token x1 anchor clustering.
    num_x1s: list[float] = []
    num_x0s: list[float] = []
    for r in body_rows:
        for t in r.tokens:
            if _is_numeric_like(t.text) and t.x0 > table_x0 + 60.0:
                num_x1s.append(t.x1)
                num_x0s.append(t.x0)
    anchors = _cluster_values_1d(num_x1s, tol=12.0)
    if not anchors:
        # Fallback: header token centers.
        hdr_toks = [t for r in header_rows for t in r.tokens]
        if len(hdr_toks) >= 2:
            cs = _cluster_values_1d([t.xc for t in hdr_toks], tol=18.0)
            bounds = []
            for idx, c in enumerate(cs):
                left = table_x0 if idx == 0 else (cs[idx - 1] + c) / 2.0
                right = table_x1 if idx == len(cs) - 1 else (c + cs[idx + 1]) / 2.0
                bounds.append((left, right))
            return bounds
        return [(table_x0, table_x1)]

    # Compute leftmost x0 among tokens mapped to each right anchor.
    col_lefts: list[float] = []
    for anc in anchors:
        assigned = [x0 for x0, x1 in zip(num_x0s, num_x1s) if abs(x1 - anc) <= 12.0]
        col_lefts.append(min(assigned) if assigned else anc - 45.0)
    first_data_left = max(table_x0 + 60.0, col_lefts[0] - 8.0)
    bounds = [(table_x0, first_data_left)]
    for idx, anc in enumerate(anchors):
        left = first_data_left if idx == 0 else (anchors[idx - 1] + col_lefts[idx]) / 2.0
        right = max(table_x1, anc + 4.0) if idx == len(anchors) - 1 else (anc + col_lefts[idx + 1]) / 2.0
        bounds.append((left, right))
    return bounds


def _map_token_to_col(tok: LineToken, col_bounds: list[tuple[float, float]]) -> int:
    # Prefer column containing token's right edge for numeric cells, or center for text.
    if _is_numeric_like(tok.text) and len(col_bounds) >= 2:
        for i, (cx0, cx1) in enumerate(col_bounds):
            if cx0 - 2.0 <= tok.x1 <= cx1 + 2.0:
                return i
    xc = tok.xc
    for i, (cx0, cx1) in enumerate(col_bounds):
        if cx0 <= xc <= cx1:
            return i
    # Nearest column center.
    return min(
        range(len(col_bounds)),
        key=lambda i: abs(xc - (col_bounds[i][0] + col_bounds[i][1]) / 2.0),
    )


def _split_tokens_by_col(tokens: list[LineToken], col_bounds: list[tuple[float, float]]) -> list[list[LineToken]]:
    buckets: list[list[LineToken]] = [[] for _ in col_bounds]
    for tok in tokens:
        idx = _map_token_to_col(tok, col_bounds)
        buckets[idx].append(tok)
    return buckets


def _build_header_grid_rows(
    header_rows: list[VisualRow],
    col_bounds: list[tuple[float, float]],
    bands: list[HLineBand],
) -> list[list[GridCell]]:
    """Build header GridCell rows, inferring colspan from parent short horizontal rules."""
    n_cols = len(col_bounds)
    if not header_rows or n_cols == 0:
        return []

    # Check if there is a multi-level header (a spanning rule strictly between first & last header baselines).
    if len(header_rows) >= 2:
        min_oy = min(r.origin_y for r in header_rows)
        max_oy = max(r.origin_y for r in header_rows)
        inner_bands = [b for b in bands if min_oy < b.y < max_oy]
    else:
        inner_bands = []

    # Collect spanning segments (covering >= 2 columns) inside header region.
    span_rules: list[tuple[float, int, int]] = []
    for b in inner_bands:
        for sx0, sx1 in b.segments:
            covered = [
                i for i, (cx0, cx1) in enumerate(col_bounds)
                if min(sx1, cx1) - max(sx0, cx0) >= max(4.0, (cx1 - cx0) * 0.45)
            ]
            if 2 <= len(covered) < n_cols:
                span_rules.append((b.y, covered[0], covered[-1]))

    # Fallback for contiguous single-column segments forming a spanning parent-header underline.
    if not span_rules and inner_bands:
        for b in inner_bands:
            above_rows = [r for r in header_rows if r.origin_y < b.y]
            if not above_rows:
                continue
            for sx0, sx1 in b.merged_segments:
                covered = [
                    i for i, (cx0, cx1) in enumerate(col_bounds)
                    if min(sx1, cx1) - max(sx0, cx0) >= max(4.0, (cx1 - cx0) * 0.45)
                ]
                if 2 <= len(covered) < n_cols:
                    above_toks = [
                        t for r in above_rows for t in r.tokens
                        if sx0 - 2.0 <= t.xc <= sx1 + 2.0
                    ]
                    if 1 <= len(above_toks) < len(covered):
                        span_rules.append((b.y, covered[0], covered[-1]))

    if not span_rules:
        # Infer parent header colspan without short horizontal rules when a top header row has
        # tokens spanning >= 2 leaf data columns (e.g. "合并" + "公司" or "本集团" + "本行").
        if len(header_rows) >= 2 and n_cols >= 3:
            top_vr = header_rows[0]
            top_toks = [t for t in top_vr.tokens if t.text.strip()]
            if 1 <= len(top_toks) < n_cols and not any(
                re.match(r"^(?:19|20)\d{2}年?(?:12月31日|年度)?$", t.text.replace(" ", "")) for t in top_toks
            ):
                # Map each leaf column to its nearest top token ONLY if its horizontal interval sits within
                # or meaningfully close to that token's x-range; skip uncovered leading label/note cols.
                assignments: list[tuple[int, int, LineToken]] = []
                # Estimate group span boundaries by midpoints between adjacent top tokens.
                mid_cuts = [(top_toks[k].x1 + top_toks[k + 1].x0) / 2.0 for k in range(len(top_toks) - 1)]
                for k, tok in enumerate(top_toks):
                    lo = (tok.x0 - 28.0) if k == 0 else mid_cuts[k - 1]
                    hi = (tok.x1 + 28.0) if k == len(top_toks) - 1 else mid_cuts[k]
                    covered = [
                        ci for ci, (cx0, cx1) in enumerate(col_bounds)
                        if lo <= (cx0 + cx1) / 2.0 <= hi
                    ]
                    if covered:
                        assignments.append((covered[0], covered[-1], tok))
                has_multi = any(c1 > c0 for c0, c1, _ in assignments)
                non_overlapping = all(assignments[k][1] < assignments[k + 1][0] for k in range(len(assignments) - 1))
                bot_vrs = header_rows[1:]
                bot_has_content = any(
                    any(t.text.strip() for t in vr.tokens) for vr in bot_vrs
                )
                if has_multi and non_overlapping and bot_has_content:
                    top_cells: list[GridCell | None] = [None] * n_cols
                    assigned_cols: set[int] = set()
                    for c0, c1, tok in assignments:
                        cspan = c1 - c0 + 1
                        top_cells[c0] = GridCell(
                            row=0, col=c0, orig_row=0, orig_col=c0, rowspan=1, colspan=cspan,
                            text=tok.text.strip(), lines=(tok.text.strip(),),
                            style=CellStyle(top_border="single", bottom_border="single", bold=tok.bold),
                        )
                        for ci in range(c0 + 1, c1 + 1):
                            top_cells[ci] = GridCell(
                                row=0, col=ci, orig_row=0, orig_col=c0, rowspan=1, colspan=cspan,
                                text=tok.text.strip(), lines=(tok.text.strip(),),
                                style=CellStyle(top_border="single", bottom_border="single", bold=tok.bold),
                                is_merged_continuation=True,
                            )
                        assigned_cols.update(range(c0, c1 + 1))
                    for ci in range(n_cols):
                        if ci not in assigned_cols:
                            top_cells[ci] = GridCell(
                                row=0, col=ci, orig_row=0, orig_col=ci, rowspan=1, colspan=1,
                                text="", lines=(),
                                style=CellStyle(top_border="single", bottom_border="single", bold=False),
                            )
                    bot_texts: list[list[str]] = [[] for _ in range(n_cols)]
                    bot_bold: list[bool] = [False] * n_cols
                    for vr in bot_vrs:
                        for ci, bkt in enumerate(_split_tokens_by_col(vr.tokens, col_bounds)):
                            if bkt:
                                bot_texts[ci].append(" ".join(t.text for t in bkt))
                                bot_bold[ci] = bot_bold[ci] or all(t.bold for t in bkt)
                    bot_cells = [
                        GridCell(
                            row=1, col=ci, orig_row=1, orig_col=ci, rowspan=1, colspan=1,
                            text=" ".join(bot_texts[ci]).strip(),
                            lines=tuple(bot_texts[ci]),
                            style=CellStyle(top_border="", bottom_border="single", bold=bot_bold[ci]),
                        )
                        for ci in range(n_cols)
                    ]
                    return [[c for c in top_cells if c is not None], bot_cells]

        # Collapse wrapped header lines into a single crisp header row per leaf column.
        col_texts: list[list[str]] = [[] for _ in range(n_cols)]
        col_bold: list[bool] = [False] * n_cols
        for vr in header_rows:
            buckets = _split_tokens_by_col(vr.tokens, col_bounds)
            for ci, bkt in enumerate(buckets):
                if bkt:
                    col_texts[ci].append(" ".join(t.text for t in bkt))
                    col_bold[ci] = col_bold[ci] or all(t.bold for t in bkt)
        row_cells = [
            GridCell(
                row=0, col=ci, orig_row=0, orig_col=ci, rowspan=1, colspan=1,
                text=" ".join(col_texts[ci]).strip(),
                lines=tuple(col_texts[ci]),
                style=CellStyle(top_border="single", bottom_border="single", bold=col_bold[ci]),
            )
            for ci in range(n_cols)
        ]
        return [row_cells]

    # Multi-level header: cluster span_rules into N ascending y-levels.
    span_rules.sort(key=lambda sr: (sr[0], sr[1], sr[2]))
    levels: list[tuple[float, list[tuple[int, int]]]] = []
    for ry, c0, c1 in span_rules:
        if levels and abs(ry - levels[-1][0]) <= 6.0:
            levels[-1][1].append((c0, c1))
        else:
            levels.append((ry, [(c0, c1)]))

    if len(levels) == 1:
        split_y = levels[0][0]
        top_vrs = [r for r in header_rows if r.origin_y < split_y]
        bot_vrs = [r for r in header_rows if r.origin_y >= split_y]
        if not top_vrs or not bot_vrs:
            return _build_header_grid_rows(header_rows, col_bounds, [])

    grid_rows: list[list[GridCell]] = []
    prev_split_y = -1e9
    for lvl_idx, (lvl_y, lvl_spans) in enumerate(levels):
        lvl_vrs = [r for r in header_rows if prev_split_y <= r.origin_y < lvl_y]
        prev_split_y = lvl_y
        if not lvl_vrs and lvl_idx == 0:
            return _build_header_grid_rows(header_rows, col_bounds, [])
        row_cells: list[GridCell | None] = [None] * n_cols
        col_assigned: set[int] = set()
        for c0, c1 in sorted(set(lvl_spans)):
            lx0, lx1 = col_bounds[c0][0], col_bounds[c1][1]
            toks = [t for vr in lvl_vrs for t in vr.tokens if lx0 - 2.0 <= t.xc <= lx1 + 2.0]
            if not toks:
                continue
            txt = " ".join(t.text for t in toks).strip()
            bold = all(t.bold for t in toks)
            cspan = c1 - c0 + 1
            row_cells[c0] = GridCell(
                row=lvl_idx, col=c0, orig_row=lvl_idx, orig_col=c0, rowspan=1, colspan=cspan,
                text=txt, lines=(txt,),
                style=CellStyle(top_border="single", bottom_border="single", bold=bold),
            )
            for ci in range(c0 + 1, c1 + 1):
                row_cells[ci] = GridCell(
                    row=lvl_idx, col=ci, orig_row=lvl_idx, orig_col=c0, rowspan=1, colspan=cspan,
                    text=txt, lines=(txt,),
                    style=CellStyle(top_border="single", bottom_border="single", bold=bold),
                    is_merged_continuation=True,
                )
            col_assigned.update(range(c0, c1 + 1))
        for ci in range(n_cols):
            if ci in col_assigned:
                continue
            cx0, cx1 = col_bounds[ci]
            toks = [t for vr in lvl_vrs for t in vr.tokens if cx0 - 2.0 <= t.xc <= cx1 + 2.0]
            txt = " ".join(t.text for t in toks).strip()
            bold = bool(toks) and all(t.bold for t in toks)
            row_cells[ci] = GridCell(
                row=lvl_idx, col=ci, orig_row=lvl_idx, orig_col=ci, rowspan=1, colspan=1,
                text=txt, lines=(txt,) if txt else (),
                style=CellStyle(top_border="single", bottom_border="single", bold=bold),
            )
        grid_rows.append([c for c in row_cells if c is not None])

    leaf_vrs = [r for r in header_rows if r.origin_y >= levels[-1][0]]
    if not leaf_vrs:
        return _build_header_grid_rows(header_rows, col_bounds, [])
    leaf_row_idx = len(levels)
    bot_texts: list[list[str]] = [[] for _ in range(n_cols)]
    bot_bold: list[bool] = [False] * n_cols
    for vr in leaf_vrs:
        for ci, bkt in enumerate(_split_tokens_by_col(vr.tokens, col_bounds)):
            if bkt:
                bot_texts[ci].append(" ".join(t.text for t in bkt))
                bot_bold[ci] = bot_bold[ci] or all(t.bold for t in bkt)
    bot_cells = [
        GridCell(
            row=leaf_row_idx, col=ci, orig_row=leaf_row_idx, orig_col=ci, rowspan=1, colspan=1,
            text=" ".join(bot_texts[ci]).strip(),
            lines=tuple(bot_texts[ci]),
            style=CellStyle(top_border="", bottom_border="single", bold=bot_bold[ci]),
        )
        for ci in range(n_cols)
    ]
    grid_rows.append(bot_cells)
    return grid_rows


def _build_body_grid_rows(
    body_rows: list[VisualRow],
    col_bounds: list[tuple[float, float]],
    bands: list[HLineBand],
    row_offset: int,
) -> list[list[GridCell]]:
    n_cols = len(col_bounds)
    if not body_rows or n_cols == 0:
        return []

    # Compute base indent x0 from non-empty col-0 tokens in body.
    col0_x0s: list[float] = []
    pitches: list[float] = []
    for idx, vr in enumerate(body_rows):
        bkt0 = [t for t in vr.tokens if _map_token_to_col(t, col_bounds) == 0]
        if bkt0:
            col0_x0s.append(bkt0[0].x0)
        if idx > 0:
            dy = vr.origin_y - body_rows[idx - 1].origin_y
            if 4.0 <= dy <= 35.0:
                pitches.append(dy)
    base_x0 = min(col0_x0s) if col0_x0s else col_bounds[0][0]
    median_pitch = sorted(pitches)[len(pitches) // 2] if pitches else 15.0

    # Exclude pure superscript footnote marker rows (e.g. "(3)" at <= 7.2pt).
    body_rows = [
        vr for vr in body_rows
        if not (_is_footnote_marker_row(vr) and all(t.font_size <= 7.2 for t in vr.tokens))
    ]
    if not body_rows:
        return []

    # First pass: bucket each VisualRow into columns.
    parsed: list[tuple[VisualRow, list[list[LineToken]]]] = [
        (vr, _split_tokens_by_col(vr.tokens, col_bounds)) for vr in body_rows
    ]

    # Fold wrapped label-only continuation lines into the following data row when tightly spaced.
    merged: list[tuple[VisualRow, list[list[LineToken]], list[str]]] = []
    i = 0
    while i < len(parsed):
        vr, bkts = parsed[i]
        col0_txt = " ".join(t.text for t in bkts[0]).strip()
        right_empty = all(not bkts[ci] for ci in range(1, n_cols))
        # 3-row vertically-centered sandwich:
        #   row[i]   : label top (right empty)
        #   row[i+1] : empty col0 + numeric right cells
        #   row[i+2] : label bottom + optional note-ref only (no amount cells)
        if (
            col0_txt
            and right_empty
            and i + 2 < len(parsed)
            and not _NON_WRAP_PREV_RE.search(col0_txt)
        ):
            mid_vr, mid_bkts = parsed[i + 1]
            bot_vr, bot_bkts = parsed[i + 2]
            mid_col0_empty = not mid_bkts[0]
            mid_has_right = any(bool(mid_bkts[ci]) for ci in range(1, n_cols))
            bot_col0_txt = " ".join(t.text for t in bot_bkts[0]).strip()
            bot_right_toks = [t for ci in range(1, n_cols) for t in bot_bkts[ci]]
            bot_has_amt = any(
                re.match(r"^[（(]?[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?[)）]?$", t.text)
                for t in bot_right_toks
            )
            dy1 = mid_vr.origin_y - vr.origin_y
            dy2 = bot_vr.origin_y - mid_vr.origin_y
            if (
                mid_col0_empty
                and mid_has_right
                and bot_col0_txt
                and not bot_has_amt
                and dy1 <= median_pitch * 0.95
                and dy2 <= median_pitch * 0.95
                and not _NON_WRAP_PREV_RE.search(bot_col0_txt)
            ):
                comb_lines = [col0_txt, bot_col0_txt]
                comb_bkts = [bkts[0] + bot_bkts[0]]
                for ci in range(1, n_cols):
                    comb_bkts.append(mid_bkts[ci] if mid_bkts[ci] else bot_bkts[ci])
                merged.append((mid_vr, comb_bkts, comb_lines))
                i += 3
                continue
        if (
            col0_txt
            and right_empty
            and i + 1 < len(parsed)
            and not _NON_WRAP_PREV_RE.search(col0_txt)
        ):
            nxt_vr, nxt_bkts = parsed[i + 1]
            nxt_col0_txt = " ".join(t.text for t in nxt_bkts[0]).strip()
            nxt_has_right = any(bool(nxt_bkts[ci]) for ci in range(1, n_cols))
            dy = nxt_vr.origin_y - vr.origin_y
            # Fold if tightly spaced, next row has numbers/note ref, and current line isn't a standalone bold heading.
            if (
                dy <= median_pitch * 1.45
                and nxt_has_right
                and nxt_col0_txt
                and not (vr.bold and not nxt_vr.bold)
            ):
                comb_lines = [col0_txt, nxt_col0_txt]
                comb_bkts = [bkts[0] + nxt_bkts[0], *nxt_bkts[1:]]
                merged.append((nxt_vr, comb_bkts, comb_lines))
                i += 2
                continue
            # Also handle wrapped line where line 1 has numbers on the right and line 2 is trailing label-only text!
        if (
            col0_txt
            and not right_empty
            and i + 1 < len(parsed)
        ):
            nxt_vr, nxt_bkts = parsed[i + 1]
            nxt_col0_txt = " ".join(t.text for t in nxt_bkts[0]).strip()
            nxt_right_empty = all(not nxt_bkts[ci] for ci in range(1, n_cols))
            dy = nxt_vr.origin_y - vr.origin_y
            # Only fold dangling suffix starting with typical continuation characters (e.g. "产生的现金流量净额").
            if (
                nxt_col0_txt
                and nxt_right_empty
                and dy <= median_pitch * 1.25
                and nxt_bkts[0][0].x0 >= bkts[0][0].x0 - 1.0
                and not _NON_WRAP_PREV_RE.search(nxt_col0_txt)
                and not nxt_col0_txt.endswith(("：", ":"))
                and not re.fullmatch(r"(?:资产)?减值准备|信用损失准备|公允价值|净额|净值|账面价值|累计折旧|累计摊销|原价|原值", nxt_col0_txt)
                and len(nxt_col0_txt) <= 18
                and (
                    nxt_col0_txt.startswith(("的", "及", "和", "与", "或", "损益", "负债", "资产", "收入", "费用", "现金", "利润", "收益", "准备金", "余额", "合同"))
                )
            ):
                comb_lines = [col0_txt, nxt_col0_txt]
                comb_bkts = [bkts[0] + nxt_bkts[0], *bkts[1:]]
                merged.append((vr, comb_bkts, comb_lines))
                i += 2
                continue
        lines0 = [col0_txt] if col0_txt else []
        merged.append((vr, bkts, lines0))
        i += 1

    # Map horizontal border bands to rows cleanly.
    grid_rows: list[list[GridCell]] = []
    for r_idx, (vr, bkts, lines0) in enumerate(merged):
        out_r = row_offset + r_idx
        prev_y = merged[r_idx - 1][0].origin_y if r_idx > 0 else vr.origin_y - median_pitch
        next_y = merged[r_idx + 1][0].origin_y if r_idx + 1 < len(merged) else vr.origin_y + median_pitch
        top_lo = (prev_y + vr.origin_y) / 2.0
        bot_hi = (vr.origin_y + next_y) / 2.0

        top_bands = [b for b in bands if top_lo - 1.5 <= b.y <= vr.origin_y - 4.0]
        bot_bands = [b for b in bands if vr.origin_y + 0.5 <= b.y <= bot_hi + 2.5]

        row_cells: list[GridCell] = []
        for ci in range(n_cols):
            cx0, cx1 = col_bounds[ci]
            toks = bkts[ci]
            if ci == 0:
                txt = "".join(lines0) if (len(lines0) >= 2 and all(ord(c) > 127 or c in "()（）-—" for c in lines0[-1][:1])) else " ".join(lines0).strip()
                if not txt and toks:
                    txt = " ".join(t.text for t in toks).strip()
                cell_lines = tuple(lines0)
                indent_twips = int(round(max(0.0, toks[0].x0 - base_x0) * 20)) if toks else 0
            else:
                txt = " ".join(t.text for t in toks).strip()
                cell_lines = (txt,) if txt else ()
                indent_twips = 0
            top_b = ""
            if any(b.covers(cx0, cx1) for b in top_bands):
                top_b = "double" if any(b.is_double and b.covers(cx0, cx1) for b in top_bands) else "single"
            bot_b = ""
            if any(b.covers(cx0, cx1) for b in bot_bands):
                bot_b = "double" if any(b.is_double and b.covers(cx0, cx1) for b in bot_bands) else "single"
            bold = bool(toks) and all(t.bold for t in toks)
            row_cells.append(
                GridCell(
                    row=out_r, col=ci, orig_row=out_r, orig_col=ci, rowspan=1, colspan=1,
                    text=txt, lines=cell_lines,
                    style=CellStyle(
                        top_border=top_b,
                        bottom_border=bot_b,
                        bold=bold,
                        indent_left=indent_twips,
                    ),
                )
            )
        grid_rows.append(row_cells)
    return grid_rows


# ---------------------------------------------------------------------------
# Stage P3: Page-level table & paragraph segmentation
# ---------------------------------------------------------------------------
def _row_has_numeric(vr: VisualRow) -> bool:
    return any(_is_numeric_like(t.text) for t in vr.tokens)


def _has_data_amount_token(vr: VisualRow) -> bool:
    """True if a visual row contains an actual financial data amount (not just a year header)."""
    if _is_footnote_marker_row(vr):
        return False
    for t in vr.tokens:
        tx = t.text.strip()
        if re.match(r"^[（(]?[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?[)）]?$", tx):
            return True
        if re.match(r"^[（(]\d+(?:\.\d+)?[)）]$|^[-−]\d+(?:\.\d+)?$", tx):
            return True
        if re.search(r"\d+(?:\.\d+)?%", tx):
            return True
    if (
        len(vr.tokens) >= 3
        and re.search(r"[\u3400-\u9fffA-Za-z]", vr.tokens[0].text)
        and not re.match(r"^(?:附注|注|项目|notes?)$", vr.tokens[0].text.strip(), re.IGNORECASE)
    ):
        num_cnt = sum(
            1 for t in vr.tokens[1:]
            if _is_numeric_like(t.text) and not re.match(r"^(?:19|20)\d{2}$", t.text.strip())
        )
        if num_cnt >= 2:
            return True
    return False


def _row_is_header_like(vr: VisualRow) -> bool:
    txt = vr.text
    if not txt:
        return False
    # Header row shouldn't have data amounts (pure dates/years allowed).
    if _has_data_amount_token(vr):
        return False
    return bool(_HEADER_KEYWORD_RE.search(txt))


def _is_intable_subsection(
    b_cur: HLineBand,
    next_band: HLineBand,
    after_rows: list[VisualRow],
) -> bool:
    """True when a wide gap after a horizontal rule begins an in-table subsection, not a new table."""
    if len(after_rows) < 2:
        return False
    r0 = after_rows[0]
    if r0.origin_y - b_cur.y >= 42.0:
        return False
    if _is_break_line(r0):
        return False
    t0 = r0.text.strip()
    if len(t0) > 32 or t0.endswith(("。", "；", ";", ".")):
        return False
    if len(r0.tokens) >= 2 and _row_is_header_like(r0):
        return False
    if len(r0.tokens) >= 2 and any(re.search(r"20\d{2}年|附注|项目|金额", t.text) for t in r0.tokens):
        return False
    if not any(_row_has_numeric(r) for r in after_rows[1:5]):
        return False
    if any(len(r.tokens) >= 2 and _row_is_header_like(r) and not _row_has_numeric(r) for r in after_rows[1:4]):
        return False
    if abs(next_band.x0 - b_cur.x0) > 15.0 or abs(next_band.x1 - b_cur.x1) > 15.0:
        return False
    return True


def _is_hard_table_break(vr: VisualRow) -> bool:
    """Break line that genuinely terminates a table body even before a closing full-width rule.

    Unlike :func:`_is_break_line`, excludes in-table Chinese section headers (e.g. '二、 营业支出',
    '六、 每股收益', '二、 本年增减变动金额') which appear inside bordered main statements.
    """
    if _is_footnote_marker_row(vr):
        return False
    txt = vr.text
    if not txt:
        return True
    if _MAIN_TITLE_RE.match(txt) or _FOOTNOTE_SIGN_RE.search(txt) or _UNIT_LINE_RE.search(txt):
        return True
    if txt.endswith(("。", "；", ";")) and not _row_has_numeric(vr):
        return True
    has_big_amt = any(re.match(r"^[（(]?[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?[)）]?$", t.text) for t in vr.tokens)
    if not has_big_amt and not re.match(r"^(?:19|20)\d{2}\b", txt):
        if _BILINGUAL_HEADING_BREAK_RE.match(txt):
            return True
        if re.match(r"^\d{1,3}(?:\.\d{1,2}){0,3}[.、．]\s*\S", txt):
            return True
    if len(vr.tokens) == 1 and _display_width(txt) >= 60 and not _row_has_numeric(vr):
        return True
    return False


def _is_break_line(vr: VisualRow) -> bool:
    if _is_footnote_marker_row(vr):
        return False
    txt = vr.text
    if not txt:
        return True
    if _MAIN_TITLE_RE.match(txt) or _FOOTNOTE_SIGN_RE.search(txt) or _UNIT_LINE_RE.search(txt):
        return True
    if txt.endswith(("。", "；", ";")) and not _row_has_numeric(vr):
        return True
    # Numbered headings are often tokenized as ['1.', '货币资金'] or bold bare integer ['8', '货币资金'].
    has_big_amt = any(re.match(r"^[（(]?[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?[)）]?$", t.text) for t in vr.tokens)
    if not has_big_amt and _STANDALONE_HEADING_RE.match(txt):
        return True
    if (
        not has_big_amt
        and not txt.endswith(("。", "；", ";"))
        and not re.match(r"^(?:19|20)\d{2}\b", txt)
        and _BILINGUAL_HEADING_BREAK_RE.match(txt)
    ):
        return True
    if (
        not has_big_amt
        and vr.bold
        and not txt.endswith(("。", "；", ";"))
        and not re.match(r"^(?:19|20)\d{2}\b", txt)
        and re.match(r"^\d{1,3}\s+[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9、，,（）()/╱&·\-\s]{1,48}$", txt)
        and not re.match(r"^\d{1,3}\s+(?:年|月|日|%|个|项|名|家|天|倍|次|页)", txt)
    ):
        return True
    if len(vr.tokens) == 1 and _display_width(txt) >= 60 and not _row_has_numeric(vr):
        return True
    return False


def _is_wrapped_label_not_break(
    vr: VisualRow,
    idx: int,
    rows: list[VisualRow],
    limit_y: float,
    table_x0: float,
    table_x1: float,
) -> bool:
    """True if a wide single-token label row is a wrapped table row label rather than prose break."""
    if not vr.tokens or table_x1 <= table_x0:
        return False
    txt = vr.text.strip()
    if not txt:
        return False
    if _MAIN_TITLE_RE.match(txt) or _FOOTNOTE_SIGN_RE.search(txt) or _UNIT_LINE_RE.search(txt):
        return False
    if txt.endswith(("。", "；", ";", ".")):
        return False
    if _STANDALONE_HEADING_RE.match(txt) or _BILINGUAL_HEADING_BREAK_RE.match(txt):
        return False
    if re.match(r"^\d{1,3}(?:\.\d{1,2}){0,3}[.、．]\s*\S", txt):
        return False
    if (
        vr.bold
        and not re.match(r"^(?:19|20)\d{2}\b", txt)
        and re.match(r"^\d{1,3}\s+[\u3400-\u9fff]", txt)
    ):
        return False
    # Wrapped label must end inside the left label region of the table.
    if vr.tokens[-1].x1 >= table_x0 + (table_x1 - table_x0) * 0.78:
        return False
    for nxt in rows[idx + 1 : idx + 3]:
        if nxt.origin_y >= limit_y - 2.0:
            break
        if nxt.origin_y - vr.origin_y > 32.0:
            break
        if _row_has_numeric(nxt):
            return True
    return False


_INTABLE_ALPHA_SUBSEC_RE = re.compile(r"^[（(][a-z][)）]\s+\S")


def _is_intable_alpha_subsection(
    vr: VisualRow,
    idx: int,
    rows: list[VisualRow],
    limit_y: float,
) -> bool:
    """True if '(a) ...' / '(b) ...' is an in-table subsection heading followed by data amounts."""
    txt = vr.text.strip()
    if not _INTABLE_ALPHA_SUBSEC_RE.match(txt):
        return False
    if txt.endswith(("。", "；", ";", ".")):
        return False
    if _MAIN_TITLE_RE.match(txt) or _FOOTNOTE_SIGN_RE.search(txt) or _UNIT_LINE_RE.search(txt):
        return False
    for nxt in rows[idx + 1 : idx + 6]:
        if nxt.origin_y >= limit_y - 2.0:
            break
        if nxt.origin_y - vr.origin_y > 50.0:
            break
        nt = nxt.text.strip()
        if nt.endswith(("。", "；", ";")) or _MAIN_TITLE_RE.match(nt) or _FOOTNOTE_SIGN_RE.search(nt) or _UNIT_LINE_RE.search(nt):
            return False
        if _has_data_amount_token(nxt):
            return True
    return False


def _extend_open_bottom_y(
    rows: list[VisualRow],
    hdr_y: float,
    limit_y: float,
    *,
    table_x0: float = 0.0,
    table_x1: float = 0.0,
) -> float | None:
    """Find closing y for an open-bottom table (2-rule or header-underline-only)."""
    body_end: float | None = None
    has_numeric = False
    for idx, r in enumerate(rows):
        if r.origin_y <= hdr_y + 1.0:
            continue
        if r.origin_y >= limit_y - 2.0:
            break
        if _is_break_line(r):
            if _is_wrapped_label_not_break(r, idx, rows, limit_y, table_x0, table_x1):
                body_end = r.origin_y
                continue
            if _is_intable_alpha_subsection(r, idx, rows, limit_y):
                body_end = r.origin_y
                continue
            break
        body_end = r.origin_y
        if _row_has_numeric(r):
            has_numeric = True
    return body_end if (body_end is not None and has_numeric) else None


def _segment_page_tables(
    rows: list[VisualRow],
    bands: list[HLineBand],
    page_w: float,
) -> list[tuple[str, object]]:
    """Split a page's denoised rows into ordered ('para', VisualRow) and ('table', (header_rows, body_rows, table_bands, x0, x1)).

    Supports 3 table rule patterns:
    - Pattern A: full 3-line [top .. hdr .. bot]
    - Pattern B: 2-rule open-bottom [top .. hdr] extending through contiguous body rows
    - Pattern C: header-underline-only [hdr] with header rows immediately above
    """
    if not rows:
        return []
    content_x0 = min(r.tokens[0].x0 for r in rows if r.tokens)
    content_x1 = max(r.tokens[-1].x1 for r in rows if r.tokens)
    min_full_w = max(180.0, (content_x1 - content_x0) * 0.65)

    pitches = [
        rows[k].origin_y - rows[k - 1].origin_y
        for k in range(1, len(rows))
        if 4.0 <= rows[k].origin_y - rows[k - 1].origin_y <= 35.0
    ]
    median_pitch = sorted(pitches)[len(pitches) // 2] if pitches else 15.0

    # Identify candidate full-width horizontal rules (exclude right-indented parent-header span rules).
    full_bands = [b for b in bands if b.total_width >= min_full_w]
    if not full_bands:
        return [("para", r) for r in rows]
    max_band_w = max(b.total_width for b in full_bands)
    min_full_x0 = min(b.x0 for b in full_bands)
    filtered_full = [
        b for b in full_bands
        if not (b.x0 - min_full_x0 >= 60.0 and b.total_width < max_band_w * 0.85)
    ]
    if filtered_full:
        full_bands = filtered_full

    def _peek_parent_header_top(top_y: float, consumed_y: float) -> float:
        cur_top = top_y
        above = [r for r in rows if consumed_y + 1.0 < r.origin_y < top_y - 1.0 and top_y - r.origin_y <= 32.0]
        for r in reversed(above[-2:]):
            if _has_data_amount_token(r) or _is_break_line(r) or _UNIT_LINE_RE.search(r.text):
                break
            if len(r.tokens) >= 2 or _GROUP_HEADER_HINT_RE.search(r.text):
                cur_top = min(cur_top, r.y0)
            else:
                break
        return cur_top

    def _extend_trailing_totals(bot_y: float, next_limit_y: float) -> float:
        cur_bot = bot_y
        below = [r for r in rows if bot_y + 1.5 < r.origin_y < next_limit_y - 1.5][:3]
        for r in below:
            if r.origin_y - cur_bot > median_pitch * 1.6:
                break
            if _is_break_line(r):
                break
            if _row_has_numeric(r) and _TRAILING_TOTAL_RE.search(r.text):
                cur_bot = r.origin_y
            else:
                break
        return cur_bot

    # Build table spans: (top_y, hdr_y, bot_y, span_bands)
    table_spans: list[tuple[float, float, float, list[HLineBand]]] = []
    consumed_y = -1e9
    i = 0
    while i < len(full_bands):
        b_top = full_bands[i]
        matched_ab = False

        # Pattern A / B: [b_top .. b_hdr .. (b_bot | open bottom)]
        if i + 1 < len(full_bands):
            b_hdr = full_bands[i + 1]
            between_th = [r for r in rows if b_top.y - 2.0 <= r.origin_y <= b_hdr.y + 1.0]
            has_big_in_th = any(_has_data_amount_token(r) for r in between_th)
            has_break_in_th = any(_is_break_line(r) for r in between_th)
            hdr_ok = bool(between_th) and len(between_th) <= 12 and not has_big_in_th and not has_break_in_th
            if hdr_ok and not any(_row_is_header_like(r) for r in between_th):
                next_b_y = full_bands[i + 2].y if i + 2 < len(full_bands) else 1e9
                peek_body = [r for r in rows if b_hdr.y < r.origin_y <= next_b_y + 1.0]
                if not any(_row_has_numeric(r) for r in peek_body[:6]):
                    hdr_ok = False
            if hdr_ok:
                matched_ab = True
                if i + 2 < len(full_bands):
                    # Scan forward for closing bottom rule (Pattern A).
                    j = i + 2
                    bot_idx: int | None = None
                    while j < len(full_bands):
                        b_cur = full_bands[j]
                        next_y = full_bands[j + 1].y if j + 1 < len(full_bands) else 1e9
                        after_rows = [r for r in rows if b_cur.y < r.origin_y < next_y]
                        before_cur = [r for r in rows if b_hdr.y < r.origin_y <= b_cur.y + 1.0]
                        if j + 1 < len(full_bands):
                            has_para_or_heading = any(_is_break_line(r) for r in after_rows[:5])
                            all_after_header_like = bool(after_rows) and len(after_rows) <= 5 and all(_row_is_header_like(r) for r in after_rows)
                            if has_para_or_heading or all_after_header_like or b_cur.is_double:
                                bot_idx = j
                                break
                            if after_rows and (after_rows[0].origin_y - b_cur.y >= 18.0) and not _row_has_numeric(after_rows[0]):
                                if not _is_intable_subsection(b_cur, full_bands[j + 1], after_rows):
                                    bot_idx = j
                                    break
                            if before_cur and after_rows and any(_row_has_numeric(r) for r in after_rows):
                                j += 1
                                continue
                        bot_idx = j
                        break
                    if bot_idx is None:
                        bot_idx = len(full_bands) - 1
                    b_bot = full_bands[bot_idx]
                    eff_top_y = _peek_parent_header_top(b_top.y, consumed_y)
                    next_limit_y = full_bands[bot_idx + 1].y if bot_idx + 1 < len(full_bands) else 1e9
                    eff_bot_y = _extend_trailing_totals(b_bot.y, next_limit_y)
                    span_bands = [b for b in bands if eff_top_y - 2.0 <= b.y <= eff_bot_y + 2.5]
                    body_check = [r for r in rows if b_hdr.y < r.origin_y <= eff_bot_y + 1.5]
                    if body_check:
                        table_spans.append((eff_top_y, b_hdr.y, eff_bot_y, span_bands))
                        consumed_y = eff_bot_y
                        i = bot_idx + 1
                        continue
                else:
                    # Pattern B: 2-rule open-bottom table.
                    open_end = _extend_open_bottom_y(
                        rows, b_hdr.y, 1e9, table_x0=b_hdr.x0, table_x1=b_hdr.x1,
                    )
                    if open_end is not None:
                        eff_top_y = _peek_parent_header_top(b_top.y, consumed_y)
                        span_bands = [b for b in bands if eff_top_y - 2.0 <= b.y <= open_end + 2.5]
                        table_spans.append((eff_top_y, b_hdr.y, open_end, span_bands))
                        consumed_y = open_end
                        break

        # Pattern C: header-underline-only table (e.g. Ping An / HKEX bilingual) where header sits immediately above b_top.
        if not matched_ab:
            above_spans = [
                b for b in bands
                if consumed_y + 1.0 < b.y < b_top.y - 2.0
                and b_top.y - b.y <= 140.0
                and b.x0 >= content_x0 + 40.0
            ]
            if above_spans:
                lookback_dist = min(160.0, max(150.0, b_top.y - min(b.y for b in above_spans) + 24.0))
                lookback_slice = 16
            else:
                lookback_dist = 150.0
                lookback_slice = 16
            above_c = [
                r for r in rows
                if consumed_y + 1.0 < r.origin_y <= b_top.y + 1.0
                and b_top.y - r.origin_y <= lookback_dist
            ]
            hdr_c: list[VisualRow] = []
            for r in reversed(above_c[-lookback_slice:]):
                r_txt = r.text.strip()
                if _has_data_amount_token(r) or _is_break_line(r) or _UNIT_LINE_RE.search(r_txt):
                    break
                if hdr_c and (hdr_c[-1].origin_y - r.origin_y > max(20.0, median_pitch * 1.6)):
                    break
                if _LEADIN_END_RE.search(r_txt):
                    break
                if _EN_PROSE_END_RE.search(r_txt) and not _EN_ABBREV_END_RE.search(r_txt):
                    break
                if _display_width(r_txt) >= 60 and not _row_is_header_like(r):
                    break
                hdr_c.append(r)
            hdr_c.reverse()
            if hdr_c and any(_row_is_header_like(r) for r in hdr_c):
                next_band_y = full_bands[i + 1].y if i + 1 < len(full_bands) else 1e9
                peek_c = [r for r in rows if b_top.y < r.origin_y <= next_band_y + 1.0]
                if any(_row_has_numeric(r) for r in peek_c[:6]):
                    j = i + 1
                    bot_idx_c: int | None = None
                    split_end_y: float | None = None
                    split_band_upper_y: float | None = None
                    split_next_i: int | None = None
                    prev_band_y = b_top.y
                    while j < len(full_bands):
                        b_cur = full_bands[j]
                        next_y = full_bands[j + 1].y if j + 1 < len(full_bands) else 1e9
                        seg_rows = [r for r in rows if prev_band_y < r.origin_y <= b_cur.y + 1.0]
                        after_rows = [r for r in rows if b_cur.y < r.origin_y < next_y]
                        before_cur = [r for r in rows if b_top.y < r.origin_y <= b_cur.y + 1.0]

                        # Case 1: hard break line between previous band and b_cur terminates current table before b_cur.
                        # Ignore in-table Chinese section rows (e.g. '二、 本年增减变动金额', '六、 每股收益')
                        # and wrapped left-column labels.
                        first_brk = None
                        for sr in seg_rows:
                            if _is_hard_table_break(sr):
                                try:
                                    sr_idx = rows.index(sr)
                                except ValueError:
                                    sr_idx = -1
                                if sr_idx >= 0 and _is_wrapped_label_not_break(
                                    sr, sr_idx, rows, b_cur.y + 40.0, b_top.x0, b_top.x1,
                                ):
                                    continue
                                first_brk = sr
                                break
                        if first_brk is not None:
                            if j > i + 1:
                                bot_idx_c = j - 1
                            else:
                                open_end_brk = _extend_open_bottom_y(
                                    rows, b_top.y, first_brk.origin_y,
                                    table_x0=b_top.x0, table_x1=b_top.x1,
                                )
                                if open_end_brk is not None:
                                    split_end_y = open_end_brk
                                    split_band_upper_y = min(open_end_brk + 12.0, first_brk.origin_y - 2.0)
                                    split_next_i = j
                            break

                        # Case 2: b_cur is the header underline of a NEW sub-table right below a gap/short-rule.
                        last_num_idx = -1
                        for s_idx, sr in enumerate(seg_rows):
                            if _row_has_numeric(sr) and not _is_footnote_marker_row(sr):
                                last_num_idx = s_idx
                        if 0 <= last_num_idx < len(seg_rows) - 1:
                            trail = seg_rows[last_num_idx + 1:]
                            if (
                                any(_row_is_header_like(r) for r in trail)
                                and any(_REPEATED_TABLE_HDR_RE.search(r.text) for r in trail)
                            ):
                                last_num_y = seg_rows[last_num_idx].origin_y
                                trail0_y = trail[0].origin_y
                                has_mid_band = any(last_num_y < b.y < trail0_y for b in bands)
                                if has_mid_band or (trail0_y - last_num_y >= max(18.0, median_pitch * 1.3)):
                                    split_end_y = last_num_y
                                    split_band_upper_y = min(last_num_y + 12.0, trail0_y - 2.0)
                                    split_next_i = j
                                    break

                        if j + 1 < len(full_bands):
                            has_para_or_heading = any(_is_break_line(r) for r in after_rows[:5])
                            all_after_header_like = bool(after_rows) and len(after_rows) <= 5 and all(_row_is_header_like(r) for r in after_rows)
                            if has_para_or_heading or all_after_header_like or b_cur.is_double:
                                bot_idx_c = j
                                break
                            if after_rows and (after_rows[0].origin_y - b_cur.y >= 18.0) and not _row_has_numeric(after_rows[0]):
                                if not _is_intable_subsection(b_cur, full_bands[j + 1], after_rows):
                                    bot_idx_c = j
                                    break
                            if before_cur and after_rows and any(_row_has_numeric(r) for r in after_rows):
                                prev_band_y = b_cur.y
                                j += 1
                                continue
                        bot_idx_c = j
                        break
                    eff_top_y = hdr_c[0].origin_y - 1.0
                    if split_end_y is not None and split_next_i is not None:
                        upper_b = split_band_upper_y if split_band_upper_y is not None else split_end_y + 2.5
                        span_bands = [b for b in bands if eff_top_y - 2.0 <= b.y <= upper_b]
                        body_check = [r for r in rows if b_top.y < r.origin_y <= split_end_y + 1.5]
                        if body_check:
                            table_spans.append((eff_top_y, b_top.y, split_end_y, span_bands))
                            consumed_y = split_end_y
                            i = split_next_i if split_next_i > i else i + 1
                            continue
                    elif bot_idx_c is not None:
                        eff_bot_y = full_bands[bot_idx_c].y
                        next_limit_y = full_bands[bot_idx_c + 1].y if bot_idx_c + 1 < len(full_bands) else 1e9
                        eff_bot_y = _extend_trailing_totals(eff_bot_y, next_limit_y)
                        span_bands = [b for b in bands if eff_top_y - 2.0 <= b.y <= eff_bot_y + 2.5]
                        body_check = [r for r in rows if b_top.y < r.origin_y <= eff_bot_y + 1.5]
                        if body_check:
                            table_spans.append((eff_top_y, b_top.y, eff_bot_y, span_bands))
                            consumed_y = eff_bot_y
                            i = bot_idx_c + 1
                            continue
                    else:
                        next_limit_y = full_bands[i + 1].y if i + 1 < len(full_bands) else 1e9
                        open_end = _extend_open_bottom_y(
                            rows, b_top.y, next_limit_y,
                            table_x0=b_top.x0, table_x1=b_top.x1,
                        )
                        if open_end is not None:
                            upper_b = min(open_end + 12.0, next_limit_y - 2.0)
                            span_bands = [b for b in bands if eff_top_y - 2.0 <= b.y <= upper_b]
                            table_spans.append((eff_top_y, b_top.y, open_end, span_bands))
                            consumed_y = open_end
                            i = i + 1
                            continue
        i += 1

    if not table_spans:
        return [("para", r) for r in rows]

    # Interleave paragraphs and tables in reading order.
    items: list[tuple[str, object]] = []
    span_idx = 0
    r_idx = 0
    while r_idx < len(rows):
        vr = rows[r_idx]
        if span_idx < len(table_spans):
            top_y, hdr_y, bot_y, span_bands = table_spans[span_idx]
            if vr.origin_y >= top_y - 2.0:
                hdr_rows = [r for r in rows if top_y - 2.0 <= r.origin_y <= hdr_y + 1.0]
                body_rows = [r for r in rows if hdr_y + 1.0 < r.origin_y <= bot_y + 1.5]
                tx0 = min(b.x0 for b in span_bands)
                tx1 = max(b.x1 for b in span_bands)
                # Ensure text slightly protruding outside rule width stays inside table bounds.
                for r in hdr_rows + body_rows:
                    if r.tokens:
                        tx0 = min(tx0, r.tokens[0].x0)
                        tx1 = max(tx1, r.tokens[-1].x1)
                items.append(("table", (hdr_rows, body_rows, span_bands, tx0, tx1)))
                span_idx += 1
                while r_idx < len(rows) and rows[r_idx].origin_y <= bot_y + 1.5:
                    r_idx += 1
                continue
        items.append(("para", vr))
        r_idx += 1
    return items


# ---------------------------------------------------------------------------
# Stage P5: Build standard DocumentModel
# ---------------------------------------------------------------------------
def _infer_outline_level(text: str) -> int | None:
    if re.match(r"^[一二三四五六七八九十百]+[、.．]\s*\S", text):
        return 0
    m = re.match(r"^(\d{1,3}(?:\.\d{1,2}){0,3})[.、．]\s*\S", text)
    if m:
        return min(3, 1 + m.group(1).count("."))
    if re.match(r"^[（(]\s*(?:\d{1,2}|[a-zA-Z])\s*[)）]\s*\S", text):
        return 2
    return None


def read_pdf(path: str | Path) -> DocumentModel:
    """Parse a text-layer vector PDF into a format-agnostic UDM :class:`DocumentModel`."""
    started = time.perf_counter()
    pdf_path = Path(path)
    doc = pymupdf.open(str(pdf_path))
    try:
        start_idx, end_idx = _locate_financial_window(doc)
        pages_meta: list[tuple[int, float, float, list[VisualRow], list[HLineBand]]] = []
        for pno in range(start_idx, end_idx + 1):
            page = doc[pno]
            pw, ph, vrows, bands = _extract_page_visual_data(page)
            pages_meta.append((pno, pw, ph, vrows, bands))
    finally:
        doc.close()

    running_top, running_bot = _detect_running_headers_footers(
        [(ph, vrows) for _pno, _pw, ph, vrows, _bands in pages_meta]
    )

    sections: list[SectionInfo] = []
    blocks: list[ParagraphBlock | RawTable] = []
    tables: list[RawTable] = []
    total_rows = 0
    nonempty_cells = 0
    grid_span_total = 0
    table_no = 0
    block_idx = 0
    default_currency = ""
    default_unit = ""
    last_heading = ""
    last_main_header = ""
    seen_note_section = False
    recent_ctx: list[str] = []

    for _pno, pw, ph, raw_vrows, bands in pages_meta:
        vrows = _strip_margin_noise(raw_vrows, ph, running_top, running_bot, page_w=pw)
        if not vrows:
            continue
        sec_pos = len(sections)

        # Detect page-level active header (main statement title / note banner) and currency/unit.
        page_header = ""
        page_curr = ""
        page_unit = ""
        for r_i, r in enumerate(vrows[:8]):
            t = _norm_text(r.text)
            if r_i < 5:
                if not page_header and _MAIN_TITLE_RE.match(t):
                    page_header = t
                    last_main_header = t
                elif _NOTE_SECTION_BANNER_RE.search(t):
                    if not page_header:
                        page_header = t
                    seen_note_section = True
            if _PAGE_UNIT_DETECT_RE.search(t):
                c, u = detect_currency_unit(t)
                if c:
                    page_curr = c
                    default_currency = default_currency or c
                if u:
                    page_unit = u
                    default_unit = default_unit or u
        if not page_header:
            page_header = last_main_header if not seen_note_section else "财务报表附注"
        eff_curr = page_curr or default_currency
        eff_unit = page_unit or default_unit
        sections.append(
            SectionInfo(
                section_idx=sec_pos,
                active_header=page_header,
                header_parts=(page_header,) if page_header else (),
                currency=eff_curr,
                unit=eff_unit,
            )
        )

        # Segment page into paragraphs and tables.
        segments = _segment_page_tables(vrows, bands, pw)
        for kind, payload in segments:
            if kind == "para":
                vr = payload
                assert isinstance(vr, VisualRow)
                txt = _norm_text(vr.text)
                if not txt:
                    continue
                # Skip repeated top-of-page continuation banners like "十、 合并财务报表项目附注（续）"
                # so outline.py doesn't create duplicate empty nodes.
                is_cont_banner = bool(
                    _CONTINUATION_TAIL_RE.search(txt)
                    and (
                        _UNIT_LINE_RE.search(txt)
                        or "财务报表附注" in txt
                        or re.match(r"^[一二三四五六七八九十百]+[、.．]", txt)
                        or re.match(r"^\d{1,3}[.、．]", txt)
                    )
                    and vr.origin_y <= ph * 0.20
                )
                if is_cont_banner:
                    continue
                is_bullet_or_prose = bool(
                    re.match(r"^[•·▪\-–—]", txt) or re.search(r"(?:；及|；|。)\s*$", txt)
                )
                if _MAIN_TITLE_RE.match(txt) and vr.origin_y <= ph * 0.16 and not is_bullet_or_prose:
                    last_heading = txt
                elif (
                    not is_bullet_or_prose
                    and len(txt) <= 80
                    and (_STANDALONE_HEADING_RE.match(txt) or (vr.bold and not _UNIT_LINE_RE.search(txt)))
                ):
                    last_heading = txt
                recent_ctx.append(txt)
                if len(recent_ctx) > 8:
                    recent_ctx = recent_ctx[-8:]
                out_lvl = _infer_outline_level(txt)
                blocks.append(
                    ParagraphBlock(
                        block_idx=block_idx,
                        section_idx=sec_pos,
                        text=txt,
                        raw_text=txt,
                        outline_lvl=out_lvl,
                        bold=vr.bold,
                        indent_left=int(round(max(0.0, vr.tokens[0].x0) * 10)) if vr.tokens else 0,
                    )
                )
                block_idx += 1
            else:
                hdr_rows, body_rows, span_bands, tx0, tx1 = payload  # type: ignore[misc]
                col_bounds = _infer_col_bounds(hdr_rows, body_rows, span_bands, tx0, tx1)
                hdr_grid = _build_header_grid_rows(hdr_rows, col_bounds, span_bands)
                body_grid = _build_body_grid_rows(body_rows, col_bounds, span_bands, row_offset=len(hdr_grid))
                grid = hdr_grid + body_grid
                if not grid:
                    continue
                table_no += 1
                n_rows = len(grid)
                n_cols = len(col_bounds)
                total_rows += n_rows
                g_gt1 = sum(1 for r in grid for c in r if c.colspan > 1 and not c.is_merged_continuation)
                grid_span_total += g_gt1
                nonempty_cells += sum(1 for r in grid for c in r if not c.is_merged_continuation and c.text.strip())
                raw_tbl = RawTable(
                    table_no=table_no,
                    section_idx=sec_pos,
                    active_header=page_header,
                    preceding_heading=last_heading,
                    rows=n_rows,
                    cols=n_cols,
                    grid=grid,
                    raw_tc_count=sum(1 for r in grid for c in r if not c.is_merged_continuation),
                    grid_span_gt1=g_gt1,
                    vmerge_count=0,
                    currency=eff_curr,
                    unit=eff_unit,
                    context_lines=tuple(recent_ctx[-4:]),
                )
                blocks.append(raw_tbl)
                tables.append(raw_tbl)
                block_idx += 1

    elapsed = time.perf_counter() - started
    audit = ExtractionAudit(
        source_top_tables=len(tables),
        parsed_tables=len(tables),
        source_nested_tables=0,
        total_rows=total_rows,
        raw_tc_cells=nonempty_cells,
        nonempty_logical_cells=nonempty_cells,
        active_headers=len(sections),
        total_headers=len(sections),
        zombie_headers=(),
        elapsed_seconds=elapsed,
    )
    return DocumentModel(
        path=str(pdf_path),
        filename=pdf_path.name,
        sections=sections,
        blocks=blocks,
        tables=tables,
        audit=audit,
    )


class PdfAdapter:
    """Native vector PDF adapter implementing :class:`DocumentAdapter`."""

    def parse(self, path: str | Path) -> DocumentModel:
        return read_pdf(path)
