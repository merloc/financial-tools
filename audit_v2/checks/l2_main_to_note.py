"""Phase 4: Deterministic L2 main-statement to note cross-check engine.

Strictly structural & semantic — NEVER picks a candidate because its amount is closest.
Handles:
- Strict NOTE_REF column source (0 fake note references)
- Chapter prefix synthesis (e.g. '附注六' + '46' -> '6.46')
- Dual-scope compound note references ('8/56(1)' -> 合并: '8', 母公司: '56(1)')
- Single-note dual-scope honest 'scope_not_disclosed' classification
- T1 / T2 (rollforward carrying amount) / T3 / T4 (net > amortized > rmb > default) locators
- Bilingual accounting label normalization & expense presentation sign alignment
- Automatic unit conversion (e.g. 元 / 千元 / 万元 / 百万元)
- Strict narrative amount fallback when disclosed only in note prose
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from audit_v2.adapters.docx_reader import detect_currency_unit
from audit_v2.models.checks import AuditCheck, CheckLevel, CheckStatus, EvidenceRef
from audit_v2.models.structure import (
    DocumentStructure,
    LogicalTable,
    OutlineNode,
    PeriodInfo,
    TableArchetype,
    TableColumn,
    TableRow,
)
from audit_v2.structure.text_utils import (
    canonicalize_note_path,
    compact,
    detect_scope,
    to_simplified,
    unit_multiplier,
)

from .common import (
    build_numeric_check,
    format_col_period,
    make_check_id,
    normalize_acct_label,
)

# Measure-role priority for matching a main balance sheet / income statement line.
_MEASURE_PRIORITY = {
    "net": 0,
    "amortized_cost": 1,
    "rmb_amount": 2,
    "fair_value": 3,
    "default": 4,
    "gross": 5,
    "provision": 9,
    "original_currency": 99,
}

_EXPENSE_LABEL_RE = re.compile(
    r"支付|分出保费|提取.*准备金|赔付支出|退保金|保单红利|分保费用|手续费|佣金|管理费|"
    r"费用|支出|成本|损失|税金|所得税|减值|财务损失|净流出|"
    r"expenses?|costs?|losses?|loss|income\s+tax|finance\s+expenses?|impairment|"
    r"cash\s+paid|outflows?",
    re.IGNORECASE,
)
_LIABILITY_OFFSET_RE = re.compile(
    r"递延所得税负债|deferred\s*(?:income\s*)?tax\s*liabilities?",
    re.IGNORECASE,
)
_CLOSING_ROW_RE = re.compile(
    r"^(?:年末|期末)(?:余额|未分配利润|账面价值|净值|金额)?$|^(?:at|asat)?31december|^closing|"
    r"年末账面价值|期末账面价值|^20\d{2}年12月31日$|^20\d{2}[-/.]12[-/.]31$",
    re.IGNORECASE,
)
_OPENING_ROW_RE = re.compile(
    r"^(?:年初|期初)(?:余额|未分配利润|账面价值|净值|金额)?$|^(?:at|asat)?1january|^opening|"
    r"^20\d{2}年1月1日$|^20\d{2}[-/.]0?1[-/.]0?1$",
    re.IGNORECASE,
)
_POINT_CLOSING_COL_RE = re.compile(
    r"年末余额|期末余额|年末数|期末数|closing|at31december|asat31december|12月31日",
    re.IGNORECASE,
)
_POINT_MOVEMENT_COL_RE = re.compile(
    r"年初余额|期初余额|年初数|期初数|本年增加|本期增加|本年减少|本期减少|"
    r"赔付|转回|核销|其他变动|opening|additions|disposals|movements",
    re.IGNORECASE,
)
_AUX_NOTE_TABLE_RE = re.compile(
    r"减值准备(?:余额)?变动|坏账准备(?:余额)?变动|信用损失准备|未确认(?:的)?递延所得税|"
    r"逾期|账龄|到期期限|重要联营|主要财务信息|税率调节|租赁负债|"
    r"reconciliation|allowance\s+movement|unrecogni[sz]ed|maturity|financial\s+information\s+of|"
    r"loss\s+allowance\s+for|tax\s+rate",
    re.IGNORECASE,
)
_SUBSIDIARY_QUALIFIER_RE = re.compile(r"^(?:其他|其中|包括|除|other)|分出|摊回|^(?:法定|任意)", re.IGNORECASE)
_DEFERRED_TAX_TEMP_DIFF_RE = re.compile(r"暂时性差异|temporarydifference", re.IGNORECASE)
_NET_PRESENTED_ROW_RE = re.compile(r"列示净额|净额$|^net(?:deferred|insurance|reinsurance)", re.IGNORECASE)
_ROW_OPENING_DATE_RE = re.compile(
    r"(?:asat|at)?1january\d{4}|beginningof(?:the)?year|^20\d{2}年1月1日|^年初|^期初",
    re.IGNORECASE,
)
_ROW_CLOSING_DATE_RE = re.compile(
    r"(?:asat|at)?31december(\d{4})|endof(?:the)?year|(\d{4})年12月31日|(\d{4})[-/.]12[-/.]31",
    re.IGNORECASE,
)
_AFTER_TAX_NET_COL_RE = re.compile(r"税后净额|税后归属于母公司|netoftax|attributabletoowners|attributabletoshareholders", re.IGNORECASE)
_PRE_TAX_COL_RE = re.compile(r"税前|本年转出|所得税影响|减值损失|减[：:]所得税|incometax|beforetax|reclassification", re.IGNORECASE)
_NBV_BLOCK_RE = re.compile(
    r"账面价值|账面净值|^净额$|^净值$|carrying\s+amount|net\s+book\s+value",
    re.IGNORECASE,
)
_COST_BLOCK_RE = re.compile(r"原值|原价|成本|cost", re.IGNORECASE)
_TOTAL_ROW_RE = re.compile(
    r"^(?:合计|总计|总额|total(?:\s+[a-z]+)?|净额|账面价值|账面净值|carryingamount|netbookvalue)$",
    re.IGNORECASE,
)
_GENERIC_TOTAL_LABELS = {
    "合计", "总计", "总额", "小计", "total", "subtotal", "净额", "net",
    "账面价值", "账面净值", "carryingamount", "netbookvalue",
}

# Bilingual generic accounting concept equivalence (issuer-neutral IFRS / HKFRS / PRC).
_CONCEPT_SYNONYMS: dict[str, tuple[str, ...]] = {
    "insurancerevenue": ("insurancerevenue", "保险服务收入"),
    "insuranceserviceexpenses": ("insuranceserviceexpenses", "保险服务费用"),
    "netincomeexpensesfromreinsurance": ("reinsurancecontractsheld", "分出再保险", "摊回保险服务费用"),
    "othercomprehensiveincome": ("othercomprehensiveincome", "其他综合收益"),
    "operatingcashflow": (
        "经营活动产生的现金流量净额",
        "netcashflowsfromoperatingactivities",
        "netcashflowsgeneratedfromoperatingactivities",
        "netcashgeneratedfromoperatingactivities",
        "cashgeneratedfromoperatingactivities",
        "netcashusedinoperatingactivities",
    ),
    "investingcashflow": ("投资活动产生的现金流量净额", "投资活动使用的现金流量净额", "netcashflowsfrominvestingactivities", "netcashusedininvestingactivities"),
    "financingcashflow": ("筹资活动产生的现金流量净额", "筹资活动使用的现金流量净额", "netcashflowsfromfinancingactivities", "netcashusedinfinancingactivities"),
    "endingcash": (
        "年末现金及现金等价物余额",
        "期末现金及现金等价物余额",
        "现金及现金等价物的年末余额",
        "现金及现金等价物的期末余额",
        "cashandcashequivalentsattheend",
        "cashandcashequivalentsattheendoftheyear",
        "cashandcashequivalents",
    ),
    "oci": (
        "其他综合收益的税后净额",
        "othercomprehensiveincomefortheyearnetoftax",
    ),
    "basiceps": ("基本每股收益", "basicearningspershare", "basic"),
    "dilutedeps": ("稀释每股收益", "dilutedearningspershare", "diluted"),
    "equitymethodassociates": (
        "对联营企业和合营企业的投资收益",
        "按权益法享有联营和合营企业净损益的份额",
        "shareofprofitsofassociatesandjointventures",
        "shareofresultsofassociates",
    ),
    "amortisedcostderecognition": (
        "以摊余成本计量的金融资产终止确认收益",
        "债权投资的处置收益",
        "derecognitionoffinancialassetsmeasuredatamortisedcost",
    ),
    "otherincome": ("其他收益", "其他业务收入", "otherincome"),
    "incometax": ("所得税费用", "所得税", "incometaxexpense", "incometax"),
    "insurancefinance": ("承保财务损失", "承保财务损益", "insurancefinanceexpenses", "insurancefinanceincome"),
}

_NARRATIVE_AMT_RE = re.compile(
    r"(?:人民币|RMB|CNY|港元|HKD|美元|USD)?\s*([（(]?[-−]?\d{1,3}(?:[,，]\d{3})*(?:\.\d+)?[)）]?)\s*(百万元|万元|千元|亿元|元|million|thousand)?",
    re.IGNORECASE,
)


@dataclass
class NoteQuery:
    main_table: LogicalTable
    main_row: TableRow
    main_col: TableColumn
    main_value: Decimal
    raw_ref: str
    canonical_path: str
    scope: str
    period: PeriodInfo
    is_dual_scope_main: bool
    had_slash_split: bool


def _generate_note_queries(structure: DocumentStructure) -> list[NoteQuery]:
    queries: list[NoteQuery] = []
    for mt in structure.main_tables:
        if mt.statement_type == "股东权益变动表":
            continue
        amt_cols = mt.amount_columns
        scopes_in_table = {c.scope for c in amt_cols if c.scope in {"合并", "母公司"}}
        is_dual = len(scopes_in_table) >= 2
        for row in mt.rows:
            if row.is_section_header or not row.note_ref_by_col:
                continue
            # Use the first note_ref column value.
            nc_idx, raw_ref = next(iter(sorted(row.note_ref_by_col.items())))
            note_col = next((c for c in mt.columns if c.col_idx == nc_idx), None)
            prefix = note_col.note_chapter_prefix if note_col else ""
            raw_clean = raw_ref.strip()
            has_slash = "/" in raw_clean
            left_ref, right_ref = (p.strip() for p in raw_clean.split("/", 1)) if has_slash else (raw_clean, raw_clean)

            for col in amt_cols:
                val = row.values.get(col.col_idx)
                if val is None:
                    continue
                eff_scope = col.scope if col.scope != "unknown" else mt.scope
                chosen_ref = raw_clean
                if has_slash:
                    if eff_scope == "母公司":
                        chosen_ref = right_ref
                    else:
                        chosen_ref = left_ref
                if prefix and not re.match(r"^[一二三四五六七八九十]+[.、．]", chosen_ref):
                    canon = canonicalize_note_path(f"{prefix}.{chosen_ref}")
                else:
                    canon = canonicalize_note_path(chosen_ref)
                if not canon:
                    continue
                queries.append(
                    NoteQuery(
                        main_table=mt,
                        main_row=row,
                        main_col=col,
                        main_value=val,
                        raw_ref=raw_ref,
                        canonical_path=canon,
                        scope=eff_scope,
                        period=col.period,
                        is_dual_scope_main=is_dual,
                        had_slash_split=has_slash,
                    )
                )
    return queries


def _collect_node_and_descendants(
    structure: DocumentStructure,
    canon_path: str,
) -> tuple[list[OutlineNode], list[LogicalTable], list[Any]]:
    nodes = list(structure.note_index.get(canon_path, ()))
    if not nodes:
        # Try stripping leading chapter number if note index doesn't carry it (or vice versa).
        for key, nlist in structure.note_index.items():
            if key.endswith(f".{canon_path}"):
                nodes.extend(nlist)
    if not nodes:
        # If a lettered/numbered sub-note like '39(a)' wasn't emitted as its own outline node,
        # check the parent note node (e.g. '39') so its direct table/reconciliation can be searched.
        parent_path = re.sub(r"\([a-z0-9]+\)$", "", canon_path, flags=re.IGNORECASE)
        if parent_path and parent_path != canon_path:
            nodes = list(structure.note_index.get(parent_path, ()))
    if not nodes:
        return [], [], []
    tables: list[LogicalTable] = []
    paras: list[Any] = []
    seen_tbls: set[str] = set()
    visited: set[str] = set()
    stack = list(nodes)
    while stack:
        node = stack.pop(0)
        if node.node_id in visited:
            continue
        visited.add(node.node_id)
        for t in node.tables:
            if t.table_id not in seen_tbls:
                seen_tbls.add(t.table_id)
                tables.append(t)
        paras.extend(node.paragraphs)
        # Only pull child tables when parent node has none directly OR for compound matching.
        for cid in node.children:
            child = structure.nodes.get(cid)
            if child is not None:
                stack.append(child)
    return nodes, tables, paras


def _period_matches(col: TableColumn, main_period: PeriodInfo, table_title: str = "") -> tuple[bool, int]:
    """Return (matches, score) between a note column period and a main period."""
    cp = col.period
    if main_period.kind == "unknown":
        return True, 1
    if cp.kind == "unknown":
        return False, 0
    if main_period.end_date and cp.end_date and main_period.kind == "point" and cp.kind == "point":
        if main_period.end_date == cp.end_date:
            return True, 10
        return False, 0
    if main_period.year and cp.year:
        if main_period.year == cp.year:
            if main_period.kind == cp.kind:
                return True, 10
            return True, 7
        return False, 0
    if main_period.label and cp.label and main_period.label == cp.label:
        return True, 9
    return False, 0


def _table_year(table: LogicalTable) -> int | None:
    col_years = [c.period.year for c in table.columns if c.period.year]
    if col_years:
        return max(col_years)
    row_years: list[int] = []
    for r in table.rows:
        for m in re.finditer(r"(20\d{2})", r.label):
            y = int(m.group(1))
            if 2000 <= y <= 2099:
                row_years.append(y)
    if row_years:
        return max(row_years)
    ctx_years: list[int] = []
    for line in table.context_lines[-3:]:
        for m in re.finditer(r"(20\d{2})\s*年(?:度|12月31日)?", line):
            y = int(m.group(1))
            if 2000 <= y <= 2099:
                ctx_years.append(y)
    if ctx_years:
        return max(ctx_years)
    return None


def _scope_compatible(main_scope: str, note_scope: str, col_scope: str) -> tuple[bool, bool]:
    """Return (compatible, is_strict_match)."""
    eff_note = col_scope if col_scope != "unknown" else note_scope
    if main_scope in {"unknown", "单主体"}:
        return True, eff_note == main_scope
    if eff_note in {"unknown", "单主体"}:
        return True, False
    return eff_note == main_scope, eff_note == main_scope


def _label_match_score(main_label: str, note_label: str, subtitle: str = "") -> int:
    """Strict structural/semantic label matching score (0 = no match)."""
    ml = normalize_acct_label(main_label)
    nl = normalize_acct_label(note_label)
    sub = normalize_acct_label(subtitle)
    if not ml:
        return 0
    if nl == ml:
        return 100
    if sub and sub == ml and nl in _GENERIC_TOTAL_LABELS:
        return 95
    # Exact concept synonym equivalence (guard against reinsurance qualifiers crossing over!).
    ml_has_reins = bool(re.search(r"分出|摊回|reinsurance", ml))
    nl_has_reins = bool(re.search(r"分出|摊回|reinsurance", nl))
    if ml_has_reins == nl_has_reins:
        ml_has_other = bool(re.match(r"^(?:其他|other)", ml))
        nl_has_other = bool(re.match(r"^(?:其他|other)", nl))
        if ml_has_other == nl_has_other:
            for _canon, syns in _CONCEPT_SYNONYMS.items():
                s_norm = [compact(to_simplified(x)).lower() for x in syns]
                if any(s == ml or (len(s) >= 6 and s in ml) for s in s_norm):
                    if any(s == nl or (len(s) >= 6 and s in nl) for s in s_norm):
                        return 85
                    if sub and any(s == sub or (len(s) >= 6 and s in sub) for s in s_norm) and nl in _GENERIC_TOTAL_LABELS:
                        return 80
    # Strip trailing parentheticals like "(RMB yuan per share)" for comparison.
    ml_base = re.sub(r"\([^)]*\)", "", ml)
    nl_base = re.sub(r"\([^)]*\)", "", nl)
    if ml_base and nl_base and ml_base == nl_base:
        return 90
    if len(ml_base) >= 4 and len(nl_base) >= 4:
        if nl_base.endswith(ml_base):
            prefix_extra = nl_base[: len(nl_base) - len(ml_base)]
            # Avoid false match like '其他货币资金' matching '货币资金'.
            if not _SUBSIDIARY_QUALIFIER_RE.search(prefix_extra):
                return 72
        elif ml_base.endswith(nl_base):
            return 72
        if nl_base.startswith(ml_base) or ml_base.startswith(nl_base):
            return 70
    # Word-token overlap for English IFRS labels (>= 2 meaningful words).
    ml_toks = {t for t in re.findall(r"[a-z]{3,}", to_simplified(main_label).lower()) if t not in {"the", "and", "for", "from", "with", "that", "not", "may", "will", "other", "net", "total", "year"}}
    nl_toks = {t for t in re.findall(r"[a-z]{3,}", to_simplified(note_label).lower()) if t not in {"the", "and", "for", "from", "with", "that", "not", "may", "will", "other", "net", "total", "year"}}
    if len(ml_toks) >= 2 and len(nl_toks) >= 2:
        overlap = len(ml_toks & nl_toks) / max(len(ml_toks), len(nl_toks))
        if overlap >= 0.75:
            return int(60 + overlap * 20)
    # Match "Net <main_label>, at the end of year" or "<main_label> as at 31 December YYYY" cleanly.
    if re.search(r"^(?:net)?([a-z]+)", nl):
        nl_stripped = re.sub(r"(?:attheendofyear|asat\d+december\d{4}|at\d+december\d{4}|asat\d+january\d{4}|at\d+january\d{4}|,)$", "", nl)
        nl_stripped = re.sub(r"^net", "", nl_stripped)
        if nl_stripped and nl_stripped == ml:
            return 92
    return 0


def _locate_in_rollforward(
    table: LogicalTable,
    query: NoteQuery,
) -> list[tuple[LogicalTable, TableRow, TableColumn, int]]:
    """Locate target closing/opening carrying-amount cell inside a T2 rollforward matrix."""
    hits: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
    if not table.amount_columns:
        return hits

    main_year = query.period.year
    tbl_year = _table_year(table)

    # Prefer total column if present; else match column scope/period or single amount col.
    total_cols = [c for c in table.amount_columns if c.is_total_col]
    cand_cols = total_cols if total_cols else [c for c in table.amount_columns if c.measure_role != "original_currency"]
    if not cand_cols:
        return hits

    # Filter columns by scope compatibility.
    scoped_cols = []
    for c in cand_cols:
        ok, strict = _scope_compatible(query.scope, table.scope, c.scope)
        if ok:
            scoped_cols.append((c, strict))
    if not scoped_cols:
        return hits
    if any(s for _, s in scoped_cols):
        cand_cols = [c for c, s in scoped_cols if s]
    else:
        cand_cols = [c for c, _ in scoped_cols]

    # Step A: Comparative rollforward columns carrying explicit period.year (e.g. 未分配利润 2025-12-31 vs 2024-12-31).
    forced_closing = False
    if not total_cols and main_year and any(c.period.year for c in cand_cols):
        yr_cols = [c for c in cand_cols if c.period.year == main_year]
        if yr_cols:
            cand_cols = yr_cols
            forced_closing = True
        else:
            return hits

    # Prefer NBV block rows when the table contains an explicit 账面价值 / carrying amount block.
    nbv_rows = [r for r in table.rows if not r.is_section_header and r.block_name and _NBV_BLOCK_RE.search(to_simplified(r.block_name))]
    search_rows = nbv_rows if nbv_rows else [r for r in table.rows if not r.is_section_header]

    # Precompute subtitle/aux scoring adjustments.
    has_nbv = bool(nbv_rows)
    if has_nbv and not total_cols and cand_cols:
        # Continuation rollforward tables (e.g. NBV block split across page break without repeating 'Total' header):
        # pick the rightmost amount column only when all prior columns have identical/unknown headers.
        if all(c.period.kind == "unknown" and not c.leaf_header for c in cand_cols):
            cand_cols = [max(cand_cols, key=lambda c: c.col_idx)]

    def _row_score_base(*, is_closing: bool) -> int:
        score = 115 if has_nbv else 75
        if is_closing:
            score += 4
        if table.subtitle and _label_match_score(query.main_row.label, table.subtitle) >= 70:
            score += 15
        elif _AUX_NOTE_TABLE_RE.search(to_simplified(f"{table.subtitle} {' '.join(table.context_lines[-2:])}")):
            score -= 35
        return score

    # Step B: Explicit full closing date row matching main_year directly (independent of _table_year!).
    if main_year:
        explicit_re = re.compile(
            rf"^(?:{main_year}年12月31日|{main_year}[-/.]12[-/.]31|(?:at|asat)?31december{main_year})$",
            re.IGNORECASE,
        )
        explicit_hits: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
        for r in search_rows:
            norm = normalize_acct_label(r.label)
            if not explicit_re.search(norm):
                continue
            for c in cand_cols:
                if r.values.get(c.col_idx) is None:
                    continue
                score = _row_score_base(is_closing=True) + (8 if c.is_total_col else 0)
                explicit_hits.append((table, r, c, score))
        if explicit_hits:
            return explicit_hits

    # Step C: Generic closing/opening keyword fallback.
    want_closing = False
    want_opening = False
    if forced_closing:
        want_closing = True
    elif main_year and tbl_year:
        if tbl_year == main_year:
            want_closing = True
        elif tbl_year == main_year + 1:
            want_opening = True
        else:
            return hits
    elif query.period.balance_edge == "opening":
        want_opening = True
    else:
        want_closing = True

    edge_re = _CLOSING_ROW_RE if want_closing else _OPENING_ROW_RE
    for r in search_rows:
        norm = normalize_acct_label(r.label)
        if not edge_re.search(norm):
            # Also allow PRC rollforward where prior-year closing "2024年12月31日" appears at top of 2025 table.
            if want_opening and main_year and re.search(rf"^{main_year}年12月31日$", norm):
                pass
            else:
                continue
        # If row mentions a specific year, it must match main_year!
        ym = re.search(r"(20\d{2})", norm)
        if ym and main_year and int(ym.group(1)) != main_year:
            continue
        for c in cand_cols:
            if r.values.get(c.col_idx) is None:
                continue
            score = _row_score_base(is_closing=want_closing) + (8 if c.is_total_col else 0)
            hits.append((table, r, c, score))
    return hits


def _locate_in_table(
    table: LogicalTable,
    query: NoteQuery,
    *,
    is_single_item_note: bool,
) -> list[tuple[LogicalTable, TableRow, TableColumn, int]]:
    if table.archetype == TableArchetype.T5_NON_ARITHMETIC or not table.amount_columns:
        return []

    aux_penalty = 0
    ctx_str = to_simplified(f"{table.subtitle} {' '.join(table.context_lines[-2:])}")
    if _AUX_NOTE_TABLE_RE.search(ctx_str) and not _AUX_NOTE_TABLE_RE.search(to_simplified(query.main_row.label)):
        aux_penalty = -35
    sub_bonus = 15 if (table.subtitle and _label_match_score(query.main_row.label, table.subtitle) >= 70) else 0

    if table.archetype == TableArchetype.T2_ROLLFORWARD:
        rf_hits = _locate_in_rollforward(table, query)
        if rf_hits:
            return rf_hits

    # Find period + scope compatible amount columns.
    cand_cols: list[tuple[TableColumn, int]] = []
    main_lbl_norm = normalize_acct_label(query.main_row.label)
    is_oci_query = "其他综合收益" in main_lbl_norm or "othercomprehensiveincome" in main_lbl_norm
    for c in table.amount_columns:
        if c.measure_role == "original_currency":
            continue
        ok_sc, strict_sc = _scope_compatible(query.scope, table.scope, c.scope)
        if not ok_sc:
            continue
        ok_p, p_score = _period_matches(c, query.period, table.title)
        if not ok_p:
            continue
        m_prio = _MEASURE_PRIORITY.get(c.measure_role, 6)
        if m_prio >= 90:
            continue
        col_score = p_score * 10 + (15 if strict_sc else 0) - m_prio
        leaf = compact(to_simplified(c.leaf_header)).lower()
        if c.is_total_col:
            col_score += 20
        if query.period.kind == "point":
            if c.period.kind == "point":
                col_score += 25
            if _POINT_CLOSING_COL_RE.search(leaf):
                col_score += 25
            elif _POINT_MOVEMENT_COL_RE.search(leaf):
                col_score -= 15
            # Deferred tax tables expose both tax amount and temporary difference columns.
            if _DEFERRED_TAX_TEMP_DIFF_RE.search(leaf):
                col_score -= 20
            elif leaf and (leaf == main_lbl_norm or ("递延所得税" in main_lbl_norm and leaf in main_lbl_norm)):
                col_score += 25
        elif query.period.kind == "duration":
            if c.period.kind == "duration":
                col_score += 25
            if is_oci_query:
                if _AFTER_TAX_NET_COL_RE.search(leaf):
                    col_score += 25
                elif _PRE_TAX_COL_RE.search(leaf):
                    col_score -= 15
        cand_cols.append((c, col_score))
    if not cand_cols:
        return []

    # Keep only the highest-scoring column tier (e.g. pick 'net' over 'gross'/'provision' deterministically!).
    best_col_score = max(sc for _, sc in cand_cols)
    best_cols = [c for c, sc in cand_cols if sc == best_col_score]

    # Cross-table point-vs-duration preference bonus so a closing-balance summary table beats a movement table
    # and a duration movement table beats a point balance table for income-statement queries.
    if query.period.kind == "point" and any(c.period.kind == "point" for c in best_cols):
        period_kind_bonus = 25
    elif query.period.kind == "duration" and any(c.period.kind == "duration" for c in best_cols):
        period_kind_bonus = 25
    else:
        period_kind_bonus = 0

    # Single-item note with gross + less:provision + net total row MUST select the net total row!
    total_rows = [
        r for r in table.rows
        if not r.is_section_header and (r.is_total or _TOTAL_ROW_RE.search(normalize_acct_label(r.label)))
    ]
    has_provision_deduction = any(
        re.search(r"减[：:].*(?:准备|减值)|less.*(?:allowance|impairment|provision)", to_simplified(r.label), re.IGNORECASE)
        for r in table.rows
    )
    if is_single_item_note and total_rows and (has_provision_deduction or any(c.measure_role == "net" for c in best_cols)):
        chosen_r = total_rows[-1]
        out: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
        for c in best_cols:
            if chosen_r.values.get(c.col_idx) is not None:
                m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                out.append((table, chosen_r, c, 110 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus))
        if out:
            return out

    # Deferred-tax joint offsetting summary table (lists BOTH assets & liabilities with NO temporary-difference columns)
    # holds the balance-sheet net-of-offset figures and must outrank gross breakdown tables.
    is_net_deferred_tax_query = "递延所得税" in main_lbl_norm or "deferredincometax" in main_lbl_norm
    tbl_title_simp = to_simplified(f"{table.title} {table.subtitle}")
    tbl_has_temp_diff_col = any(_DEFERRED_TAX_TEMP_DIFF_RE.search(compact(to_simplified(c.leaf_header))) for c in table.columns)
    dt_offset_bonus = 0
    if is_net_deferred_tax_query:
        has_asset_kw = bool(re.search(r"资产|assets?", tbl_title_simp, re.IGNORECASE))
        has_liab_kw = bool(re.search(r"负债|liabilities?", tbl_title_simp, re.IGNORECASE))
        has_offset_kw = bool(re.search(r"互抵|列示净额|抵销|offset", tbl_title_simp, re.IGNORECASE))
        if (has_asset_kw and has_liab_kw and not tbl_has_temp_diff_col) or has_offset_kw:
            dt_offset_bonus = 40
        elif tbl_has_temp_diff_col:
            dt_offset_bonus = -25

    # Score candidate rows by exact/canonical label match first.
    title_score = _label_match_score(query.main_row.label, table.title, table.subtitle)
    label_hits: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
    has_exact_specific_row = False
    has_strong_semantic_row = False
    for r in table.rows:
        if r.is_section_header:
            continue
        lscore = _label_match_score(query.main_row.label, r.label, table.subtitle)
        if lscore >= 70:
            rn = normalize_acct_label(r.label)
            if lscore >= 95 and rn not in _GENERIC_TOTAL_LABELS:
                has_exact_specific_row = True
            if lscore >= 85 and rn not in _GENERIC_TOTAL_LABELS:
                has_strong_semantic_row = True
            row_adj = 0
            if _NET_PRESENTED_ROW_RE.search(rn) and is_net_deferred_tax_query:
                row_adj += 35
            if query.period.kind == "point" and query.period.year:
                if _ROW_OPENING_DATE_RE.search(rn):
                    row_adj -= 40
                else:
                    cm = _ROW_CLOSING_DATE_RE.search(rn)
                    if cm:
                        yr_grp = cm.group(1) or cm.group(2) or cm.group(3)
                        if yr_grp is None or int(yr_grp) == query.period.year:
                            row_adj += 25
                        else:
                            row_adj -= 30
            if re.search(r"^net(?:insurance|reinsurance)", rn) and not main_lbl_norm.startswith("net"):
                row_adj -= 25
            for c in best_cols:
                if r.values.get(c.col_idx) is not None:
                    m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                    label_hits.append((table, r, c, lscore + (5 if r.is_total else 0) + m_bonus + sub_bonus + aux_penalty + period_kind_bonus + dt_offset_bonus + row_adj))

    # For compound equity/reserve tables (e.g. "盈余公积及一般风险准备"), if prefixed children
    # like 法定盈余公积 / 任意盈余公积 precede a 小计 row (before the grand 合计), select that 小计 row.
    if not has_exact_specific_row and "及" in to_simplified(table.title) and main_lbl_norm in compact(to_simplified(table.title)):
        sub_rows = [r for r in table.rows if not r.is_section_header and r.is_subtotal]
        if sub_rows:
            first_sub = sub_rows[0]
            preceding = [r for r in table.rows if r.row_idx < first_sub.row_idx and not r.is_section_header]
            if preceding and all(main_lbl_norm in compact(to_simplified(r.label)) for r in preceding):
                out = []
                for c in best_cols:
                    if first_sub.values.get(c.col_idx) is not None:
                        m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                        out.append((table, first_sub, c, 108 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus + dt_offset_bonus))
                if out:
                    return out

    # For single-item notes or title-matched notes (e.g. Note '利息收入' / '投资收益' / '其他综合收益'),
    # prefer the grand total row over detail rows that merely share a suffix (unless a strong specific row matches).
    if (is_single_item_note or title_score >= 90 or (is_oci_query and "税后净额" in main_lbl_norm)) and total_rows and not has_exact_specific_row and not has_strong_semantic_row:
        chosen_r = total_rows[-1]
        out = []
        for c in best_cols:
            if chosen_r.values.get(c.col_idx) is not None:
                m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                out.append((table, chosen_r, c, 105 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus + dt_offset_bonus))
        if out:
            return out

    if label_hits:
        return label_hits

    # Fallback: for single-item notes (or when subtitle/title matches main row closely), take total row,
    # a single top-level row immediately preceding "Comprising:"/"其中：", or the sole data row.
    if is_single_item_note or title_score >= 70:
        chosen_rows: list[TableRow] = []
        if total_rows:
            chosen_rows = [total_rows[-1]]
        else:
            data_rows = [r for r in table.rows if not r.is_section_header and r.has_any_amount]
            if len(data_rows) == 1:
                chosen_rows = data_rows
            elif len(table.rows) >= 2 and table.rows[0].has_any_amount and re.match(
                r"^(?:comprising|其中|包括|consistsof)[：:]?$",
                compact(to_simplified(table.rows[1].label)).lower(),
                re.IGNORECASE,
            ):
                chosen_rows = [table.rows[0]]
        out = []
        for r in chosen_rows:
            for c in best_cols:
                if r.values.get(c.col_idx) is not None:
                    m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                    out.append((table, r, c, (85 if total_rows else 75) + m_bonus + sub_bonus + aux_penalty + period_kind_bonus))
        return out

    return []


def _narrative_fallback(
    paras: list[Any],
    query: NoteQuery,
    default_currency: str,
    default_unit: str,
) -> tuple[Decimal, str, str] | None:
    """Strict narrative prose amount extraction for amounts disclosed only in text."""
    yr = query.period.year
    if not yr:
        return None
    hits: list[tuple[Decimal, str, str]] = []
    for p in paras:
        txt = to_simplified(p.text)
        if str(yr) not in txt:
            continue
        # Require explicit financial unit phrase + main label keywords.
        l_norm = normalize_acct_label(query.main_row.label)
        if len(l_norm) >= 2 and l_norm[:2] not in compact(txt).lower():
            continue
        for m in _NARRATIVE_AMT_RE.finditer(txt):
            num_str = m.group(1).replace(",", "").replace("，", "").replace("（", "(").replace("）", ")")
            unit_str = m.group(2) or default_unit
            if not unit_str:
                continue
            try:
                neg = num_str.startswith("(") and num_str.endswith(")")
                val = Decimal(num_str.strip("()").replace("−", "-"))
                if neg:
                    val = -abs(val)
            except Exception:
                continue
            # Skip bare years or tiny integers that aren't formatted currency amounts.
            if abs(val) == Decimal(yr):
                continue
            hits.append((val, unit_str, p.text[:100]))
    if len(hits) == 1:
        return hits[0]
    return None


def _resolve_sign_convention(main_label: str, main_val: Decimal, note_val: Decimal) -> tuple[Decimal, str]:
    """Apply explicit universal accounting presentation sign conventions only."""
    simp = to_simplified(main_label)
    if main_val < 0 and note_val > 0 and _EXPENSE_LABEL_RE.search(simp):
        return -note_val, "expense_presentation_opposite"
    if main_val > 0 and note_val < 0 and (
        _LIABILITY_OFFSET_RE.search(simp)
        or re.search(r"合同负债|contractliabilities", compact(simp), re.IGNORECASE)
    ):
        return -note_val, "liability_offset_opposite"
    return note_val, "normal"


def run_l2_checks(
    structure: DocumentStructure,
    *,
    tolerance: Decimal = Decimal("1"),
) -> list[AuditCheck]:
    """Run deterministic L2 main-statement to note checks."""
    queries = _generate_note_queries(structure)
    # Count how many distinct main row labels reference each canonical note path.
    labels_by_note: dict[str, set[str]] = defaultdict(set)
    for q in queries:
        labels_by_note[q.canonical_path].add(normalize_acct_label(q.main_row.label))

    checks: list[AuditCheck] = []
    for q in queries:
        is_single = len(labels_by_note[q.canonical_path]) == 1
        nodes, tables, paras = _collect_node_and_descendants(structure, q.canonical_path)
        title = f"{q.main_row.label} ↔ 附注 {q.canonical_path}"
        stmt_label = f"{q.main_table.statement_type} ({q.main_table.table_id})"
        main_unit = q.main_col.unit or q.main_table.unit or structure.default_unit
        main_curr = q.main_col.currency or q.main_table.currency or structure.default_currency

        if not nodes:
            checks.append(
                AuditCheck(
                    check_id=make_check_id(CheckLevel.L2, stmt_label, q.scope, q.period.label, title, q.main_row.row_idx),
                    level=CheckLevel.L2,
                    category="主表附注勾稽",
                    statement_or_note=stmt_label,
                    scope=q.scope,
                    period=q.period.label,
                    title=title,
                    formula="",
                    calculated=q.main_value,
                    disclosed=None,
                    difference=None,
                    tolerance=tolerance,
                    status=CheckStatus.NOT_VERIFIABLE,
                    reason="note_node_not_found",
                    currency=main_curr,
                    unit=main_unit,
                    evidence=[
                        EvidenceRef(
                            q.main_row.phys_table_no, q.main_row.phys_row_idx, q.main_col.col_idx,
                            q.main_row.label, q.main_row.raw_cells.get(q.main_col.col_idx, ""), q.main_value, "main",
                        )
                    ],
                    metadata={"note_path": q.canonical_path, "raw_ref": q.raw_ref},
                )
            )
            continue

        # Check scope_not_disclosed honestly for dual-scope main tables citing a single consolidated-only note.
        if q.is_dual_scope_main and not q.had_slash_split and q.scope == "母公司":
            has_comp_note = any(
                n.scope == "母公司" for n in nodes
            ) or any(
                t.scope == "母公司" or any(c.scope == "母公司" for c in t.amount_columns)
                for t in tables
            )
            if not has_comp_note:
                checks.append(
                    AuditCheck(
                        check_id=make_check_id(CheckLevel.L2, stmt_label, q.scope, q.period.label, title, q.main_row.row_idx),
                        level=CheckLevel.L2,
                        category="主表附注勾稽",
                        statement_or_note=stmt_label,
                        scope=q.scope,
                        period=q.period.label,
                        title=title,
                        formula="",
                        calculated=q.main_value,
                        disclosed=None,
                        difference=None,
                        tolerance=tolerance,
                        status=CheckStatus.SCOPE_NOT_DISCLOSED,
                        reason="note_only_discloses_consolidated",
                        currency=main_curr,
                        unit=main_unit,
                        evidence=[
                            EvidenceRef(
                                q.main_row.phys_table_no, q.main_row.phys_row_idx, q.main_col.col_idx,
                                q.main_row.label, q.main_row.raw_cells.get(q.main_col.col_idx, ""), q.main_value, "main",
                            )
                        ],
                        metadata={"note_path": q.canonical_path, "raw_ref": q.raw_ref},
                    )
                )
                continue

        # Gather structural candidates across tables belonging strictly to this note node first, then descendants.
        direct_tbl_ids = {t.table_id for t in nodes[0].tables}
        direct_tables = [t for t in tables if t.table_id in direct_tbl_ids]
        child_tables = [t for t in tables if t.table_id not in direct_tbl_ids]

        # Also search child tables when direct tables only yield auxiliary hits OR when a child table's title
        # explicitly matches the main row / offset presentation (e.g. Note 24(1) deferred tax net offset table).
        candidates: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
        for tbl in direct_tables:
            candidates.extend(_locate_in_table(tbl, q, is_single_item_note=is_single))
        if child_tables:
            need_children = (
                not candidates
                or max(sc for _, _, _, sc in candidates) < 75
                or any(
                    re.search(r"互抵|列示净额|offset", to_simplified(t.title), re.IGNORECASE)
                    or _label_match_score(q.main_row.label, t.title) >= 70
                    for t in child_tables
                )
            )
            if need_children:
                for tbl in child_tables:
                    candidates.extend(_locate_in_table(tbl, q, is_single_item_note=is_single))

        if not candidates:
            # Try strict narrative prose fallback.
            narr = _narrative_fallback(paras, q, main_curr, main_unit)
            if narr is not None:
                n_val, n_unit, excerpt = narr
                mult = unit_multiplier(n_unit, main_unit) or Decimal("1")
                n_scaled, sign_conv = _resolve_sign_convention(q.main_row.label, q.main_value, n_val * mult)
                checks.append(
                    build_numeric_check(
                        level=CheckLevel.L2,
                        category="主表附注勾稽(叙述)",
                        statement_or_note=stmt_label,
                        scope=q.scope,
                        period=q.period.label,
                        title=title,
                        formula=f"主表({q.main_value}) vs 附注正文({n_val} {n_unit})",
                        calculated=q.main_value,
                        disclosed=n_scaled,
                        tolerance=tolerance,
                        currency=main_curr,
                        unit=main_unit,
                        evidence=[
                            EvidenceRef(q.main_row.phys_table_no, q.main_row.phys_row_idx, q.main_col.col_idx, q.main_row.label, q.main_row.raw_cells.get(q.main_col.col_idx, ""), q.main_value, "main"),
                            EvidenceRef(0, 0, 0, excerpt, excerpt, n_val, "narrative"),
                        ],
                        id_parts=(q.main_row.row_idx, q.main_col.col_idx, q.canonical_path, "narr"),
                        metadata={"note_path": q.canonical_path, "raw_ref": q.raw_ref, "unit_multiplier": str(mult), "sign_convention": sign_conv},
                    )
                )
                continue

            checks.append(
                AuditCheck(
                    check_id=make_check_id(CheckLevel.L2, stmt_label, q.scope, q.period.label, title, q.main_row.row_idx),
                    level=CheckLevel.L2,
                    category="主表附注勾稽",
                    statement_or_note=stmt_label,
                    scope=q.scope,
                    period=q.period.label,
                    title=title,
                    formula="",
                    calculated=q.main_value,
                    disclosed=None,
                    difference=None,
                    tolerance=tolerance,
                    status=CheckStatus.NOT_VERIFIABLE,
                    reason="target_row_or_period_not_found" if tables else "note_has_no_tables",
                    currency=main_curr,
                    unit=main_unit,
                    evidence=[
                        EvidenceRef(
                            q.main_row.phys_table_no, q.main_row.phys_row_idx, q.main_col.col_idx,
                            q.main_row.label, q.main_row.raw_cells.get(q.main_col.col_idx, ""), q.main_value, "main",
                        )
                    ],
                    metadata={"note_path": q.canonical_path, "raw_ref": q.raw_ref, "note_table_count": len(tables)},
                )
            )
            continue

        # Filter to top-tier structural score (NEVER compare numeric equality to pick a candidate!).
        best_score = max(sc for _, _, _, sc in candidates)
        top_cands = [c for c in candidates if c[3] == best_score]

        # If multiple parallel tables in the same note agree in value (e.g. Note 9 by market & by collateral),
        # keep all for audit trace and verify equality; if any differs, mark MISMATCH / AMBIGUOUS honestly.
        distinct_scaled: list[tuple[LogicalTable, TableRow, TableColumn, Decimal, Decimal, str]] = []
        for tbl, r, col, _sc in top_cands:
            raw_nv = r.values[col.col_idx]
            assert raw_nv is not None
            n_unit = col.unit or tbl.unit or structure.default_unit
            mult = unit_multiplier(n_unit, main_unit) or Decimal("1")
            scaled_nv, sign_conv = _resolve_sign_convention(q.main_row.label, q.main_value, raw_nv * mult)
            distinct_scaled.append((tbl, r, col, raw_nv, scaled_nv, sign_conv))

        unique_vals = {x[4] for x in distinct_scaled}
        unique_tbls = {x[0].table_id for x in distinct_scaled}

        if len(unique_vals) == 1 or (is_single and len(unique_tbls) == len(distinct_scaled)):
            # Pick the one with smallest abs discrepancy? NO! For parallel breakdown tables of a single-item note,
            # report MISMATCH if any parallel table disagrees with main!
            chosen = distinct_scaled[0]
            if len(unique_vals) > 1:
                for cand in distinct_scaled:
                    if abs(q.main_value - cand[4]) > tolerance:
                        chosen = cand
                        break
            tbl, r, col, raw_nv, scaled_nv, sign_conv = chosen
            mult = unit_multiplier(col.unit or tbl.unit or structure.default_unit, main_unit) or Decimal("1")
            ev = [
                EvidenceRef(q.main_row.phys_table_no, q.main_row.phys_row_idx, q.main_col.col_idx, q.main_row.label, q.main_row.raw_cells.get(q.main_col.col_idx, ""), q.main_value, "main"),
                EvidenceRef(r.phys_table_no, r.phys_row_idx, col.col_idx, f"{tbl.title[:16]}:{r.label}", r.raw_cells.get(col.col_idx, ""), raw_nv, "note"),
            ]
            checks.append(
                build_numeric_check(
                    level=CheckLevel.L2,
                    category="主表附注勾稽",
                    statement_or_note=stmt_label,
                    scope=q.scope,
                    period=q.period.label,
                    title=title,
                    formula=f"主表({q.main_value}) vs 附注{q.canonical_path}[{tbl.table_id}]({raw_nv}×{mult})",
                    calculated=q.main_value,
                    disclosed=scaled_nv,
                    tolerance=tolerance,
                    currency=main_curr,
                    unit=main_unit,
                    evidence=ev,
                    id_parts=(q.main_row.row_idx, q.main_col.col_idx, q.canonical_path, tbl.table_id),
                    metadata={
                        "note_path": q.canonical_path,
                        "raw_ref": q.raw_ref,
                        "note_archetype": tbl.archetype.value,
                        "note_table_id": tbl.table_id,
                        "parallel_tables_checked": len(unique_tbls),
                        "unit_multiplier": str(mult),
                        "sign_convention": sign_conv,
                    },
                )
            )
        else:
            checks.append(
                AuditCheck(
                    check_id=make_check_id(CheckLevel.L2, stmt_label, q.scope, q.period.label, title, q.main_row.row_idx),
                    level=CheckLevel.L2,
                    category="主表附注勾稽",
                    statement_or_note=stmt_label,
                    scope=q.scope,
                    period=q.period.label,
                    title=title,
                    formula="",
                    calculated=q.main_value,
                    disclosed=None,
                    difference=None,
                    tolerance=tolerance,
                    status=CheckStatus.AMBIGUOUS,
                    reason=f"multiple_targets({len(distinct_scaled)})",
                    currency=main_curr,
                    unit=main_unit,
                    evidence=[
                        EvidenceRef(q.main_row.phys_table_no, q.main_row.phys_row_idx, q.main_col.col_idx, q.main_row.label, q.main_row.raw_cells.get(q.main_col.col_idx, ""), q.main_value, "main"),
                    ],
                    metadata={
                        "note_path": q.canonical_path,
                        "raw_ref": q.raw_ref,
                        "candidates": [
                            {"table_id": t.table_id, "row": r.label, "col": c.leaf_header, "value": str(rv)}
                            for t, r, c, rv, _, _ in distinct_scaled[:8]
                        ],
                    },
                )
            )
    return checks
