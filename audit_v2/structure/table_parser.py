"""Generic 2D table parser: header expansion, strict column roles, T1~T5 archetype, row structure."""
from __future__ import annotations

import re
from decimal import Decimal

from audit_v2.adapters.docx_reader import detect_currency_unit
from audit_v2.models.structure import (
    ColumnRole,
    LogicalTable,
    PeriodInfo,
    TableArchetype,
    TableColumn,
    TableRow,
)
from audit_v2.models.udm import CellStyle, RawTable

from .text_utils import (
    compact,
    detect_scope,
    is_date_or_period_header,
    parse_cell_value,
    parse_period_info,
    to_simplified,
)

# Strict whitelist for explicit note-reference column headers (NEVER infer from label column).
_NOTE_COL_HEADER_RE = re.compile(
    r"^(?:附注|注)(?P<p1>[一二三四五六七八九十百\d]+)?(?:notes?(?:no\.?|number|ref\.?)?)?$|"
    r"^notes?(?:no\.?|number|ref\.?)?(?:(?:附注|注)(?P<p2>[一二三四五六七八九十百\d]+)?)?$",
    re.IGNORECASE,
)
_NOTE_CHAPTER_PREFIX_RE = re.compile(r"^(?:附注|注)([一二三四五六七八九十百\d]+)$")

_RATIO_HEADER_RE = re.compile(
    r"比例|占比|百分比|残值率|折旧率|摊销率|收益率|毛利率|净利率|资本化率|赔付率|费用率|综合成本率|股比|持股|"
    r"\bratio\b|\bpercent|\bproportion\b|\bshareholding\b|%",
    re.IGNORECASE,
)
_RATE_HEADER_RE = re.compile(
    r"汇率|折算率|利率|贴现率|折现率|exchange\s+rate|interest\s+rate|discount\s+rate|per\s+share|每股",
    re.IGNORECASE,
)
_TOTAL_COL_RE = re.compile(r"(?:合计|总计|总额|总权益|\btotal\s*equity|\btotal\b)$", re.IGNORECASE)
_SUBTOTAL_COL_RE = re.compile(r"(?:小计|sub[- ]?total)$", re.IGNORECASE)
_COL_UNIT_TAIL_RE = re.compile(
    r"(?:(?:HK|US|RMB|CNY)\s*\$?\s*['’]000(?:,000)?|\$\s*['’]000(?:,000)?|"
    r"(?:百万|十万|万|千)?(?:美元|港元|港币|人民币|元)|"
    r"\b(?:HKD|USD|RMB|CNY)\b|\s)+$",
    re.IGNORECASE,
)

_MEASURE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"百万股|千股|万股|股数|股份数目|no\.?\s*of\s*shares|number\s+of\s+shares", re.IGNORECASE), "share_count"),
    (re.compile(r"摊余成本|amortized\s+cost|amortised\s+cost", re.IGNORECASE), "amortized_cost"),
    (re.compile(r"账面净值|账面价值|净值|净额|净敞口|carrying\s+(?:amount|value)|net\s+(?:amount|book|carrying|value)", re.IGNORECASE), "net"),
    (re.compile(r"减值准备|坏账准备|跌价准备|信用损失准备|累计折旧|累计摊销|loss\s+allowance|impairment|provision|allowance", re.IGNORECASE), "provision"),
    (re.compile(r"账面余额|原值|原价|初始成本|历史成本|gross(?:\s+carrying)?", re.IGNORECASE), "gross"),
    (re.compile(r"公允价值|fair\s+value", re.IGNORECASE), "fair_value"),
    (re.compile(r"原币金额|原币|original\s+currency", re.IGNORECASE), "original_currency"),
    (re.compile(r"人民币金额|折合人民币|rmb\s+equivalent", re.IGNORECASE), "rmb_amount"),
)

_TOTAL_ROW_RE = re.compile(
    r"^(?:.*?(?:合计|总计|总额)$|"
    r"total(?:\s+[a-z0-9,&/()\- ]+)?$|"
    r"负债及股东权益总计|负债和股东权益总计|负债及权益总计|负债和权益合计|"
    r"资产总计|资产合计|负债合计|股东权益合计|权益合计|归属于母公司股东权益合计|"
    r"综合收益总额|本年综合收益总额|全面收益总额|净利润|本年利润|年度溢利|利润总额|税前利润|除税前溢利|"
    r"营业利润|营业总收入|营业收入|收入合计|营业总支出|营业支出|保险服务费用及其他费用合计|"
    r"profit\s+before\s+(?:income\s+)?tax|net\s+profit(?:\s+for\s+the\s+year)?|total\s+comprehensive\s+income|"
    r"total\s+assets|total\s+liabilities|total\s+equity(?:\s+and\s+liabilities)?)",
    re.IGNORECASE,
)
_SUBTOTAL_ROW_RE = re.compile(
    r"(?:小计|sub[- ]?total)$|"
    r"^小计[（(][^）)]+[）)]$|"
    r"^(?:经营|投资|筹资)活动(?:现金)?(?:流入|流出)小计$|"
    r"^保险服务业绩$|^投资回报$|^(?:净投资业绩|投资业绩净额)$|^分占联营公司及合资公司溢利前溢利$|"
    r"^营运资本变动前的经营活动现金流量$|^经营活动产生的现金$|^归属于母公司股东权益$|"
    r"^insurance\s+service\s+result$",
    re.IGNORECASE,
)
_NON_ADDITIVE_ROW_RE = re.compile(
    r"^(?:加权)?平均|均值|每股|earnings\s+per\s+share|weighted\s+average",
    re.IGNORECASE,
)
_MEMO_ROW_RE = re.compile(r"^(?:其中|包括|含|of\s+which|including)\s*[：:]?", re.IGNORECASE)
_DEDUCT_ROW_RE = re.compile(r"^(?:减|less|deduct)\s*[：:]", re.IGNORECASE)
_ADD_ROW_RE = re.compile(r"^(?:加|add|plus)\s*[：:]", re.IGNORECASE)

