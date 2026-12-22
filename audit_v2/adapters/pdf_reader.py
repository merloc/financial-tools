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
    r"财务报告|财务报表|审计报告|financial\s+statements|independent\s+auditor",
    re.IGNORECASE,
)
_FIN_TOC_END_RE = re.compile(
    r"备查文件|documents?\s+available\s+for\s+inspection",
    re.IGNORECASE,
)
_MAIN_ANCHOR_RE = re.compile(
    r"合并资产负债表|公司资产负债表|母公司资产负债表|资产负债表|"
    r"consolidated\s+balance\s+sheet|consolidated\s+statement\s+of\s+financial\s+position",
    re.IGNORECASE,
)
_DOT_LEADER_RE = re.compile(r"[.·…]{4,}")
_MAIN_TITLE_RE = re.compile(
    r"^(?:(?:\d{4}年(?:\d{1,2}月\d{1,2}日|度))?\s*)?"
    r"(?:合并及公司|合并及母公司|合并|公司|母公司)?"
    r"(?:资产负债表|利润表|全面收益表|综合收益表|股东权益变动表|所有者权益变动表|现金流量表)"
    r"(?:\s*[（(]续[)）])?$"
    r"|^(?:consolidated\s+)?(?:balance\s+sheet|statement\s+of\s+(?:financial\s+position|profit\s+or\s+loss|comprehensive\s+income|changes\s+in\s+equity|cash\s+flows))",
    re.IGNORECASE,
)
_UNIT_LINE_RE = re.compile(
    r"金额单位|除特别注明外|除另有说明外|人民币(?:百万元|万元|千元|亿元|元)|in\s+(?:rmb|hkd|usd)\s*(?:millions?|thousands?)",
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
    r"^净额$|^净值$|^累计折旧|^累计摊销|^减值准备|^账面价值$|^账面净值$|^其中|^包括|"
    r"^[一二三四五六七八九十]+[、.．]|^加[：:]|^减[：:]|合计$|总计$|小计$|其他综合收益$|"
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
    r"项目|资产|负债|权益|附注|注释|金额|余额|合计|小计|20\d{2}年|20\d{2}年度|"
    r"占比|比例|利率|性质|期间|期限|年初|年末|期初|期末|本年|上年|当期|上期|"
    r"原值|折旧|摊销|减值|变动|增减|小计|其他|"
    r"notes?|items?|total|balance|20\d{2}|december|january|amount|cost|carrying",
    re.IGNORECASE,
)


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").translate(_WS_TRANS)).strip()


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
        # Fallback: scan for first real balance sheet page (skipping TOC dot-leader pages).
        for i in range(n):
            txt = doc[i].get_text("text")
            if _MAIN_ANCHOR_RE.search(txt) and not _DOT_LEADER_RE.search(txt):
                start_idx = max(0, i - 8)
                break
    if start_idx is None:
        start_idx = 0
    return start_idx, end_idx


# ---------------------------------------------------------------------------
# Stage P2: Baseline row clustering & vector horizontal-rule extraction
# ---------------------------------------------------------------------------
def _extract_hlines(page: pymupdf.Page) -> list[HLineBand]:
    raw_segs: list[tuple[float, float, float]] = []
    for d in page.get_drawings():
        r = d["rect"]
        # Accept thin horizontal rectangles and zero-height stroked lines.
        if r.height <= 2.8 and r.width >= 10.0:
            raw_segs.append(((r.y0 + r.y1) / 2.0, r.x0, r.x1))
            continue
        for item in d.get("items") or ():
            if item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.y - p2.y) <= 1.0 and abs(p2.x - p1.x) >= 10.0:
                    raw_segs.append(((p1.y + p2.y) / 2.0, min(p1.x, p2.x), max(p1.x, p2.x)))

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


def _extract_visual_rows(page: pymupdf.Page, *, y_tol: float = 2.0, gap_tol: float = 3.5) -> list[VisualRow]:
    raw_spans: list[tuple[float, float, float, float, float, str, bool, float]] = []
    info = page.get_text("dict")
    for block in info.get("blocks", ()):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", ()):
            for sp in line.get("spans", ()):
                txt = (sp.get("text") or "").translate(_WS_TRANS)
                if not txt.strip():
                    continue
                x0, y0, x1, y1 = sp["bbox"]
                oy = float(sp["origin"][1])
                raw_spans.append((
                    oy, y0, y1, x0, x1, txt.strip(),
                    _is_bold_span(sp.get("font", ""), int(sp.get("flags", 0))),
                    float(sp.get("size", 9.0)),
                ))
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