_ROLLFORWARD_ROW_RE = re.compile(
    r"^(?:年初|期初|年末|期末|于?财政(?:年初|年末)|本年(?:初|末|增加|减少|计提|转入|转出|购置|处置)|本期(?:增加|减少|计提)|"
    r"于?(?:20\d{2}\s*年)?\s*(?:1\s*月\s*1\s*日|12\s*月\s*31\s*日)|"
    r"opening|closing|at\s+1\s+january|at\s+31\s+december|as\s+at\s+(?:1\s+january|31\s+december))",
    re.IGNORECASE,
)
_ROLLFORWARD_BLOCK_RE = re.compile(
    r"^(?:原值|原价|成本|账面原值|成本或(?:重估|估值)(?:或公平值)?|"
    r"累计(?:折旧|摊销)(?:(?:和|及)(?:摊销|减值(?:准备)?))?|"
    r"(?:资产)?减值(?:准备|亏损)?|信用损失准备|账面价值|账面净值|净额|净值|公允价值|公平值|估值|"
    r"cost|accumulated\s+(?:depreciation|amorti[sz]ation)(?:\s+and\s+impairment)?|"
    r"impairment(?:\s+provision|\s+losses?)?|net\s+book\s+value|carrying\s+amount)\s*[：:]?\s*$",
    re.IGNORECASE,
)
_SECTION_ROW_RE = re.compile(
    r"^(?:资产|负债|负债：|负债:|股东权益|权益|assets|liabilities|equity|equity\s+and\s+liabilities|"
    r"attributable\s+to\s*:|earnings\s+per\s+share\s*:|"
    r"other\s+comprehensive\s+income|items\s+that\s+(?:may|will\s+not)\s+be\s+reclassified|"
    r"operating\s+activities|investing\s+activities|financing\s+activities|"
    r"一、经营活动产生的现金流量|二、投资活动产生的现金流量|三、筹资活动(?:产生|使用)的现金流量|"
    r"[\(（][一二三四五六七八九十]+[\)）]按(?:经营持续性|所有权归属)分类[：:]?|"
    r"本集团与.+的交易|本公司与.+的交易|银行存款|现金|其他货币资金)\s*$",
    re.IGNORECASE,
)

# Suffixes that indicate a wrapped continuation label line belonging to the previous row.
_WRAP_CONT_RE = re.compile(r"^(?:的投资收益|的税后净额|收益|损失|变动|资产|负债|费用|成本|净额|余额|准备|价值|折旧|摊销|金额|总额|小计|合计)")
_EQUITY_COL_RE = re.compile(r"股本|资本公积|盈余公积|未分配利润|一般风险准备|其他综合收益|少数股东权益|share\s+capital|reserves|retained\s+earnings", re.IGNORECASE)
_TEXT_COL_WORDS_RE = re.compile(r"名称|简称|注册地|地址|业务性质|关系|说明|原因|类型|备注|事项|如何应对|name|location|nature|description|relationship|key\s+audit", re.IGNORECASE)


def _detect_measure_role(header_text: str) -> str:
    norm = to_simplified(header_text or "")
    for pat, role in _MEASURE_PATTERNS:
        if pat.search(norm):
            return role
    return "default"


def _row_has_data_amount(row_texts: list[str], note_col_idxs: set[int] | None = None) -> bool:
    note_col_idxs = note_col_idxs or set()
    non_label_amt = 0
    for c_idx, txt in enumerate(row_texts):
        if c_idx in note_col_idxs:
            continue
        t = (txt or "").strip()
        if not t or is_date_or_period_header(t):
            continue
        val, kind = parse_cell_value(t)
        if kind in {"amount", "dash_zero"} and val is not None:
            # Skip bare small row numbers in col 0 like "1", "2".
            if c_idx == 0 and re.fullmatch(r"\d{1,2}", t):
                continue
            non_label_amt += 1
    return non_label_amt >= 1


def _detect_header_row_count(grid: list[list[str]], region: str) -> int:
    if not grid:
        return 0
    # Scan top rows until we hit a row with actual financial amounts (not dates/years).
    max_scan = min(10, len(grid))
    header_rows = 0
    seen_hdr_unit_or_period = False
    for r_idx in range(max_scan):
        row = grid[r_idx]
        nonempty_idxs = [ci for ci, c in enumerate(row) if c.strip()]
        nonempty = [row[ci].strip() for ci in nonempty_idxs]
        if not nonempty:
            # Blank separator row right after header rows terminates header block.
            if header_rows > 0:
                break
            header_rows += 1
            continue
        # If row has "ASSETS" / "EQUITY AND LIABILITIES" / "负债：" with no numbers, treat as section header (data starts here).
        if len(nonempty) == 1 and _SECTION_ROW_RE.fullmatch(to_simplified(nonempty[0])):
            if header_rows == 0:
                return 0
            break
        if _row_has_data_amount(row):
            # Check if every numeric cell is just a bare 4-digit year (e.g. header row ["", "2025", "2024"]).
            numeric_tokens = [
                c.strip() for c in row
                if c.strip() and parse_cell_value(c.strip())[1] in {"amount"}
            ]
            if numeric_tokens and all(re.fullmatch(r"(?:19|20)\d{2}", t) for t in numeric_tokens):
                seen_hdr_unit_or_period = True
                header_rows += 1
                continue
            break
        # A row with non-numeric label + dashes ("-") only is usually a data row (e.g. HKFRS deferred tax "-" "-").
        if region == "main" and r_idx >= 1 and len(nonempty) >= 2:
            dash_count = sum(1 for c in row if parse_cell_value(c)[1] == "dash_zero")
            has_text_hdr = any(
                _NOTE_COL_HEADER_RE.fullmatch(compact(c)) or is_date_or_period_header(c)
                for c in row
            )
            if dash_count >= 1 and not has_text_hdr:
                break
        # Otherwise check if row looks like a label-only section title inside main statement (e.g. "银行存款").
        if header_rows >= 1 and len(nonempty) == 1:
            t_simp = to_simplified(nonempty[0])
            if not is_date_or_period_header(t_simp) and not detect_scope(t_simp) != "unknown":
                break
        # After seeing a header row with explicit period/unit headers on the right, a left-only
        # bilingual label row (cols 0..1 filled, all data columns empty) starts the table body.
        row_has_hdr_sig = any(
            is_date_or_period_header(c)
            or _EXPLICIT_UNIT_DECL_RE.search(c)
            or _is_note_ref_header(c)[0]
            for c in nonempty
        )
        if (
            seen_hdr_unit_or_period
            and len(row) >= 4
            and len(nonempty_idxs) <= 2
            and max(nonempty_idxs) <= 1
            and not row_has_hdr_sig
        ):
            break
        # Beyond row 5, only continue scanning if row carries period/unit/header signals or multiple columns.
        if r_idx >= 5 and not row_has_hdr_sig and len(nonempty) < 2:
            break
        if row_has_hdr_sig:
            seen_hdr_unit_or_period = True
        header_rows += 1
    return header_rows


def _is_note_ref_header(text: str) -> tuple[bool, str]:
    c = compact(text)
    if not c:
        return False, ""
    m = _NOTE_COL_HEADER_RE.fullmatch(c)
    if m:
        prefix = m.group("p1") or m.group("p2") or ""
        return True, prefix
    return False, ""


def _is_hspan_echo(grid_row: list, c_idx: int) -> bool:
    """True if grid_row[c_idx] is a horizontal gridSpan continuation of grid_row[c_idx - 1]."""
    if c_idx <= 0 or c_idx >= len(grid_row):
        return False
    cur = grid_row[c_idx]
    prev = grid_row[c_idx - 1]
    return cur.orig_row == prev.orig_row and cur.orig_col == prev.orig_col


def _is_hspan_echo_right(grid_row: list, c_idx: int) -> bool:
    """True if grid_row[c_idx] shares its horizontal gridSpan with grid_row[c_idx + 1]."""
    if c_idx < 0 or c_idx + 1 >= len(grid_row):
        return False
    cur = grid_row[c_idx]
    nxt = grid_row[c_idx + 1]
    return cur.orig_row == nxt.orig_row and cur.orig_col == nxt.orig_col


def _collapse_hspan_jitter_columns(raw: RawTable, header_count: int) -> set[int]:
    """Identify logical columns that are purely horizontal-merge alignment echoes in data rows."""
    data_grid = raw.grid[header_count:]
    if not data_grid:
        return set()
    # A column is an alignment jitter echo if it has NO independent (non-hspan-merged) data value
    # in any data row, while another adjacent column holds the merged cell's anchor.
    col_has_independent_amt: list[int] = [0] * raw.cols
    col_has_any_amt: list[int] = [0] * raw.cols
    col_is_note_header: list[bool] = [False] * raw.cols
    col_is_period_header: list[bool] = [False] * raw.cols
    for c_idx in range(raw.cols):
        for r_idx in range(header_count):
            t = raw.grid[r_idx][c_idx].text
            if _is_note_ref_header(t)[0]:
                col_is_note_header[c_idx] = True
            if is_date_or_period_header(t):
                col_is_period_header[c_idx] = True

    for row in data_grid:
        for c_idx in range(raw.cols):
            cell = row[c_idx]
            txt = cell.text.strip()
            if not txt or is_date_or_period_header(txt):
                continue
            val, kind = parse_cell_value(txt)
            if kind not in {"amount", "dash_zero"}:
                continue
            col_has_any_amt[c_idx] += 1
            if cell.colspan == 1:
                col_has_independent_amt[c_idx] += 1

    # For any horizontal-span group covering multiple columns where some column has independent
    # amounts in other rows, the span-only jitter column can be suppressed.
    jitter: set[int] = set()
    for c_idx in range(raw.cols):
        if col_is_note_header[c_idx]:
            continue
        if col_has_any_amt[c_idx] > 0 and col_has_independent_amt[c_idx] == 0:
            # Check if an adjacent column actually owns the independent data amounts.
            neighbors = [n for n in (c_idx - 1, c_idx + 1) if 0 <= n < raw.cols]
            if any(col_has_independent_amt[n] > 0 or col_is_note_header[n] for n in neighbors):
                jitter.add(c_idx)
            elif any(
                col_has_any_amt[n] == col_has_any_amt[c_idx] and n > c_idx and col_is_period_header[n]
                for n in neighbors
            ):
                # Prefer the rightmost column of an identical period-headed span pair.
                jitter.add(c_idx)
    return jitter