def _detect_running_headers_footers(
    pages_rows: list[tuple[float, list[VisualRow]]],
) -> tuple[set[str], set[str]]:
    """Return sets of normalized texts recurring at top/bottom margins across >= 30% of pages."""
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
            if r.origin_y <= page_h * 0.08:
                seen_top.add(txt)
            elif r.origin_y >= page_h * 0.92:
                seen_bot.add(txt)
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
) -> list[VisualRow]:
    out: list[VisualRow] = []
    for r in rows:
        txt = _norm_text(r.text)
        if not txt:
            continue
        if r.origin_y <= page_h * 0.08 and (txt in running_top or _PAGE_NUM_ONLY_RE.match(txt)):
            continue
        if r.origin_y >= page_h * 0.92:
            if txt in running_bot or _PAGE_NUM_ONLY_RE.match(txt):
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

    # Tier 1a: Look for a full-width segmented band (like header-bottom or table-bottom with N >= 2 segments).
    best_full_segs: list[tuple[float, float]] = []
    for b in bands:
        segs = b.segments
        if len(segs) >= 2 and b.total_width >= full_w * 0.80:
            # Prefer the band with the MOST leaf segments (breaks down spanning parent headers).
            if len(segs) > len(best_full_segs):
                best_full_segs = list(segs)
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

    # Check if there is a multi-level header (a spanning rule strictly inside header region).
    hdr_y_min = min(r.y0 for r in header_rows) - 3.0
    hdr_y_max = max(r.y1 for r in header_rows) + 4.0
    inner_bands = [b for b in bands if hdr_y_min <= b.y <= hdr_y_max]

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

    if not span_rules:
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

    # Multi-level header: partition header VisualRows into parent row(s) above the first span rule and leaf row(s) below.
    split_y = min(sr[0] for sr in span_rules)
    top_vrs = [r for r in header_rows if r.origin_y < split_y]
    bot_vrs = [r for r in header_rows if r.origin_y >= split_y]
    if not top_vrs or not bot_vrs:
        # Fallback to single collapsed header.
        return _build_header_grid_rows(header_rows, col_bounds, [])

    # Build top parent row with colspan derived from span_rules.
    top_cells: list[GridCell | None] = [None] * n_cols
    col_assigned: set[int] = set()
    active_spans = sorted({(c0, c1) for ry, c0, c1 in span_rules if abs(ry - split_y) <= 25.0})
    for c0, c1 in active_spans:
        lx0, lx1 = col_bounds[c0][0], col_bounds[c1][1]
        toks = [t for vr in top_vrs for t in vr.tokens if lx0 - 2.0 <= t.xc <= lx1 + 2.0]
        if not toks:
            continue
        txt = " ".join(t.text for t in toks).strip()
        bold = all(t.bold for t in toks)
        cspan = c1 - c0 + 1
        top_cells[c0] = GridCell(
            row=0, col=c0, orig_row=0, orig_col=c0, rowspan=1, colspan=cspan,
            text=txt, lines=(txt,),
            style=CellStyle(top_border="single", bottom_border="single", bold=bold),
        )
        for ci in range(c0 + 1, c1 + 1):
            top_cells[ci] = GridCell(
                row=0, col=ci, orig_row=0, orig_col=c0, rowspan=1, colspan=cspan,
                text="", lines=(),
                style=CellStyle(top_border="single", bottom_border="single", bold=bold),
                is_merged_continuation=True,
            )
        col_assigned.update(range(c0, c1 + 1))

    for ci in range(n_cols):
        if ci in col_assigned:
            continue
        cx0, cx1 = col_bounds[ci]
        toks = [t for vr in top_vrs for t in vr.tokens if cx0 - 2.0 <= t.xc <= cx1 + 2.0]
        txt = " ".join(t.text for t in toks).strip()
        bold = bool(toks) and all(t.bold for t in toks)
        top_cells[ci] = GridCell(
            row=0, col=ci, orig_row=0, orig_col=ci, rowspan=1, colspan=1,
            text=txt, lines=(txt,) if txt else (),
            style=CellStyle(top_border="single", bottom_border="single", bold=bold),
        )

    # Build leaf header row.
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


def _row_is_header_like(vr: VisualRow) -> bool:
    txt = vr.text
    if not txt:
        return False
    # Header row shouldn't have large comma-formatted amounts (pure dates/years allowed).
    has_big_amt = any(re.match(r"^[（(]?[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?[)）]?$", t.text) for t in vr.tokens)
    if has_big_amt:
        return False
    return bool(_HEADER_KEYWORD_RE.search(txt))