def _build_columns(
    raw: RawTable,
    header_count: int,
    *,
    statement_type: str,
    default_scope: str,
    default_currency: str,
    default_unit: str,
    inherited_note_cols: dict[int, str] | None = None,
) -> list[TableColumn]:
    n_cols = raw.cols
    str_grid = [[c.text for c in row] for row in raw.grid]
    jitter_cols = _collapse_hspan_jitter_columns(raw, header_count)
    # Build header path per column from top header_count rows.
    header_paths: list[list[str]] = [[] for _ in range(n_cols)]
    for r_idx in range(header_count):
        for c_idx in range(n_cols):
            val = " ".join(str_grid[r_idx][c_idx].split()).strip()
            if val and (not header_paths[c_idx] or header_paths[c_idx][-1] != val):
                header_paths[c_idx].append(val)

    data_rows = str_grid[header_count:]
    # First pass: detect explicit note_ref columns (strict whitelist!).
    note_cols: dict[int, str] = {}
    for c_idx in range(n_cols):
        for h in header_paths[c_idx]:
            ok, prefix = _is_note_ref_header(h)
            if ok:
                if c_idx == 0:
                    vals0 = [r[0].strip() for r in data_rows if r[0].strip()]
                    if vals0:
                        long_or_zh = sum(
                            1 for v in vals0
                            if len(v) > 12 or re.search(r"[\u3400-\u9fff]{2,}", v)
                        )
                        if long_or_zh / len(vals0) >= 0.50:
                            continue
                note_cols[c_idx] = prefix
                break
    if not note_cols and inherited_note_cols:
        for c_idx, prefix in inherited_note_cols.items():
            if c_idx < n_cols:
                note_cols[c_idx] = prefix

    # Transfer any orphaned period/scope header from a suppressed jitter column to its owning neighbor.
    for c_idx in jitter_cols:
        if not header_paths[c_idx]:
            continue
        target = None
        for n in (c_idx + 1, c_idx - 1):
            if 0 <= n < n_cols and n not in jitter_cols and n not in note_cols:
                target = n
                break
        if target is not None and not any(is_date_or_period_header(h) for h in header_paths[target]):
            for h in header_paths[c_idx]:
                if is_date_or_period_header(h) and h not in header_paths[target]:
                    header_paths[target].append(h)

    # Infer table-level fallback year from header paths or title/active header.
    fallback_year: int | None = None
    for hp in header_paths:
        for h in hp:
            pi = parse_period_info(h, statement_type=statement_type)
            if pi.year:
                fallback_year = pi.year
                break
        if fallback_year:
            break
    if fallback_year is None:
        pi_hdr = parse_period_info(raw.active_header, statement_type=statement_type)
        fallback_year = pi_hdr.year

    # Build TableColumn objects.
    columns: list[TableColumn] = []
    for c_idx in range(n_cols):
        hp = tuple(header_paths[c_idx])
        joined = " | ".join(hp)
        leaf = hp[-1] if hp else ""

        # Check note_ref first (strict whitelist).
        if c_idx in note_cols:
            columns.append(
                TableColumn(
                    col_idx=c_idx,
                    role=ColumnRole.NOTE_REF,
                    header_path=hp,
                    scope=default_scope,
                    note_chapter_prefix=note_cols[c_idx],
                )
            )
            continue

        if c_idx in jitter_cols:
            columns.append(
                TableColumn(
                    col_idx=c_idx,
                    role=ColumnRole.TEXT,
                    header_path=hp,
                    scope=default_scope,
                )
            )
            continue

        # Gather column cell statistics in data rows.
        nonempty = [r[c_idx].strip() for r in data_rows if r[c_idx].strip()]
        amt_hits = 0
        dash_hits = 0
        pct_hits = 0
        text_hits = 0
        for v in nonempty:
            if is_date_or_period_header(v):
                text_hits += 1
                continue
            val, kind = parse_cell_value(v)
            if kind == "amount":
                amt_hits += 1
            elif kind == "dash_zero":
                dash_hits += 1
            elif kind == "percent":
                pct_hits += 1
            else:
                text_hits += 1

        # Determine column role.
        role = ColumnRole.TEXT
        if _TEXT_COL_WORDS_RE.search(to_simplified(joined)) and amt_hits == 0:
            role = ColumnRole.TEXT
        elif _RATIO_HEADER_RE.search(to_simplified(joined)) or (pct_hits > 0 and pct_hits >= amt_hits):
            role = ColumnRole.RATIO
        elif _RATE_HEADER_RE.search(to_simplified(leaf)) or (
            _RATE_HEADER_RE.search(to_simplified(joined)) and not _TOTAL_COL_RE.search(compact(leaf))
        ):
            role = ColumnRole.RATE
        elif (amt_hits + dash_hits) > 0 and (amt_hits + dash_hits) >= text_hits:
            role = ColumnRole.AMOUNT
        elif nonempty and text_hits > (amt_hits + dash_hits):
            role = ColumnRole.LABEL if c_idx == 0 else ColumnRole.TEXT
        elif c_idx == 0:
            role = ColumnRole.LABEL
        elif not nonempty and header_count == 0:
            role = ColumnRole.TEXT

        # Scope & period & measure_role for amount columns.
        col_scope = detect_scope(joined)
        if col_scope == "unknown":
            col_scope = default_scope
        # Parse period using THIS column's own year from header_path first (fixes "2024年" / "12月31日" split headers!).
        col_year: int | None = None
        for h in hp:
            m_yr = re.search(r"((?:19|20)\d{2})", h)
            if m_yr:
                col_year = int(m_yr.group(1))
                break
        period = PeriodInfo()
        if len(hp) >= 2:
            p_joined = parse_period_info(" ".join(hp), fallback_year=col_year or fallback_year, statement_type=statement_type)
            if p_joined.kind != "unknown":
                period = p_joined
        if period.kind == "unknown":
            for h in reversed(hp):
                p_cand = parse_period_info(h, fallback_year=col_year or fallback_year, statement_type=statement_type)
                if p_cand.kind != "unknown":
                    period = p_cand
                    break
        if period.kind == "unknown" and fallback_year and statement_type in {"资产负债表"}:
            pass
        elif period.kind == "unknown" and len(hp) == 0 and fallback_year:
            period = PeriodInfo(kind="year", label=f"{fallback_year:04d}", year=fallback_year)

        col_curr, col_unit = detect_currency_unit(joined)
        measure_role = _detect_measure_role(leaf)
        if measure_role == "default":
            measure_role = _detect_measure_role(joined)

        leaf_c = compact(_COL_UNIT_TAIL_RE.sub("", to_simplified(leaf)))
        is_sub_col = bool(_SUBTOTAL_COL_RE.search(leaf_c))
        is_tot_col = bool(_TOTAL_COL_RE.search(leaf_c)) and not is_sub_col
        group_key = hp[:-1] if len(hp) > 1 else ()

        columns.append(
            TableColumn(
                col_idx=c_idx,
                role=role,
                header_path=hp,
                scope=col_scope,
                period=period,
                measure_role=measure_role,
                currency=col_curr or default_currency,
                unit=col_unit or default_unit,
                is_total_col=is_tot_col,
                is_subtotal_col=is_sub_col,
                group_key=group_key,
            )
        )

    # Split paired dual-date parent headers (e.g. '于2025年12月31日 于2024年12月31日' spanning 2k columns).
    _pair_date_re = re.compile(r"于?(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
    ci_p = 0
    while ci_p < len(columns):
        hp0 = columns[ci_p].header_path
        if columns[ci_p].role != ColumnRole.AMOUNT or len(hp0) < 2:
            ci_p += 1
            continue
        parent_txt = to_simplified(hp0[0])
        dm = list(_pair_date_re.finditer(parent_txt))
        if len(dm) == 2 and dm[0].group(1) != dm[1].group(1):
            run_end = ci_p + 1
            while (
                run_end < len(columns)
                and columns[run_end].role == ColumnRole.AMOUNT
                and columns[run_end].header_path
                and columns[run_end].header_path[0] == hp0[0]
            ):
                run_end += 1
            run_len = run_end - ci_p
            if run_len >= 2 and run_len % 2 == 0:
                half = run_len // 2
                p1 = parse_period_info(dm[0].group(0), statement_type=statement_type)
                p2 = parse_period_info(dm[1].group(0), statement_type=statement_type)
                if p1.kind != "unknown" and p2.kind != "unknown":
                    for k in range(half):
                        columns[ci_p + k].period = p1
                        columns[ci_p + half + k].period = p2
            ci_p = run_end
            continue
        ci_p += 1

    # Single-period propagation: if all dated AMOUNT columns in this table share the exact same PeriodInfo,
    # propagate it to the remaining undated AMOUNT columns (e.g. multi-segment single-year tables).
    amt_dated_sigs = {
        (
            c.period.kind,
            c.period.year,
            c.period.label,
            c.period.start_date,
            c.period.end_date,
            c.period.balance_edge,
        )
        for c in columns
        if c.role == ColumnRole.AMOUNT and c.period.kind != "unknown"
    }
    if len(amt_dated_sigs) == 1:
        sig = next(iter(amt_dated_sigs))
        shared_p = PeriodInfo(
            kind=sig[0], year=sig[1], label=sig[2],
            start_date=sig[3], end_date=sig[4], balance_edge=sig[5],
        )
        for c in columns:
            if c.role == ColumnRole.AMOUNT and c.period.kind == "unknown":
                c.period = shared_p

    # Ensure at least one label column exists when col 0 is non-numeric text or empty header.
    if columns and not any(c.role == ColumnRole.LABEL for c in columns):
        for c in columns:
            if c.role == ColumnRole.TEXT:
                c.role = ColumnRole.LABEL
                break
    return columns


_EN_WRAP_START_RE = re.compile(r"^(?:[a-z]|[,()（）])")
_ZH_WRAP_END_RE = re.compile(r"(?:的|之|及|与|和|、|，|,|╱|/|（|\()$")
_BULLET_START_RE = re.compile(r"^[–—\-•·]")


def _detect_bilingual_label_cols(
    columns: list[TableColumn],
    data_rows: list[list[str]],
) -> tuple[int, int] | None:
    """Detect side-by-side (en_col_idx, zh_col_idx) label columns left of all AMOUNT columns."""
    if len(columns) < 3 or not data_rows:
        return None
    amt_idxs = [c.col_idx for c in columns if c.role == ColumnRole.AMOUNT]
    if not amt_idxs:
        return None
    first_amt = min(amt_idxs)
    if first_amt < 2:
        return None
    c0, c1 = columns[0], columns[1]
    if c0.role != ColumnRole.LABEL or c1.role != ColumnRole.TEXT:
        return None
    if _TEXT_COL_WORDS_RE.search(to_simplified(" ".join(c1.header_path))):
        return None

    def _lang_stats(col_idx: int) -> tuple[int, float, float]:
        vals = [r[col_idx].strip() for r in data_rows if col_idx < len(r) and r[col_idx].strip()]
        if not vals:
            return 0, 0.0, 0.0
        en_cnt = sum(1 for v in vals if re.search(r"[A-Za-z]", v))
        zh_cnt = sum(1 for v in vals if re.search(r"[\u3400-\u9fff]", v))
        n = len(vals)
        return n, en_cnt / n, zh_cnt / n

    n0, en0, zh0 = _lang_stats(0)
    n1, en1, zh1 = _lang_stats(1)
    if n0 == 0 or n1 == 0:
        return None
    if en0 >= 0.60 and zh0 < 0.25 and zh1 >= 0.50:
        c1.role = ColumnRole.LABEL
        return (0, 1)
    if en1 >= 0.60 and zh1 < 0.25 and zh0 >= 0.50:
        c1.role = ColumnRole.LABEL
        return (1, 0)
    return None


def _join_zh_lines(parts: list[str]) -> str:
    return "".join(p.strip() for p in parts if p.strip()).strip()


def _join_en_lines(parts: list[str]) -> str:
    return " ".join(p.strip() for p in parts if p.strip()).strip()


def _extract_row_label(grid_row: list, columns: list[TableColumn]) -> tuple[str, CellStyle]:
    label_idxs = [c.col_idx for c in columns if c.role == ColumnRole.LABEL]
    if not label_idxs:
        # Fallback: first non-amount, non-note_ref column.
        for c in columns:
            if c.role not in {ColumnRole.AMOUNT, ColumnRole.NOTE_REF, ColumnRole.RATIO, ColumnRole.RATE}:
                label_idxs.append(c.col_idx)
                break
    parts: list[str] = []
    chosen_style = CellStyle()
    for c_idx in label_idxs:
        if c_idx < len(grid_row):
            cell = grid_row[c_idx]
            txt = " ".join(cell.text.split()).strip()
            if txt and txt not in parts:
                parts.append(txt)
                if chosen_style == CellStyle():
                    chosen_style = cell.style
    return " ".join(parts).strip(), chosen_style


def _is_total_or_subtotal_label(label: str) -> tuple[bool, bool]:
    simp = to_simplified(label or "").strip()
    c = compact(simp)
    if not c or _NON_ADDITIVE_ROW_RE.search(c):
        return False, False
    if _SUBTOTAL_ROW_RE.search(simp) or _SUBTOTAL_ROW_RE.search(c):
        return False, True
    if _TOTAL_ROW_RE.search(simp) or _TOTAL_ROW_RE.search(c):
        return True, False
    return False, False


_MAJOR_BOUNDARY_SEC_RE = re.compile(
    r"^(?:资产|负债|权益|股东权益|所有者权益|本公司股东应占资本及储备|assets|liabilities|equity|"
    r"表示为|呈列为|represented\s+by|注|附注|notes?)[：:]?\s*$|"
    r"^[（(][a-z][)）]\s+\S",
    re.IGNORECASE,
)
_NET_ASSET_DATA_RE = re.compile(r"^(?:资产净值|净资产|netassets)$", re.IGNORECASE)


def _apply_unlabeled_rule_subtotals(rows: list[TableRow]) -> None:
    """Classify unlabeled horizontal-rule numeric rows structurally as subtotal vs total.

    Strictly border/structure-driven (zero numeric guessing). Only activates when the table
    contains >= 2 labeled amount rows so facing-spread right-hand continuation pages stay
    unlabeled without forged '合计' labels.
    """
    labeled_amt_count = sum(
        1 for r in rows
        if not r.is_section_header and r.has_any_amount and r.raw_label.strip()
    )
    if labeled_amt_count < 2:
        return

    n = len(rows)
    for i, r in enumerate(rows):
        if r.is_section_header or not r.has_any_amount or r.raw_label.strip() or r.label.strip():
            continue
        prev_data = next(
            (rows[k] for k in range(i - 1, -1, -1) if not rows[k].is_section_header and rows[k].has_any_amount),
            None,
        )
        if prev_data is None:
            continue
        has_rule = (
            r.has_top_border
            or r.has_bottom_border
            or r.is_double_bottom
            or prev_data.has_bottom_border
        )
        if not has_rule:
            continue
        if r.is_double_bottom:
            r.is_total = True
            r.is_subtotal = False
            r.label = "合计"
            r.raw_label = ""
            continue
        # Scan forward within the same section until a major/sub-section boundary.
        has_more_in_section = False
        for k in range(i + 1, n):
            nxt = rows[k]
            nxt_simp = to_simplified(nxt.label).strip()
            if nxt.is_section_header:
                if _MAJOR_BOUNDARY_SEC_RE.search(nxt_simp):
                    break
                continue
            if not nxt.has_any_amount:
                continue
            nxt_norm = compact(nxt_simp).lower()
            if _NET_ASSET_DATA_RE.fullmatch(nxt_norm):
                break
            if nxt.is_memo:
                continue
            if nxt.raw_label.strip():
                has_more_in_section = True
                break
        if has_more_in_section:
            r.is_subtotal = True
            r.is_total = False
            r.label = "小计"
        else:
            r.is_total = True
            r.is_subtotal = False
            r.label = "合计"
        r.raw_label = ""


def _classify_archetype(
    rows: list[TableRow],
    columns: list[TableColumn],
    statement_type: str,
) -> TableArchetype:
    amt_cols = [c for c in columns if c.role == ColumnRole.AMOUNT]
    if not amt_cols or not any(r.has_any_amount for r in rows):
        return TableArchetype.T5_NON_ARITHMETIC

    if statement_type == "股东权益变动表":
        return TableArchetype.T3_MATRIX_2D

    # Check T2 Rollforward: contains opening/closing movement rows OR rollforward blocks.
    rf_blocks = sum(1 for r in rows if r.block_name)
    rf_edges = sum(
        1 for r in rows
        if _ROLLFORWARD_ROW_RE.search(to_simplified(r.label))
    )
    has_opening = any(
        re.search(r"年初|期初|财政年初|opening|1\s*january|1\s*月\s*1\s*日|20\d{2}\s*年\s*12\s*月\s*31\s*日", to_simplified(r.label), re.IGNORECASE)
        for r in rows
    )
    has_closing = any(
        re.search(r"年末|期末|财政年末|closing|31\s*december|12\s*月\s*31\s*日", to_simplified(r.label), re.IGNORECASE)
        for r in rows
    )
    if (has_opening and has_closing and (rf_edges >= 2 or rf_blocks >= 2)) or (
        rf_blocks >= 4 and has_closing
    ):
        return TableArchetype.T2_ROLLFORWARD

    # Check T4 Multi-measure columns (e.g. gross / provision / net OR original_currency / rmb_amount).
    measures = {c.measure_role for c in amt_cols if c.measure_role != "default"}
    if {"gross", "provision", "net"}.issubset(measures) or (
        "gross" in measures and "net" in measures
    ) or ("original_currency" in measures and "rmb_amount" in measures):
        return TableArchetype.T4_MEASURE_COLUMNS
    if len(measures) >= 2 and ("provision" in measures and ("net" in measures or "gross" in measures)):
        return TableArchetype.T4_MEASURE_COLUMNS

    # Check T3 2D matrix: has horizontal total/subtotal column AND vertical total/subtotal row.
    has_h_total = any(c.is_total_col or c.is_subtotal_col for c in amt_cols)
    has_v_total = any(r.is_total or r.is_subtotal for r in rows)
    if has_h_total and has_v_total and len(amt_cols) >= 3:
        return TableArchetype.T3_MATRIX_2D
    if has_h_total and len(amt_cols) >= 3 and statement_type == "附注":
        return TableArchetype.T3_MATRIX_2D

    # Check if table is just a policy/ratio table with no additive structure.
    if len(amt_cols) == 0:
        return TableArchetype.T5_NON_ARITHMETIC

    return TableArchetype.T1_VERTICAL_SUM


def _detect_signed_expense(rows: list[TableRow], statement_type: str) -> bool:
    """Return True if expenses/costs are presented as negative numbers in parentheses."""
    if statement_type not in {"利润表", "全面收益表", "现金流量表"}:
        return False
    neg_hits = 0
    pos_hits = 0
    for r in rows:
        simp = to_simplified(r.label)
        if re.search(r"营业支出|费用|成本|税金及附加|所得税|expenses?|finance\s+costs?|income\s+tax|cash\s+outflow|流出", simp, re.IGNORECASE):
            for v in r.values.values():
                if v is None or v == 0:
                    continue
                if v < 0:
                    neg_hits += 1
                else:
                    pos_hits += 1
    return neg_hits >= pos_hits and neg_hits > 0


_EXPLICIT_UNIT_DECL_RE = re.compile(
    r"(?:单位|列示|以.+?(?:元|港元|港币|美元)(?:为?单位|列示)?|"
    r"expressed\s+in\s+(?:hong\s+kong\s+dollars?|u\.?s\.?\s+dollars?|renminbi)|"
    r"in\s+(?:millions?|thousands?)|['’]000|"
    r"^(?:百万|十万|万|千)(?:美元|港元|港币|人民币|元)(?:[，,、\s].*)?$|"
    r"[（(]\s*(?:人民币|人民幣|港元|港币|港幣|美元|RMB|CNY|HKD|USD)?\s*(?:百万|百萬元|十万|十萬元|万|萬元|千)?(?:美元|港元|港币|港幣|元)\s*[）)])",
    re.IGNORECASE,
)
_NARRATIVE_AMOUNT_UNIT_RE = re.compile(
    r"\d[\d,.，]*\s*(?:百万|十万|万|千|亿)?(?:美元|港元|港币|港幣|人民币|人民幣|元)",
    re.IGNORECASE,
)
_BROKEN_UNIT_FRAG_RE = re.compile(r"^[万萬元千百亿]*(?:美元|港元|港币|元)[）)。，、]")


def _detect_table_currency_unit(active_header: str, context_lines: tuple[str, ...]) -> tuple[str, str]:
    """Detect (currency, unit) from explicit table declarations without prose amount pollution."""
    for line in reversed(context_lines[-3:]):
        s = " ".join((line or "").split()).strip()
        if not s:
            continue
        if _BROKEN_UNIT_FRAG_RE.match(s):
            continue
        if _NARRATIVE_AMOUNT_UNIT_RE.search(s):
            continue
        # Skip narrative prose sentences that aren't standalone unit declarations.
        if ("。" in s or "；" in s) and len(s) > 35:
            continue
        if not _EXPLICIT_UNIT_DECL_RE.search(s):
            continue
        curr, unit = detect_currency_unit(s)
        if curr or unit:
            return curr, unit
    return detect_currency_unit(active_header)


def parse_raw_table(
    raw: RawTable,
    *,
    table_id: str,
    region: str,
    statement_type: str,
    title: str,
    subtitle: str = "",
    note_path: str = "",
    default_scope: str = "unknown",
    default_currency: str = "",
    default_unit: str = "",
    inherited_note_cols: dict[int, str] | None = None,
) -> LogicalTable:
    """Parse a single RawTable into a structured LogicalTable."""
    str_grid = [[c.text for c in row] for row in raw.grid]
    header_count = _detect_header_row_count(str_grid, region)
    # Use table-specific currency/unit if declared in active header or preceding lines.
    hdr_curr, hdr_unit = _detect_table_currency_unit(raw.active_header, raw.context_lines)
    eff_curr = hdr_curr or raw.currency or default_currency
    eff_unit = hdr_unit or raw.unit or default_unit

    columns = _build_columns(
        raw,
        header_count,
        statement_type=statement_type,
        default_scope=default_scope,
        default_currency=eff_curr,
        default_unit=eff_unit,
        inherited_note_cols=inherited_note_cols,
    )
    # Backfill currency/unit from explicit header declarations (e.g. "百万美元" or "2025 $’000 千元")
    # when table header / context / defaults left them empty.
    if not eff_curr or not eff_unit:
        for col in columns:
            if col.role not in {ColumnRole.LABEL, ColumnRole.AMOUNT}:
                continue
            for hpart in col.header_path:
                hs = " ".join((hpart or "").split()).strip()
                if not hs or _NARRATIVE_AMOUNT_UNIT_RE.search(hs):
                    continue
                if _EXPLICIT_UNIT_DECL_RE.search(hs):
                    hc, hu = detect_currency_unit(hs)
                    if hc and not eff_curr:
                        eff_curr = hc
                    if hu and not eff_unit:
                        eff_unit = hu
        if eff_curr or eff_unit:
            for col in columns:
                if col.role == ColumnRole.AMOUNT:
                    if not col.currency and eff_curr:
                        col.currency = eff_curr
                    if not col.unit and eff_unit:
                        col.unit = eff_unit
    bilingual_cols = _detect_bilingual_label_cols(columns, str_grid[header_count:])
    amt_col_idxs = {c.col_idx for c in columns if c.role == ColumnRole.AMOUNT}
    note_col_idxs = {c.col_idx for c in columns if c.role == ColumnRole.NOTE_REF}

    rows: list[TableRow] = []
    current_block = ""
    pending_label_prefix = ""
    pending_en: list[str] = []
    pending_zh: list[str] = []
    in_memo_group = False
    memo_group_indent = -1

    for r_idx in range(header_count, raw.rows):
        grid_row = raw.grid[r_idx]
        en_txt = ""
        zh_txt = ""
        if bilingual_cols is not None:
            en_idx, zh_idx = bilingual_cols
            en_txt = " ".join(grid_row[en_idx].text.split()).strip() if en_idx < len(grid_row) else ""
            zh_txt = " ".join(grid_row[zh_idx].text.split()).strip() if zh_idx < len(grid_row) else ""
            lbl_style = grid_row[zh_idx].style if zh_txt and zh_idx < len(grid_row) else (
                grid_row[en_idx].style if en_idx < len(grid_row) else CellStyle()
            )
            label = zh_txt or en_txt
        else:
            label, lbl_style = _extract_row_label(grid_row, columns)
        # Note reference values strictly from NOTE_REF columns ONLY.
        note_ref_by_col: dict[int, str] = {}
        first_note_ref = ""
        for nc_idx in sorted(note_col_idxs):
            if nc_idx < len(grid_row):
                nval = " ".join(grid_row[nc_idx].text.split()).strip()
                if nval and not _is_note_ref_header(nval)[0]:
                    note_ref_by_col[nc_idx] = nval
                    if not first_note_ref:
                        first_note_ref = nval

        values: dict[int, Decimal | None] = {}
        raw_cells: dict[int, str] = {}
        cell_styles: dict[int, CellStyle] = {}
        has_top = False
        has_bot = False
        is_dbl_bot = False
        is_bold = lbl_style.bold
        for c_idx in amt_col_idxs:
            if c_idx < len(grid_row):
                cell = grid_row[c_idx]
                raw_cells[c_idx] = cell.text
                cell_styles[c_idx] = cell.style
                val, kind = parse_cell_value(cell.text)
                values[c_idx] = val if kind in {"amount", "dash_zero"} else None
                if cell.style.has_top_border:
                    has_top = True
                if cell.style.has_bottom_border:
                    has_bot = True
                if cell.style.is_double_bottom:
                    is_dbl_bot = True
                if cell.style.bold:
                    is_bold = True

        has_amt = any(v is not None for v in values.values())
        if not label and not has_amt and not first_note_ref:
            continue

        full_en = ""
        if bilingual_cols is not None:
            en_idx, zh_idx = bilingual_cols
            # Text-only row: either fold into following wrapped line, or emit section/block header.
            if label and not has_amt and not first_note_ref:
                simp_lbl = to_simplified(label)
                if _ROLLFORWARD_BLOCK_RE.fullmatch(simp_lbl):
                    current_block = simp_lbl.rstrip("：: ")
                    full_en_cur = _join_en_lines(pending_en + ([en_txt] if en_txt else []))
                    full_zh_cur = _join_zh_lines(pending_zh + ([zh_txt] if zh_txt else []))
                    out_lbl = full_zh_cur or full_en_cur
                    out_raw = f"{full_zh_cur} | {full_en_cur}" if (full_zh_cur and full_en_cur) else out_lbl
                    rows.append(
                        TableRow(
                            row_idx=len(rows),
                            phys_table_no=raw.table_no,
                            phys_row_idx=r_idx,
                            label=out_lbl,
                            raw_label=out_raw,
                            indent=lbl_style.effective_indent,
                            bold=is_bold,
                            is_section_header=True,
                            block_name=current_block,
                        )
                    )
                    pending_en.clear()
                    pending_zh.clear()
                    pending_label_prefix = ""
                    continue
                is_wrap_cont = False
                if (
                    not _SECTION_ROW_RE.fullmatch(simp_lbl)
                    and not _SECTION_ROW_RE.fullmatch(to_simplified(en_txt))
                    and not re.search(r"[：:]$", simp_lbl)
                    and not re.search(r":$", en_txt)
                    and r_idx + 1 < raw.rows
                ):
                    nxt_row = raw.grid[r_idx + 1]
                    nxt_en = " ".join(nxt_row[en_idx].text.split()).strip() if en_idx < len(nxt_row) else ""
                    nxt_zh = " ".join(nxt_row[zh_idx].text.split()).strip() if zh_idx < len(nxt_row) else ""
                    nxt_zh_simp = to_simplified(nxt_zh)
                    if nxt_en and _EN_WRAP_START_RE.match(nxt_en):
                        is_wrap_cont = True
                    elif (
                        not nxt_en
                        and nxt_zh
                        and not _BULLET_START_RE.match(nxt_zh)
                        and not _SECTION_ROW_RE.fullmatch(nxt_zh_simp)
                        and not _ROLLFORWARD_BLOCK_RE.fullmatch(nxt_zh_simp)
                    ):
                        is_wrap_cont = True
                    elif (
                        zh_txt
                        and _ZH_WRAP_END_RE.search(zh_txt)
                        and nxt_zh
                        and not _BULLET_START_RE.match(nxt_zh)
                    ):
                        is_wrap_cont = True
                if is_wrap_cont:
                    if en_txt:
                        pending_en.append(en_txt)
                    if zh_txt:
                        pending_zh.append(zh_txt)
                    continue
                full_en_cur = _join_en_lines(pending_en + ([en_txt] if en_txt else []))
                full_zh_cur = _join_zh_lines(pending_zh + ([zh_txt] if zh_txt else []))
                out_lbl = full_zh_cur or full_en_cur
                out_raw = f"{full_zh_cur} | {full_en_cur}" if (full_zh_cur and full_en_cur) else out_lbl
                pending_en.clear()
                pending_zh.clear()
                pending_label_prefix = ""
                rows.append(
                    TableRow(
                        row_idx=len(rows),
                        phys_table_no=raw.table_no,
                        phys_row_idx=r_idx,
                        label=out_lbl,
                        raw_label=out_raw,
                        indent=lbl_style.effective_indent,
                        bold=is_bold,
                        is_section_header=True,
                        block_name=current_block,
                    )
                )
                continue
            # Data row with amounts or note ref: merge any accumulated wrapped prefix.
            full_en = _join_en_lines(pending_en + ([en_txt] if en_txt else []))
            full_zh = _join_zh_lines(pending_zh + ([zh_txt] if zh_txt else []))
            pending_en.clear()
            pending_zh.clear()
            pending_label_prefix = ""
            label = full_zh or full_en
            raw_lbl = f"{full_zh} | {full_en}" if (full_zh and full_en) else label
        else:
            # Merge wrapped continuation label lines (e.g. "其中：对联营企业和合营企业" / "的投资收益").
            if label and not has_amt and not first_note_ref:
                simp_lbl = to_simplified(label)
                if _ROLLFORWARD_BLOCK_RE.fullmatch(simp_lbl):
                    current_block = simp_lbl.rstrip("：: ")
                    rows.append(
                        TableRow(
                            row_idx=len(rows),
                            phys_table_no=raw.table_no,
                            phys_row_idx=r_idx,
                            label=label,
                            raw_label=label,
                            indent=lbl_style.effective_indent,
                            bold=is_bold,
                            is_section_header=True,
                            block_name=current_block,
                        )
                    )
                    pending_label_prefix = ""
                    continue
                if not _SECTION_ROW_RE.fullmatch(simp_lbl) and not re.search(r"[：:]$", simp_lbl):
                    if r_idx + 1 < raw.rows:
                        nxt_lbl, _ = _extract_row_label(raw.grid[r_idx + 1], columns)
                        if nxt_lbl and _WRAP_CONT_RE.search(to_simplified(nxt_lbl)):
                            pending_label_prefix = f"{pending_label_prefix}{label}" if pending_label_prefix else label
                            continue
                pending_label_prefix = ""
                rows.append(
                    TableRow(
                        row_idx=len(rows),
                        phys_table_no=raw.table_no,
                        phys_row_idx=r_idx,
                        label=label,
                        raw_label=label,
                        indent=lbl_style.effective_indent,
                        bold=is_bold,
                        is_section_header=True,
                        block_name=current_block,
                    )
                )
                continue

            raw_lbl = label
            if pending_label_prefix:
                label = f"{pending_label_prefix}{label}"
                pending_label_prefix = ""

        # If the primary label column is blank but a TEXT column left of the first AMOUNT column
        # holds text (e.g. a '币种' column containing '其他' or '小计'), use it before synthesizing '合计'.
        if not label and has_amt and amt_col_idxs:
            first_amt_idx = min(amt_col_idxs)
            for c in columns:
                if c.role == ColumnRole.TEXT and c.col_idx < first_amt_idx and c.col_idx < len(grid_row):
                    alt_txt = " ".join(grid_row[c.col_idx].text.split()).strip()
                    if alt_txt:
                        label = alt_txt
                        raw_lbl = alt_txt
                        break

        simp_lbl = to_simplified(label)
        is_total, is_subtotal = _is_total_or_subtotal_label(label)
        if not is_total and not is_subtotal and full_en:
            is_total, is_subtotal = _is_total_or_subtotal_label(full_en)
        is_memo = bool(_MEMO_ROW_RE.search(simp_lbl))
        cur_indent = lbl_style.effective_indent
        if is_memo:
            in_memo_group = True
            prev_normal = next(
                (r.indent for r in reversed(rows) if not r.is_section_header and not r.is_memo),
                cur_indent,
            )
            memo_group_indent = prev_normal if cur_indent > prev_normal else cur_indent
        elif in_memo_group:
            if (
                not is_total
                and not is_subtotal
                and (
                    cur_indent > memo_group_indent + 200
                    or re.search(r"终止确认收益|derecognition", simp_lbl, re.IGNORECASE)
                )
            ):
                is_memo = True
            else:
                in_memo_group = False
                memo_group_indent = -1

        sign_hint = -1 if _DEDUCT_ROW_RE.search(simp_lbl) else 1
        rows.append(
            TableRow(
                row_idx=len(rows),
                phys_table_no=raw.table_no,
                phys_row_idx=r_idx,
                label=label,
                raw_label=raw_lbl,
                note_ref_raw=first_note_ref,
                note_ref_by_col=note_ref_by_col,
                values=values,
                raw_cells=raw_cells,
                cell_styles=cell_styles,
                indent=cur_indent,
                bold=is_bold,
                has_top_border=has_top,
                has_bottom_border=has_bot,
                is_double_bottom=is_dbl_bot,
                is_section_header=False,
                is_memo=is_memo,
                is_total=is_total,
                is_subtotal=is_subtotal,
                sign_hint=sign_hint,
                block_name=current_block,
            )
        )

    _apply_unlabeled_rule_subtotals(rows)
    archetype = _classify_archetype(rows, columns, statement_type)
    is_signed = _detect_signed_expense(rows, statement_type)
    return LogicalTable(
        table_id=table_id,
        region=region,
        statement_type=statement_type,
        title=title,
        subtitle=subtitle,
        note_path=note_path,
        scope=default_scope,
        currency=eff_curr,
        unit=eff_unit,
        archetype=archetype,
        phys_table_nos=(raw.table_no,),
        header_row_count=header_count,
        columns=columns,
        rows=rows,
        is_signed_expense_presentation=is_signed,
        context_lines=raw.context_lines,
    )


def parse_logical_table(raw: RawTable, **kwargs) -> LogicalTable:
    return parse_raw_table(raw, **kwargs)