def _segment_page_tables(
    rows: list[VisualRow],
    bands: list[HLineBand],
    page_w: float,
) -> list[tuple[str, object]]:
    """Split a page's denoised rows into ordered ('para', VisualRow) and ('table', (header_rows, body_rows, table_bands, x0, x1))."""
    if not rows:
        return []
    content_x0 = min(r.tokens[0].x0 for r in rows if r.tokens)
    content_x1 = max(r.tokens[-1].x1 for r in rows if r.tokens)
    min_full_w = max(180.0, (content_x1 - content_x0) * 0.65)

    # Identify candidate full-width horizontal rules.
    full_bands = [b for b in bands if b.total_width >= min_full_w]
    if len(full_bands) < 2:
        return [("para", r) for r in rows]

    # Build table spans: pair a header region [top_b .. hdr_b] with following body down to closing full_b.
    table_spans: list[tuple[float, float, float, list[HLineBand]]] = []  # (top_y, hdr_y, bot_y, span_bands)
    i = 0
    while i < len(full_bands) - 1:
        b_top = full_bands[i]
        b_hdr = full_bands[i + 1]
        between_th = [r for r in rows if b_top.y - 2.0 <= r.origin_y <= b_hdr.y + 1.0]
        # Valid header region: non-empty, <= 6 rows, no large comma-formatted amounts.
        # Single-column asset-class headers (e.g. "房屋及建筑物") are valid when followed by numeric body rows.
        has_big_in_th = any(
            re.match(r"^[（(]?[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?[)）]?$", t.text)
            for r in between_th for t in r.tokens
        )
        if not between_th or len(between_th) > 6 or has_big_in_th:
            i += 1
            continue
        if not any(_row_is_header_like(r) for r in between_th):
            next_b_y = full_bands[i + 2].y if i + 2 < len(full_bands) else 1e9
            peek_body = [r for r in rows if b_hdr.y < r.origin_y <= next_b_y + 1.0]
            if not any(_row_has_numeric(r) for r in peek_body[:6]):
                i += 1
                continue
        # Advance to find the closing bottom rule of this table.
        j = i + 2
        bot_idx: int | None = None
        while j < len(full_bands):
            b_cur = full_bands[j]
            # Check text immediately BELOW b_cur (before next full_band, if any).
            next_y = full_bands[j + 1].y if j + 1 < len(full_bands) else 1e9
            after_rows = [r for r in rows if b_cur.y < r.origin_y < next_y]
            before_cur = [r for r in rows if b_hdr.y < r.origin_y <= b_cur.y + 1.0]
            # If the next band starts a NEW table (only header-like text right after b_cur), close at b_cur!
            if j + 1 < len(full_bands):
                # Is there a heading/unit/blank gap or narrative paragraph between b_cur and next_y?
                has_para_or_heading = any(
                    len(r.tokens) == 1 and (
                        _STANDALONE_HEADING_RE.match(r.text)
                        or _MAIN_TITLE_RE.match(r.text)
                        or _FOOTNOTE_SIGN_RE.search(r.text)
                        or _UNIT_LINE_RE.search(r.text)
                        or len(r.text) >= 28
                    )
                    for r in after_rows[:5]
                )
                # Also check if rows right after b_cur are ALL header-like (meaning a new table header immediately starts below!).
                all_after_header_like = bool(after_rows) and len(after_rows) <= 5 and all(_row_is_header_like(r) for r in after_rows)
                if has_para_or_heading or all_after_header_like or b_cur.is_double:
                    bot_idx = j
                    break
                # Check if b_cur has large gap below it with non-numeric text.
                if after_rows and (after_rows[0].origin_y - b_cur.y >= 18.0) and not _row_has_numeric(after_rows[0]):
                    bot_idx = j
                    break
                # Check if between b_cur and next band are data rows -> then b_cur is an INTERNAL subtotal rule!
                if before_cur and after_rows and any(_row_has_numeric(r) for r in after_rows):
                    j += 1
                    continue
            bot_idx = j
            break
        if bot_idx is None:
            bot_idx = len(full_bands) - 1
        b_bot = full_bands[bot_idx]
        span_bands = [b for b in bands if b_top.y - 2.0 <= b.y <= b_bot.y + 2.5]
        # Verify body actually contains at least 1 row.
        body_check = [r for r in rows if b_hdr.y < r.origin_y <= b_bot.y + 1.5]
        if body_check:
            table_spans.append((b_top.y, b_hdr.y, b_bot.y, span_bands))
            i = bot_idx + 1
        else:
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
            vrows = _extract_visual_rows(page)
            bands = _extract_hlines(page)
            pages_meta.append((pno, float(page.rect.width), float(page.rect.height), vrows, bands))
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
        vrows = _strip_margin_noise(raw_vrows, ph, running_top, running_bot)
        if not vrows:
            continue
        sec_pos = len(sections)

        # Detect page-level active header (main statement title / note banner) and currency/unit.
        page_header = ""
        page_curr = ""
        page_unit = ""
        for r in vrows[:5]:
            t = _norm_text(r.text)
            if not page_header and _MAIN_TITLE_RE.match(t):
                page_header = t
                last_main_header = t
            elif "财务报表附注" in t:
                if not page_header:
                    page_header = t
                seen_note_section = True
            if _UNIT_LINE_RE.search(t):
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
                if _MAIN_TITLE_RE.match(txt) and vr.origin_y <= ph * 0.16:
                    last_heading = txt
                elif len(txt) <= 80 and (_STANDALONE_HEADING_RE.match(txt) or (vr.bold and not _UNIT_LINE_RE.search(txt))):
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
