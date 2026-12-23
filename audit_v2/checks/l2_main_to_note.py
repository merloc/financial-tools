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
    "share_count": 99,
}

_EXPENSE_LABEL_RE = re.compile(
    r"支付|分出保费|提取.*准备金|赔付支出|退保金|保单红利|分保费用|手续费|佣金|管理费|"
    r"费用|开支|支出|成本|损失|亏损|税金|所得税|减值|财务损失|财务损益|净流出|^减[：:]|"
    r"expenses?|costs?|losses?|loss|income\s+tax|finance\s+expenses?|impairment|"
    r"cash\s+paid|outflows?",
    re.IGNORECASE,
)
_LIABILITY_OFFSET_RE = re.compile(
    r"递延所得税负债|deferred\s*(?:income\s*)?tax\s*liabilities?",
    re.IGNORECASE,
)
_CLOSING_ROW_RE = re.compile(
    r"^(?:年末|期末)(?:余额|结余|未分配利润|账面价值|净值|金额)?$|^(?:at|asat)?31december|^closing|"
    r"年末账面价值|期末账面价值|^于?20\d{2}年12月31日(?:之|的)?(?:结余|余额)?$|^20\d{2}[-/.]12[-/.]31$|"
    r"^于?12月31日(?:之|的)?(?:结余|余额)?$|^于?财政年末(?:[，,].*)?$",
    re.IGNORECASE,
)
_OPENING_ROW_RE = re.compile(
    r"^(?:年初|期初)(?:余额|结余|未分配利润|账面价值|净值|金额)?$|^(?:at|asat)?1january|^opening|"
    r"^于?20\d{2}年1月1日(?:之|的)?(?:结余|余额)?$|^20\d{2}[-/.]0?1[-/.]0?1$|"
    r"^于?1月1日(?:之|的)?(?:结余|余额)?$|^于?财政年初(?:[，,].*)?$",
    re.IGNORECASE,
)
_POINT_CLOSING_COL_RE = re.compile(
    r"年末余额|期末余额|年末净额|期末净额|年末账面价值|期末账面价值|年末净值|期末净值|"
    r"年末数|期末数|closing|at31december|asat31december|12月31日",
    re.IGNORECASE,
)
_POINT_MOVEMENT_COL_RE = re.compile(
    r"年初余额|期初余额|年初净额|期初净额|年初数|期初数|本年增加|本期增加|本年减少|本期减少|"
    r"本年转入|本期转入|本年转出|本期转出|转入|转出|"
    r"赔付|转回|核销|其他变动|opening|additions|disposals|movements",
    re.IGNORECASE,
)
_AUX_NOTE_TABLE_RE = re.compile(
    r"减值准备(?:余额)?变动|坏账准备(?:余额)?变动|信用损失准备|未确认(?:的)?递延所得税|"
    r"逾期|账龄|到期期限|重要联营|主要财务信息|税率调节|租赁负债|"
    r"未贴现租赁|营运租赁.*未来|保险获取现金流量资产分析|对冲无效性|于报告日期与指定为对冲项目|使用权资产的账面值|"
    r"合同服务边际(?:余额调节表|的分析)|当期初始确认|初始确认时|基础项目|直接参与分红特征|"
    r"履约现金流量和合同服务边际|保险合同金融变动额的分析|"
    r"以公允价值计量且其变动计入其他综合收益的金融资产确定的|"
    r"法定税率|实际税率|利润总额的关系|税项支出调节|"
    r"筹资活动引起的负债变动|(?:贷款|应收|金融资产)减值准备$|"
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
    "insurancerevenue": ("insurancerevenue", "保险服务收入", "保险收益"),
    "insuranceserviceexpenses": ("insuranceserviceexpenses", "保险服务费用", "保险服务开支"),
    "netincomeexpensesfromreinsurance": (
        "reinsurancecontractsheld", "分出再保险", "摊回保险服务费用",
        "所持再保险合约的开支净额", "所持再保险合约的(开支)/收入净额", "持有的再保合同净费用",
    ),
    "othercomprehensiveincome": ("othercomprehensiveincome", "其他综合收益", "其他全面收入"),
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
        "现金及现金等价物期末余额",
        "现金及现金等价物年末余额",
        "cashandcashequivalentsattheend",
        "cashandcashequivalentsattheendoftheyear",
        "cashandcashequivalents",
    ),
    "openingcash": (
        "期初现金及现金等价物余额",
        "年初现金及现金等价物余额",
        "现金及现金等价物期初余额",
        "现金及现金等价物的期初余额",
        "现金及现金等价物年初余额",
        "cashandcashequivalentsatthebeginning",
        "cashandcashequivalentsatthebeginningoftheyear",
    ),
    "deferredtaxasset": (
        "递延所得税资产",
        "递延税项资产",
        "递延税项资产净额",
        "deferredincometaxassets",
        "deferredtaxassets",
    ),
    "deferredtaxliability": (
        "递延所得税负债",
        "递延税项负债",
        "递延税项负债净额",
        "deferredincometaxliabilities",
        "deferredtaxliabilities",
    ),
    "oci": (
        "其他综合收益的税后净额",
        "othercomprehensiveincomefortheyearnetoftax",
    ),
    "basiceps": ("基本每股收益", "每股基本盈利", "基本", "basicearningspershare", "basic"),
    "dilutedeps": ("稀释每股收益", "每股摊薄盈利", "摊薄", "dilutedearningspershare", "diluted"),
    "dividendincome": ("股息收入", "dividendincome"),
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
    "incometax": (
        "所得税费用", "所得税", "税项开支", "税项支出", "税项抵免",
        "税项抵免/(支出)", "税项支出/(抵免)", "税项抵免支出", "税项支出抵免",
        "incometaxexpense", "incometax", "taxation",
    ),
    "insurancefinance_pl": (
        "承保财务损失",
        "承保财务损益",
        "承保财务费用",
        "在损益中确认的保险合同金融变动额",
        "保险合约的财务开支净额",
        "来自保险合同的净财务收入",
        "来自保险合同的净财务费用",
        "insurancefinanceexpenses",
        "insurancefinanceincome",
    ),
    "reinsfinance_pl": (
        "分出再保险财务收益",
        "分出再保险财务损益",
        "分出再保险财务费用",
        "在损益中确认的分出再保险合同金融变动额",
        "所持再保险合约的财务收入净额",
        "所持再保险合约的财务(开支)/收入净额",
        "来自再保险合同的净财务收入",
    ),
}

_CARRYING_ROW_RE = re.compile(
    r"(?:账面价值|账面净值|carryingamount|netbookvalue)$",
    re.IGNORECASE,
)
_INS_CONTRACT_LINE_RE = re.compile(
    r"^(?:签发的)?(?:分出)?(?:再)?(?:保险|保)合[同约](?:资产|负债)$|^所持再保险合约的开支净额$",
    re.IGNORECASE,
)
_NON_GMM_MODEL_RE = re.compile(
    r"未采用保费分配法|非保费分配法|并非按保费分配法|不以保费分配法|general\s+model|通用模型",
    re.IGNORECASE,
)
_PAA_MODEL_RE = re.compile(
    r"(?<!未)(?<!非)(?<!不)(?:采用|按|以)保费分配法|premium\s+allocation\s+approach|\bPAA\b",
    re.IGNORECASE,
)
_CSM_OR_INITIAL_RE = re.compile(
    r"履约现金流量和合同服务边际|合同服务边际(?:余额调节表|的分析)|当期初始确认|初始确认时|基础项目|直接参与分红特征",
    re.IGNORECASE,
)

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
    bs_side: str = ""
    main_eps_unit: str = ""
    label_override: str = ""

    @property
    def match_label(self) -> str:
        return self.label_override or self.main_row.label


def _generate_note_queries(structure: DocumentStructure) -> list[NoteQuery]:
    queries: list[NoteQuery] = []
    for mt in structure.main_tables:
        if mt.statement_type == "股东权益变动表":
            continue
        amt_cols = mt.amount_columns
        scopes_in_table = {c.scope for c in amt_cols if c.scope in {"合并", "母公司"}}
        is_dual = len(scopes_in_table) >= 2
        cur_bs_side = ""
        cur_eps_unit = ""
        prev_empty_row_label = ""
        for row in mt.rows:
            if row.is_section_header or (not row.has_any_amount and not row.note_ref_by_col):
                norm_h = normalize_acct_label(row.label)
                if row.label.strip():
                    prev_empty_row_label = row.label.strip()
                if mt.statement_type == "资产负债表":
                    if norm_h in {"资产", "assets"}:
                        cur_bs_side = "asset"
                    elif norm_h in {"负债", "liabilities"}:
                        cur_bs_side = "liability"
                    elif norm_h in {"权益", "股东权益", "所有者权益", "equity", "本公司股东应占资本及储备"}:
                        cur_bs_side = "equity"
                if mt.statement_type in {"利润表", "全面收益表"} and re.search(r"每股盈利|每股收益|earningspershare", norm_h):
                    if "美元" in norm_h:
                        cur_eps_unit = "元"
                    elif "港元" in norm_h or "港币" in norm_h:
                        cur_eps_unit = "元"
                    elif "人民币" in norm_h or "元" in norm_h:
                        cur_eps_unit = "元"
                    elif "美仙" in norm_h or "港仙" in norm_h or "仙" in norm_h or "分" in norm_h:
                        cur_eps_unit = "仙"
                if row.is_section_header or not row.note_ref_by_col:
                    continue
            if not row.note_ref_by_col:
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
                eff_period = col.period
                lbl_override = ""
                if mt.statement_type == "现金流量表" and col.period.year and prev_empty_row_label:
                    row_norm_cf = compact(to_simplified(row.label)).lower()
                    prev_norm_cf = compact(to_simplified(prev_empty_row_label)).lower()
                    if re.search(r"现金及现金等价物|cashandcashequivalents", prev_norm_cf):
                        if re.fullmatch(r"(?:at|asat|于)?(?:31december|december31|12月31日)", row_norm_cf):
                            y_cf = col.period.year
                            eff_period = PeriodInfo(kind="point", label=f"{y_cf:04d}-12-31", year=y_cf, end_date=f"{y_cf:04d}-12-31", balance_edge="closing")
                            lbl_override = "现金及现金等价物"
                        elif re.fullmatch(r"(?:at|asat|于)?(?:1january|january1|1月1日)", row_norm_cf):
                            y_cf = col.period.year - 1
                            eff_period = PeriodInfo(kind="point", label=f"{y_cf:04d}-12-31", year=y_cf, end_date=f"{y_cf:04d}-12-31", balance_edge="closing")
                            lbl_override = "现金及现金等价物"
                queries.append(
                    NoteQuery(
                        main_table=mt,
                        main_row=row,
                        main_col=col,
                        main_value=val,
                        raw_ref=raw_ref,
                        canonical_path=canon,
                        scope=eff_scope,
                        period=eff_period,
                        is_dual_scope_main=is_dual,
                        had_slash_split=has_slash,
                        bs_side=cur_bs_side,
                        main_eps_unit=cur_eps_unit if normalize_acct_label(row.label) in {"基本", "摊薄", "basic", "diluted"} else "",
                        label_override=lbl_override,
                    )
                )
    return queries


@dataclass
class _L2CompositeTarget:
    """Deterministic multi-source target (e.g. IFRS 17 GMM + PAA exact partition)."""
    tables: tuple[LogicalTable, ...]
    rows: tuple[TableRow, ...]
    cols: tuple[TableColumn, ...]
    score: int
    formula_note: str = ""


def _collect_node_and_descendants(
    structure: DocumentStructure,
    canon_path: str,
) -> tuple[list[OutlineNode], list[LogicalTable], list[Any]]:
    nodes = list(structure.note_index.get(canon_path, ()))
    if not nodes and "," in canon_path:
        # Support explicit comma-separated compound note refs (e.g. '11,26') without fabricating refs.
        parts = [canonicalize_note_path(p.strip()) for p in canon_path.split(",") if p.strip()]
        seen_nids: set[str] = set()
        for part in parts:
            for n in structure.note_index.get(part, ()):
                if n.node_id not in seen_nids:
                    seen_nids.add(n.node_id)
                    nodes.append(n)
            if not any(structure.note_index.get(part, ())):
                for key, nlist in structure.note_index.items():
                    if key.endswith(f".{part}"):
                        for n in nlist:
                            if n.node_id not in seen_nids:
                                seen_nids.add(n.node_id)
                                nodes.append(n)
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
    def _single_score(m_lbl: str, n_lbl: str, sub_lbl: str) -> int:
        ml = normalize_acct_label(m_lbl)
        nl = normalize_acct_label(n_lbl)
        sub = normalize_acct_label(sub_lbl)
        if not ml:
            return 0
        if nl == ml:
            return 100
        # Reject unrecognised deferred tax lines matching recognised deferred tax assets/liabilities.
        if (
            (nl.startswith("未确认") or nl.startswith("unrecognised") or nl.startswith("unrecognized"))
            and not (ml.startswith("未确认") or ml.startswith("unrecognised") or ml.startswith("unrecognized"))
        ):
            return 0
        if sub and sub == ml and nl in _GENERIC_TOTAL_LABELS:
            return 95
        # Strip trailing parentheticals like "(RMB yuan per share)" / "（美仙）" before synonym matching.
        ml_base = re.sub(r"\([^)]*\)", "", ml).strip("/╱")
        nl_base = re.sub(r"\([^)]*\)", "", nl).strip("/╱")
        ml_sym = re.sub(r"[╱/()（）]", "", ml)
        nl_sym = re.sub(r"[╱/()（）]", "", nl)
        # Exact concept synonym equivalence (guard against reinsurance qualifiers crossing over!).
        ml_has_reins = bool(re.search(r"分出|摊回|所持再保险|再保(?:险)?合[同约]|reinsurance", ml))
        nl_has_reins = bool(re.search(r"分出|摊回|所持再保险|再保(?:险)?合[同约]|reinsurance", nl))
        nl_core = re.sub(r"(?:合计|小计|净额|总额|余额)$", "", nl)
        nl_base_core = re.sub(r"(?:合计|小计|净额|总额|余额)$", "", nl_base)
        if ml_has_reins == nl_has_reins:
            ml_has_other = bool(re.match(r"^(?:其他|other)", ml))
            nl_has_other = bool(re.match(r"^(?:其他|other)", nl))
            if ml_has_other == nl_has_other:
                ml_cands = {x for x in (ml, ml_base, ml_sym) if x}
                nl_cands = {x for x in (nl, nl_base, nl_core, nl_base_core, nl_sym) if x}
                for _canon, syns in _CONCEPT_SYNONYMS.items():
                    s_norm = [compact(to_simplified(x)).lower().replace("╱", "/") for x in syns]
                    s_sym = [re.sub(r"[╱/()（）]", "", x) for x in s_norm]
                    ml_hit = any(
                        s in ml_cands or (len(s) >= 6 and s == re.sub(r"(?:合计|小计|净额|总额|余额)$", "", ml))
                        for s in s_norm
                    ) or any(len(ss) >= 4 and ss in ml_cands for ss in s_sym)
                    if ml_hit:
                        if any(
                            s in nl_cands or (len(s) >= 6 and len(nl) <= len(s) + 3 and nl.endswith(s))
                            for s in s_norm
                        ) or any(len(ss) >= 4 and ss in nl_cands for ss in s_sym):
                            return 85
                        if sub and any(s == sub or (len(s) >= 6 and s in sub) for s in s_norm) and nl in _GENERIC_TOTAL_LABELS:
                            return 80
        if ml_base and nl_base and ml_base == nl_base:
            return 90
        if ml_sym and nl_sym and ml_sym == nl_sym:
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
        ml_toks = {t for t in re.findall(r"[a-z]{3,}", to_simplified(m_lbl).lower()) if t not in {"the", "and", "for", "from", "with", "that", "not", "may", "will", "other", "net", "total", "year"}}
        nl_toks = {t for t in re.findall(r"[a-z]{3,}", to_simplified(n_lbl).lower()) if t not in {"the", "and", "for", "from", "with", "that", "not", "may", "will", "other", "net", "total", "year"}}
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

    best = _single_score(main_label, note_label, subtitle)
    # Split bilingual titles like "Due from group companies (a) 应收集团内公司款项" or "投资物业 (INVESTMENT PROPERTIES)".
    if best < 90:
        for cand_str in (note_label,):
            if not cand_str:
                continue
            s_cand = to_simplified(cand_str)
            m_bili = re.search(r"([\u3400-\u9fff][\u3400-\u9fff、，,（）()/╱&·\-\s]*)", s_cand)
            if m_bili and re.search(r"[A-Za-z]{3,}", s_cand):
                zh_part = m_bili.group(1).strip()
                best = max(best, _single_score(main_label, zh_part, subtitle))
                en_part = re.sub(r"[\u3400-\u9fff（）()、，,╱&·]+", " ", s_cand)
                en_part = re.sub(r"\s+", " ", en_part).strip()
                if en_part:
                    best = max(best, _single_score(main_label, en_part, subtitle))
    return best


def _is_reins_text(text: str) -> bool:
    return bool(re.search(r"分出|摊回|再保(?:险)?合[同约]|所持再保险|reinsurance", to_simplified(text), re.IGNORECASE))


def _row_matches_suffix_semantics(main_lbl_norm: str, suffix: str) -> tuple[bool, int]:
    """Check whether a rollforward row suffix (after date/年末) semantically matches main_lbl_norm."""
    suf = normalize_acct_label(suffix)
    if not suf or suf in {"余额", "账面价值", "净值", "balance", "carryingamount"}:
        return True, 0
    if _label_match_score(main_lbl_norm, suf) < 70:
        return False, 0
    # Strict direction checks: asset vs liability, reinsurance vs direct, gross vs net.
    main_reins = _is_reins_text(main_lbl_norm)
    suf_reins = _is_reins_text(suf)
    if main_reins != suf_reins:
        return False, 0
    main_asset = "资产" in main_lbl_norm or "asset" in main_lbl_norm
    main_liab = "负债" in main_lbl_norm or "liabilit" in main_lbl_norm
    suf_asset = "资产" in suf or "asset" in suf
    suf_liab = "负债" in suf or "liabilit" in suf
    if main_asset and not main_liab and suf_liab and not suf_asset:
        return False, 0
    if main_liab and not main_asset and suf_asset and not suf_liab:
        return False, 0
    # Disallow matching net asset/liability summary line when main asks for gross asset or gross liability
    # (allow 递延税项资产净额 for 递延所得税资产!).
    is_deferred_tax = "递延所得税" in main_lbl_norm or "递延税项" in main_lbl_norm
    if not is_deferred_tax and "净" not in main_lbl_norm and re.search(r"净资产|净负债|净额|net", suf, re.IGNORECASE):
        return False, 0
    return True, 25


def _detect_ifrs17_model_tag(table: LogicalTable) -> str:
    """Return 'gmm' (non-PAA / general model), 'paa', or '' strictly from IFRS 17 column structure or explicit text."""
    ctx = to_simplified(f"{table.subtitle} {' '.join(table.context_lines[-3:])}")
    if _CSM_OR_INITIAL_RE.search(ctx) or _CSM_OR_INITIAL_RE.search(to_simplified(table.title)):
        return ""
    # Priority 1: IFRS 17 standard column structure (immune to leaked context_lines from preceding table!).
    amt_cols = [c for c in table.amount_columns if c.measure_role not in {"original_currency", "share_count"}]
    hdrs = " ".join(to_simplified(" ".join(c.header_path)) for c in amt_cols)
    if re.search(r"合约服务边际|合同服务边际|追溯法|公平值法", hdrs):
        return ""
    if len(amt_cols) == 5 and re.search(r"现值估计", hdrs) and re.search(r"风险调整", hdrs):
        return "paa"
    if len(amt_cols) == 4 and re.search(r"未到期责任", hdrs) and re.search(r"已发生赔款", hdrs) and not re.search(r"现值估计", hdrs):
        return "gmm"
    # Priority 2: explicit text banner/subtitle.
    has_gmm = bool(_NON_GMM_MODEL_RE.search(ctx))
    has_paa = bool(_PAA_MODEL_RE.search(ctx))
    if has_gmm and not has_paa:
        return "gmm"
    if has_paa and not has_gmm:
        return "paa"
    return ""


def _table_is_reinsurance_rf(table: LogicalTable) -> bool:
    """True if an IFRS 17 rollforward table specifically tracks reinsurance contracts held."""
    # Priority 1: explicit column headers (immune to leaked context_lines from preceding table!).
    hdrs = " ".join(to_simplified(" ".join(c.header_path)) for c in table.amount_columns)
    if re.search(r"弥补亏损|已发生赔款资产|未到期责任资产|loss[- ]?recovery|assets?\s+for\s+incurred", hdrs, re.IGNORECASE):
        return True
    if re.search(r"未到期责任负债|已发生赔款负债|合约服务边际|合同服务边际|liabilities\s+for\s+(?:remaining|incurred)", hdrs, re.IGNORECASE):
        return False
    # Priority 2: subtitle / context banner.
    ctx = to_simplified(f"{table.subtitle} {' '.join(table.context_lines[-2:])}")
    return _is_reins_text(ctx)


def _locate_in_rollforward(
    table: LogicalTable,
    query: NoteQuery,
) -> list[tuple[LogicalTable, TableRow, TableColumn, int]]:
    """Locate target closing/opening carrying-amount cell inside a T2 rollforward matrix."""
    hits: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
    if not table.amount_columns:
        return hits
    # Cash-flow / income-statement duration queries should never match balance rollforward ending rows.
    if query.period.kind == "duration" and query.main_table.statement_type in {"现金流量表", "利润表", "全面收益表"}:
        return hits

    main_year = query.period.year
    tbl_year = _table_year(table)
    main_lbl_norm = normalize_acct_label(query.match_label)

    # Prefer total column if present; else match column scope/period or single amount col.
    total_cols = [c for c in table.amount_columns if c.is_total_col]
    cand_cols = total_cols if total_cols else [c for c in table.amount_columns if c.measure_role not in {"original_currency", "share_count"}]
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

    # If a T2 table has multiple total cols (e.g. GMM + PAA, or subtotal + grand total),
    # handle exact GMM+PAA pair downstream in _collect_ifrs17_single_table_composites; here check if grand 总计 exists.
    if len(cand_cols) >= 2 and all(c.is_total_col for c in cand_cols):
        grand = [c for c in cand_cols if compact(to_simplified(c.leaf_header)) in {"总计", "grandtotal"}]
        if len(grand) == 1:
            cand_cols = grand

    # Prefer NBV block rows when the table contains an explicit 账面价值 / carrying amount block.
    nbv_rows = [r for r in table.rows if not r.is_section_header and r.block_name and _NBV_BLOCK_RE.search(to_simplified(r.block_name))]
    search_rows = nbv_rows if nbv_rows else [r for r in table.rows if not r.is_section_header]

    # Precompute subtitle/aux scoring adjustments.
    has_nbv = bool(nbv_rows)
    if has_nbv and total_cols and cand_cols:
        cand_cols = [total_cols[-1]]
    elif has_nbv and not total_cols and cand_cols:
        if all(c.period.kind == "unknown" and not c.leaf_header for c in cand_cols):
            cand_cols = [max(cand_cols, key=lambda c: c.col_idx)]

    tbl_ctx = to_simplified(f"{table.title} {table.subtitle} {' '.join(table.context_lines[-2:])}")
    is_aux = bool(_AUX_NOTE_TABLE_RE.search(tbl_ctx)) and not bool(_AUX_NOTE_TABLE_RE.search(to_simplified(query.main_row.label)))
    # Cross-check reinsurance affinity at table level to avoid mixing direct & ceded contracts.
    tbl_has_reins = _table_is_reinsurance_rf(table)
    main_has_reins = _is_reins_text(main_lbl_norm)
    if _INS_CONTRACT_LINE_RE.match(main_lbl_norm) and main_has_reins != tbl_has_reins:
        return []

    def _row_score_base(*, is_closing: bool, suffix_bonus: int = 0) -> int:
        is_fv_rf = bool(
            table.rows
            and table.rows[0].is_section_header
            and re.fullmatch(r"(?:公平值|公允价值|估值)[：:]?", to_simplified(table.rows[0].label).strip())
        )
        score = 118 if (has_nbv or is_fv_rf) else 75
        if is_closing:
            score += 4
        score += suffix_bonus
        if _label_match_score(query.match_label, table.title, table.subtitle) >= 80:
            score += 20
        elif table.subtitle and _label_match_score(query.match_label, table.subtitle) >= 70:
            score += 15
        if is_aux:
            score -= 35
        if main_has_reins == tbl_has_reins and suffix_bonus > 0:
            score += 5
        return score

    # Share-capital table guard: only match share-capital main lines (never 雇员股票信托 / 其他准备金).
    col0_hdr = compact(to_simplified(" ".join(table.columns[0].header_path))) if table.columns else ""
    first_sec = compact(to_simplified(table.rows[0].label)) if (table.rows and table.rows[0].is_section_header) else ""
    if (
        (col0_hdr in {"股本", "sharecapital"} or re.match(r"^普通股", first_sec))
        and not re.search(r"股本|普通股|sharecapital", main_lbl_norm)
    ):
        return []

    # Step B: Explicit full closing date row matching main_year directly (with optional item suffix!).
    if main_year:
        explicit_re = re.compile(
            rf"^(?:于?{main_year}年12月31日(?:之|的)?(?:结余|余额)?|{main_year}[-/.]12[-/.]31|(?:at|asat)?31december{main_year})(?:的)?(?P<suffix>.*)$",
            re.IGNORECASE,
        )
        explicit_hits: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
        for r in search_rows:
            norm = normalize_acct_label(r.label)
            m = explicit_re.match(norm)
            if not m:
                continue
            ok_suf, suf_bonus = _row_matches_suffix_semantics(main_lbl_norm, m.group("suffix"))
            if not ok_suf:
                continue
            for c in cand_cols:
                if r.values.get(c.col_idx) is None:
                    continue
                score = _row_score_base(is_closing=True, suffix_bonus=suf_bonus) + (8 if c.is_total_col else 0)
                explicit_hits.append((table, r, c, score))
        if explicit_hits:
            return explicit_hits

    # Step B2: IFRS 17 closing asset/liability exact row match (only when reinsurance affinity & model match).
    if _INS_CONTRACT_LINE_RE.match(main_lbl_norm) and main_has_reins == tbl_has_reins:
        mtag = _detect_ifrs17_model_tag(table)
        if mtag in {"gmm", "paa"} and (tbl_year == main_year or tbl_year is None):
            want_asset = "资产" in main_lbl_norm or "asset" in main_lbl_norm
            want_liab = "负债" in main_lbl_norm or "liabilit" in main_lbl_norm
            target_edge = "年末资产" if want_asset else ("年末负债" if want_liab else "")
            if target_edge:
                for r in search_rows:
                    rn = normalize_acct_label(r.label)
                    if rn == target_edge or (want_asset and rn == "期末资产") or (want_liab and rn == "期末负债"):
                        for c in cand_cols:
                            if r.values.get(c.col_idx) is not None:
                                return [(table, r, c, 122 + (8 if c.is_total_col else 0))]
            # P&L line inside IFRS 17 rollforward (e.g. 所持再保险合约的开支净额).
            if query.period.kind == "duration":
                for r in search_rows:
                    if _label_match_score(query.main_row.label, r.label) >= 80:
                        for c in cand_cols:
                            if r.values.get(c.col_idx) is not None:
                                return [(table, r, c, 118 + (8 if c.is_total_col else 0))]

    # Step C: Generic closing/opening keyword fallback (also supporting '年末的<科目>' / '其中：<科目>').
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
    suf_edge_re = re.compile(r"^(?:年末|期末)(?:的)?(?P<suffix>.+)$" if want_closing else r"^(?:年初|期初)(?:的)?(?P<suffix>.+)$")
    in_closing_section = False
    for r in search_rows:
        raw_norm = compact(to_simplified(r.label)).lower()
        norm = normalize_acct_label(r.label)
        suf_bonus = 0
        matched = False
        if want_closing and re.match(r"^(?:年初|期初|opening|1january|20\d{2}年1月1日)", raw_norm, re.IGNORECASE):
            in_closing_section = False
            continue
        if edge_re.search(norm):
            matched = True
            in_closing_section = True
        else:
            ms = suf_edge_re.match(norm)
            if ms:
                ok_suf, suf_bonus = _row_matches_suffix_semantics(main_lbl_norm, ms.group("suffix"))
                if ok_suf:
                    matched = True
                    in_closing_section = True
            elif in_closing_section and want_closing:
                # Match trailing '其中：保险合同负债' immediately under '年末的保险合同负债净额'.
                m_sub = re.match(r"^(?:其中[：:]|including[：:])(?P<suffix>.+)$", raw_norm, re.IGNORECASE)
                if m_sub:
                    ok_suf, suf_bonus = _row_matches_suffix_semantics(main_lbl_norm, m_sub.group("suffix"))
                    if ok_suf and suf_bonus > 0:
                        matched = True
                        suf_bonus += 5
        if not matched:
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
            score = _row_score_base(is_closing=want_closing, suffix_bonus=suf_bonus) + (8 if c.is_total_col else 0)
            hits.append((table, r, c, score))
    return hits


def _collect_ifrs17_single_table_composite(
    table: LogicalTable,
    query: NoteQuery,
) -> _L2CompositeTarget | None:
    """Exact single-table IFRS 17 GMM + PAA partition sum (2 total cols, 0 guessing)."""
    main_lbl_norm = normalize_acct_label(query.match_label)
    if query.period.kind != "point" or not _INS_CONTRACT_LINE_RE.match(main_lbl_norm):
        return None
    if table.archetype != TableArchetype.T2_ROLLFORWARD:
        return None
    main_year = query.period.year
    tbl_year = _table_year(table)
    if main_year and tbl_year and tbl_year != main_year:
        return None
    total_cols = [c for c in table.amount_columns if c.is_total_col]
    # Skip tables that already have an explicit outer '总计' column.
    if len(total_cols) != 2:
        return None
    # Verify header paths or table context explicitly partition into non-PAA (GMM) and PAA.
    col_hdrs = [to_simplified(" ".join(c.header_path)) for c in total_cols]
    has_gmm_col = any(_NON_GMM_MODEL_RE.search(h) for h in col_hdrs)
    has_paa_col = any(_PAA_MODEL_RE.search(h) for h in col_hdrs)
    if not (has_gmm_col and has_paa_col):
        # Some PDFs collapse both group banners onto the same parent header span (e.g. '未采用保费分配法计量的合同 采用保费分配法计量的合同').
        merged_both = all(_NON_GMM_MODEL_RE.search(h) and _PAA_MODEL_RE.search(h) for h in col_hdrs)
        if not merged_both:
            return None
    # Verify columns match query period if column period is declared.
    if main_year and any(c.period.year for c in total_cols):
        if not all(c.period.year == main_year for c in total_cols):
            return None
    # Find the exact closing balance row matching main_lbl_norm (prefer '其中：<main_lbl>' over '净额').
    best_row: TableRow | None = None
    best_prio = -1
    in_closing = False
    for r in table.rows:
        if r.is_section_header:
            continue
        raw_norm = compact(to_simplified(r.label)).lower()
        norm = normalize_acct_label(r.label)
        if re.match(r"^(?:年初|期初|opening|1january|20\d{2}年1月1日)", raw_norm, re.IGNORECASE):
            in_closing = False
            continue
        if re.match(r"^(?:年末|期末|20\d{2}年12月31日)", raw_norm):
            in_closing = True
        m_sub = re.match(r"^(?:其中[：:]|including[：:])(?P<suf>.+)$", raw_norm, re.IGNORECASE)
        if in_closing and m_sub:
            ok_s, _ = _row_matches_suffix_semantics(main_lbl_norm, m_sub.group("suf"))
            if ok_s and all(r.values.get(c.col_idx) is not None for c in total_cols):
                if best_prio < 3:
                    best_row, best_prio = r, 3
        ms = re.match(r"^(?:年末|期末|20\d{2}年12月31日)(?:的)?(?P<suf>.+)$", norm)
        if ms:
            ok_s, _ = _row_matches_suffix_semantics(main_lbl_norm, ms.group("suf"))
            if ok_s and all(r.values.get(c.col_idx) is not None for c in total_cols):
                if best_prio < 2:
                    best_row, best_prio = r, 2
    if best_row is None:
        return None
    return _L2CompositeTarget(
        tables=(table, table),
        rows=(best_row, best_row),
        cols=(total_cols[0], total_cols[1]),
        score=135,
        formula_note="IFRS17(GMM+PAA单表合计)",
    )


def _locate_in_table(
    table: LogicalTable,
    query: NoteQuery,
    *,
    is_single_item_note: bool,
) -> list[tuple[LogicalTable, TableRow, TableColumn, int]]:
    if table.archetype == TableArchetype.T5_NON_ARITHMETIC or not table.amount_columns:
        return []

    main_lbl_norm = normalize_acct_label(query.match_label)
    # Cash-flow duration queries about financing/investing cash actions (付款/所得款项/偿还/发行/赎回)
    # must NOT falsely match point-in-time balance-sheet snapshot tables.
    if (
        query.main_table.statement_type == "现金流量表"
        and query.period.kind == "duration"
        and re.search(r"付款|所得款项|偿还|发行|赎回", main_lbl_norm)
    ):
        non_ign_cols = [c for c in table.amount_columns if c.measure_role not in {"original_currency", "share_count"}]
        if non_ign_cols and all(c.period.kind == "point" for c in non_ign_cols):
            return []

    aux_penalty = 0
    lead_hdrs = " ".join(" ".join(c.header_path) for c in table.columns[:2])
    ctx_str = to_simplified(f"{table.subtitle} {lead_hdrs} {' '.join(table.context_lines[-2:])}")
    if _AUX_NOTE_TABLE_RE.search(ctx_str) and not _AUX_NOTE_TABLE_RE.search(to_simplified(query.match_label)):
        aux_penalty = -35
    # Filter out generic reconciliation/tax-rate tables when another exact tax-charge table matches.
    _tax_recon_re = re.compile(r"税项支出与会计溢利|tax\s+charges?\s+and\s+accounting|对账[：:]", re.IGNORECASE)
    if "税" in main_lbl_norm and _tax_recon_re.search(ctx_str):
        aux_penalty = -35
    sub_bonus = 15 if (table.subtitle and _label_match_score(query.match_label, table.subtitle) >= 70) else 0

    has_bare_date_rf = (
        query.period.kind == "point"
        and any(normalize_acct_label(r.label) in {"1月1日", "于1月1日", "于财政年初", "财政年初"} for r in table.rows)
        and any(normalize_acct_label(r.label) in {"12月31日", "于12月31日", "于财政年末", "财政年末"} for r in table.rows)
    )
    if table.archetype == TableArchetype.T2_ROLLFORWARD or has_bare_date_rf:
        rf_hits = _locate_in_rollforward(table, query)
        if rf_hits:
            return rf_hits

    # Find period + scope compatible amount columns.
    cand_cols: list[tuple[TableColumn, int]] = []
    is_oci_query = "其他综合收益" in main_lbl_norm or "othercomprehensiveincome" in main_lbl_norm
    is_provision_query = bool(re.search(r"减值准备|坏账准备|allowance|impairment", main_lbl_norm, re.IGNORECASE))
    is_notional_query = "名义" in main_lbl_norm or "notional" in main_lbl_norm
    full_hdrs = [compact(to_simplified(" ".join(c.header_path))).lower() for c in table.amount_columns]
    tbl_splits_asset_liab = (
        any(re.search(r"资产|assets?", h, re.IGNORECASE) for h in full_hdrs)
        and any(re.search(r"负债|liabilit", h, re.IGNORECASE) for h in full_hdrs)
    )
    main_wants_asset = bool(re.search(r"资产$|assets?$", main_lbl_norm, re.IGNORECASE)) or query.bs_side == "asset"
    main_wants_liab = bool(re.search(r"负债$|liabilities?$", main_lbl_norm, re.IGNORECASE)) or query.bs_side == "liability"
    col_exact_matches_main_ids: set[int] = set()

    # Stacked multi-year T1 table guard (e.g. col 0 header carries '2025年12月31日', mid-table section header '2024年12月31日').
    row_year_map: dict[int, int] = {}
    init_yr: int | None = None
    if table.columns and table.columns[0].header_path:
        ym0 = re.search(r"(20\d{2})\s*年\s*12\s*月\s*31\s*日", to_simplified(" ".join(table.columns[0].header_path)))
        if ym0:
            init_yr = int(ym0.group(1))
    distinct_sec_yrs: set[int] = set()
    cur_ry = init_yr
    for r_y in table.rows:
        if r_y.is_section_header:
            ym_s = re.search(r"(20\d{2})\s*年\s*12\s*月\s*31\s*日", to_simplified(r_y.label))
            if ym_s:
                cur_ry = int(ym_s.group(1))
                distinct_sec_yrs.add(cur_ry)
        if cur_ry is not None:
            row_year_map[r_y.row_idx] = cur_ry
    has_stacked_years = bool(init_yr and any(y != init_yr for y in distinct_sec_yrs))
    if init_yr and not has_stacked_years and table.rows:
        grand_totals = [
            r for r in table.rows
            if r.is_total and normalize_acct_label(r.label) in _GENERIC_TOTAL_LABELS
        ]
        if len(grand_totals) == 2:
            gt0_idx = next((i for i, rr in enumerate(table.rows) if rr is grand_totals[0]), -1)
            if 0 <= gt0_idx < len(table.rows) - 1:
                next_r = table.rows[gt0_idx + 1]
                first_lbl = normalize_acct_label(table.rows[0].label)
                if first_lbl and normalize_acct_label(next_r.label) == first_lbl:
                    for rr in table.rows[: gt0_idx + 1]:
                        row_year_map[rr.row_idx] = init_yr
                    for rr in table.rows[gt0_idx + 1 :]:
                        row_year_map[rr.row_idx] = init_yr - 1
                    has_stacked_years = True

    for c in table.amount_columns:
        if c.measure_role in {"original_currency", "share_count"}:
            continue
        ok_sc, strict_sc = _scope_compatible(query.scope, table.scope, c.scope)
        if not ok_sc:
            continue
        ok_p, p_score = _period_matches(c, query.period, table.title)
        if not ok_p and c.period.kind == "unknown" and query.period.kind == "point":
            if has_stacked_years and query.period.year in set(row_year_map.values()):
                ok_p, p_score = True, 9
            elif init_yr and query.period.year == init_yr:
                ok_p, p_score = True, 9
        if not ok_p:
            continue
        full_hdr = compact(to_simplified(" ".join(c.header_path))).lower()
        leaf = compact(to_simplified(c.leaf_header)).lower()
        # OCI income-statement duration queries must not hit pure balance-sheet point date columns,
        # and balance-sheet OCI point queries must not hit pure P&L duration flow columns (e.g. 税前/所得税/税后净额).
        if is_oci_query and query.period.kind == "duration" and c.period.kind == "point":
            if not re.search(r"税后净额|税后归属于|发生额|netoftax", full_hdr, re.IGNORECASE):
                continue
        if is_oci_query and query.period.kind == "point" and c.period.kind == "duration":
            if not re.search(r"余额|期末|年末|12月31日|balance|closing", full_hdr, re.IGNORECASE):
                continue
        m_prio = _MEASURE_PRIORITY.get(c.measure_role, 6)
        if m_prio >= 90:
            continue
        col_score = p_score * 10 + (15 if strict_sc else 0) - m_prio
        if c.is_total_col:
            col_score += 35
        if leaf and _label_match_score(query.main_row.label, c.leaf_header) >= 95:
            col_score += 45
        if not is_provision_query and c.measure_role == "provision":
            col_score -= 30
        if not is_notional_query and re.search(r"名义金额|合同金额|notional", full_hdr, re.IGNORECASE):
            col_score -= 35
        if tbl_splits_asset_liab and not (main_wants_asset and main_wants_liab):
            col_has_asset = bool(re.search(r"资产|assets?", full_hdr, re.IGNORECASE))
            col_has_liab = bool(re.search(r"负债|liabilit", full_hdr, re.IGNORECASE))
            if main_wants_asset and col_has_asset and not col_has_liab:
                col_score += 30
            elif main_wants_asset and col_has_liab and not col_has_asset:
                col_score -= 30
            elif main_wants_liab and col_has_liab and not col_has_asset:
                col_score += 30
            elif main_wants_liab and col_has_asset and not col_has_liab:
                col_score -= 30
        if query.period.kind == "point":
            if c.period.kind == "point":
                col_score += 25
            if c.measure_role != "provision":
                if _POINT_MOVEMENT_COL_RE.search(leaf):
                    col_score -= 25
                elif _POINT_CLOSING_COL_RE.search(leaf):
                    col_score += 25
            # Deferred tax tables expose both tax amount and temporary difference or offset/after-offset columns.
            if _DEFERRED_TAX_TEMP_DIFF_RE.search(leaf):
                col_score -= 20
            if re.search(r"抵销后余额|抵销后净额|互抵后余额|互抵后净额|afteroffset", full_hdr, re.IGNORECASE):
                col_score += 25
            elif re.search(r"互抵金额|抵销金额|offsetamount", full_hdr, re.IGNORECASE):
                col_score -= 25
            if leaf and leaf == main_lbl_norm:
                col_score += 35
                col_exact_matches_main_ids.add(c.col_idx)
            elif leaf and "递延所得税" in main_lbl_norm and leaf in main_lbl_norm:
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
    if query.period.kind == "point" and (any(c.period.kind == "point" for c in best_cols) or init_yr):
        period_kind_bonus = 25 if aux_penalty == 0 else 0
    elif query.period.kind == "duration" and any(c.period.kind == "duration" for c in best_cols):
        period_kind_bonus = 25 if aux_penalty == 0 else 0
    else:
        period_kind_bonus = 0

    # Single-item note with gross + less:provision + net total row MUST select the net total / carrying-value row!
    total_rows = [
        r for r in table.rows
        if not r.is_section_header
        and (r.is_total or _TOTAL_ROW_RE.search(normalize_acct_label(r.label)))
        and (not has_stacked_years or not query.period.year or row_year_map.get(r.row_idx) == query.period.year)
    ]
    carrying_rows = [
        r for r in table.rows
        if not r.is_section_header and _CARRYING_ROW_RE.search(normalize_acct_label(r.label))
    ]
    has_provision_deduction = any(
        re.search(r"减[：:].*(?:准备|减值)|less.*(?:allowance|impairment|provision)", to_simplified(r.label), re.IGNORECASE)
        for r in table.rows
    )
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
        has_after_offset_col = any(
            re.search(r"抵销后余额|抵销后净额|互抵后余额|互抵后净额", compact(to_simplified(" ".join(c.header_path))))
            for c in table.amount_columns
        )
        if (has_asset_kw and has_liab_kw and not tbl_has_temp_diff_col) or has_offset_kw or has_after_offset_col:
            dt_offset_bonus = 40
        elif tbl_has_temp_diff_col:
            dt_offset_bonus = -25

    if any(c.col_idx in col_exact_matches_main_ids for c in best_cols) and not (is_net_deferred_tax_query and tbl_has_temp_diff_col):
        data_rows = [r for r in table.rows if not r.is_section_header and r.has_any_amount]
        target_r = total_rows[-1] if total_rows else (data_rows[0] if len(data_rows) == 1 else None)
        if target_r is not None:
            out: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
            for c in best_cols:
                if c.col_idx in col_exact_matches_main_ids and target_r.values.get(c.col_idx) is not None:
                    m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                    out.append((table, target_r, c, 118 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus + dt_offset_bonus))
            if out:
                return out

    if is_single_item_note and (carrying_rows or (total_rows and (has_provision_deduction or any(c.measure_role == "net" for c in best_cols)))):
        chosen_r = carrying_rows[-1] if carrying_rows else total_rows[-1]
        out = []
        for c in best_cols:
            if chosen_r.values.get(c.col_idx) is not None:
                m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                out.append((table, chosen_r, c, 112 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus))
        if out:
            return out

    # IFRS 17 / CAS 25 expense-analysis tables often show both "by nature" subtotals and an explicit
    # "列报为“<statement line>”" row ("by function"). The explicit presentation row MUST always win.
    if len(main_lbl_norm) >= 2:
        pres_pat = re.compile(rf"列报为[“\"']?{re.escape(main_lbl_norm)}[”\"']?$", re.IGNORECASE)
        pres_hits = []
        for r_p in table.rows:
            if r_p.is_section_header:
                continue
            rp_raw = compact(to_simplified(r_p.label)).lower()
            if pres_pat.search(rp_raw):
                for c in best_cols:
                    if r_p.values.get(c.col_idx) is not None:
                        m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                        pres_hits.append((table, r_p, c, 120 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus + dt_offset_bonus))
        if pres_hits:
            return pres_hits

    # Combined multi-section note table: match section header OR merged-prefix first row -> following 小计 row!
    merged_prefix_skip_rows: set[int] = set()
    for idx_r, r_start in enumerate(table.rows):
        rn_start = normalize_acct_label(r_start.label)
        is_sec_match = r_start.is_section_header and _label_match_score(query.main_row.label, r_start.label) >= 90
        is_merged_prefix = (
            not r_start.is_section_header
            and not r_start.is_total
            and not r_start.is_subtotal
            and len(main_lbl_norm) >= 4
            and rn_start.startswith(main_lbl_norm)
            and len(rn_start) > len(main_lbl_norm) + 2
            and not _NET_PRESENTED_ROW_RE.search(rn_start)
            and "(" not in rn_start
        )
        if is_sec_match or is_merged_prefix:
            # Skip early section-total return when the section splits P&L vs OCI explicitly
            # (let the P&L/OCI presentation locator below pick the exact row!).
            has_pl_oci_split = any(
                re.search(r"(?:于合并收入表中确认|在损益中确认|于其他全面收入中确认|在其他综合收益中确认)", normalize_acct_label(rx.label))
                for rx in table.rows[idx_r + 1 : idx_r + 12]
            ) or any(
                (rx.is_section_header or not rx.has_any_amount)
                and re.search(r"(?:呈列为|表示为|represented\s+by)[：:]?$", to_simplified(rx.label).strip(), re.IGNORECASE)
                and _label_match_score(
                    query.match_label,
                    re.sub(r"^[（(][a-z][)）]\s*", "", re.sub(r"(?:呈列为|表示为|represented\s+by)[：:]?$", "", to_simplified(rx.label).strip(), flags=re.IGNORECASE)).strip(),
                ) >= 80
                for rx in table.rows[idx_r + 1 :]
            )
            if not has_pl_oci_split:
                for r_nxt in table.rows[idx_r + 1 :]:
                    if r_nxt.is_subtotal or r_nxt.is_total:
                        out = []
                        for c in best_cols:
                            if r_nxt.values.get(c.col_idx) is not None:
                                m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                                out.append((table, r_nxt, c, 114 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus + dt_offset_bonus))
                        if out:
                            if is_merged_prefix:
                                merged_prefix_skip_rows.add(r_start.row_idx)
                            return out
                    if r_nxt.is_section_header:
                        break

    # Score candidate rows by exact/canonical label match first.
    title_score = _label_match_score(query.match_label, table.title, table.subtitle)
    label_hits: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
    has_exact_specific_row = False
    has_strong_semantic_row = False
    for r in table.rows:
        if r.is_section_header or r.row_idx in merged_prefix_skip_rows:
            continue
        if has_stacked_years and query.period.year and r.row_idx in row_year_map:
            if row_year_map[r.row_idx] != query.period.year:
                continue
        lscore = _label_match_score(query.main_row.label, r.label, table.subtitle)
        if lscore >= 70:
            rn = normalize_acct_label(r.label)
            exact_bonus = 0
            if lscore >= 95 and rn not in _GENERIC_TOTAL_LABELS:
                has_exact_specific_row = True
                exact_bonus = 15
            if lscore >= 85 and rn not in _GENERIC_TOTAL_LABELS:
                has_strong_semantic_row = True
            row_adj = 0
            if _NET_PRESENTED_ROW_RE.search(rn) and is_net_deferred_tax_query:
                row_adj += 55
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
                    label_hits.append((table, r, c, lscore + exact_bonus + (5 if r.is_total else 0) + m_bonus + sub_bonus + aux_penalty + period_kind_bonus + dt_offset_bonus + row_adj))

    # Generic IFRS 17 P&L vs OCI '呈列为'/'表示为' / '于合并收入表中确认的金额' section locator.
    if query.main_table.statement_type in {"利润表", "全面收益表"}:
        want_oci = query.main_table.statement_type == "全面收益表"
        sec_matched = False
        pres_hits_pl: list[tuple[LogicalTable, TableRow, TableColumn, int]] = []
        for r in table.rows:
            rn_raw = to_simplified(r.label).strip()
            rn = normalize_acct_label(r.label)
            # Single-line inline presentation row (e.g. "(d) 投资合约负债变动净额在损益中确认的金额").
            if r.has_any_amount and re.search(r"在损益中确认的金额$", rn):
                if not want_oci and len(main_lbl_norm) >= 4 and main_lbl_norm in rn:
                    for c in best_cols:
                        if r.values.get(c.col_idx) is not None:
                            m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                            pres_hits_pl.append((table, r, c, 122 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus))
                    continue
            # Also match bilingual data-merged subsection header (e.g. "(c) 来自再保险合同的净财务收入再保险合同计息").
            if r.has_any_amount and re.match(r"^[（(][a-z][)）]\s*", rn_raw):
                stripped_hdr = re.sub(r"^[（(][a-z][)）]\s*", "", rn_raw)
                if any(
                    syn in compact(stripped_hdr).lower()
                    for syn in ("来自再保险合同的净财务收入", "来自保险合同的净财务", "投资回报")
                ):
                    if any(
                        _label_match_score(query.main_row.label, syn) >= 80
                        for syn in ("来自再保险合同的净财务收入", "来自保险合同的净财务", "投资回报")
                        if syn in compact(stripped_hdr).lower()
                    ):
                        sec_matched = True
            if r.is_section_header or not r.has_any_amount:
                sec_clean = re.sub(r"(?:呈列为|表示为|represented\s+by)[：:]?$", "", rn_raw, flags=re.IGNORECASE).strip()
                sec_clean = re.sub(r"^[（(][a-z][)）]\s*", "", sec_clean)
                sc_s = _label_match_score(query.main_row.label, sec_clean)
                if sc_s >= 80:
                    sec_matched = True
                elif sec_clean and len(sec_clean) >= 3 and re.search(r"投资回报|投资业绩|财务开支|财务收入|财务费用|净财务|金融变动额", sec_clean):
                    sec_matched = False
                continue
            if sec_matched:
                is_pl_row = bool(re.search(r"(?:于合并收入表中确认|在损益中确认)(?:的金额|的投资回报总额)?$", rn))
                is_oci_row = bool(re.search(r"(?:于其他全面收入中确认|在其他综合收益中确认)(?:的金额|的投资回报金额)?$", rn))
                if (not want_oci and is_pl_row) or (want_oci and is_oci_row):
                    for c in best_cols:
                        if r.values.get(c.col_idx) is not None:
                            m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                            pres_hits_pl.append((table, r, c, 118 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus))
                    sec_matched = False
        if pres_hits_pl:
            return pres_hits_pl

    # IFRS 17 finance income/expense grouped '其中：在损益中确认 / 在其他综合收益中确认' block locator.
    if not has_exact_specific_row and re.search(r"承保财务|分出再保险财务|保险合同金融变动额", main_lbl_norm):
        want_reins = _is_reins_text(main_lbl_norm)
        want_oci = query.main_table.statement_type == "全面收益表" or "金融变动额" in main_lbl_norm
        cur_grp = ""
        in_wherein = False
        for r in table.rows:
            rn = normalize_acct_label(r.label)
            if "分出再保险合同金融变动额" in rn:
                cur_grp = "reins"
                in_wherein = False
            elif "保险合同金融变动额" in rn:
                cur_grp = "direct"
                in_wherein = False
            elif re.match(r"^其中[：:]?$", rn):
                in_wherein = True
            elif in_wherein and cur_grp == ("reins" if want_reins else "direct"):
                if (want_oci and "其他综合收益" in rn) or (not want_oci and "损益中确认" in rn):
                    out = []
                    for c in best_cols:
                        if r.values.get(c.col_idx) is not None:
                            m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                            out.append((table, r, c, 106 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus))
                    if out:
                        return out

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
    # prefer the grand total row over detail rows that merely share a suffix (unless a strong specific row matches
    # or the table is a multi-section '(a)/(b)/(c)' note table).
    has_multi_alpha_secs = sum(
        1 for r in table.rows
        if r.is_section_header and re.match(r"^[（(][a-z][)）]\s+", to_simplified(r.label).strip())
    ) >= 2
    if (
        not has_multi_alpha_secs
        and (is_single_item_note or title_score >= 90 or (is_oci_query and "税后净额" in main_lbl_norm))
        and total_rows
        and not has_exact_specific_row
        and not has_strong_semantic_row
    ):
        chosen_r = total_rows[-1]
        out = []
        for c in best_cols:
            if chosen_r.values.get(c.col_idx) is not None:
                m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                out.append((table, chosen_r, c, 92 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus + dt_offset_bonus))
        if out:
            return out

    # For multi-table derivative/asset-liability notes whose table title matches the query closely
    # and the selected column explicitly disambiguates asset vs liability, prefer the table's total row.
    if tbl_splits_asset_liab and (main_wants_asset or main_wants_liab) and total_rows and not has_exact_specific_row:
        chosen_r = total_rows[-1]
        out = []
        for c in best_cols:
            if chosen_r.values.get(c.col_idx) is not None:
                m_bonus = max(0, 20 - _MEASURE_PRIORITY.get(c.measure_role, 6) * 3)
                out.append((table, chosen_r, c, 104 + m_bonus + sub_bonus + aux_penalty + period_kind_bonus))
        if out:
            return out

    if label_hits:
        return label_hits

    # Fallback: for single-item notes (or when subtitle/title matches main row closely), take total row,
    # a single top-level row immediately preceding "Comprising:"/"其中：", or the sole data row.
    if (is_single_item_note or title_score >= 70) and not has_multi_alpha_secs:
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


def _resolve_sign_convention(
    main_label: str,
    main_val: Decimal,
    note_val: Decimal,
    *,
    note_label: str = "",
    statement_type: str = "",
    bs_side: str = "",
) -> tuple[Decimal, str]:
    """Apply explicit universal accounting presentation sign conventions only."""
    simp = to_simplified(main_label)
    n_simp = to_simplified(note_label)
    if main_val < 0 and note_val > 0 and _EXPENSE_LABEL_RE.search(simp):
        return -note_val, "expense_presentation_opposite"
    if (
        statement_type == "现金流量表"
        and main_val < 0
        and note_val > 0
        and re.search(r"利息收入|利息收益|股息收入|投资收益|公允价值变动收益|汇兑收益|处置.*收益|出售.*收益|减值冲回", simp)
    ):
        return -note_val, "indirect_cf_deduction_opposite"
    if (
        statement_type == "现金流量表"
        and main_val > 0
        and note_val < 0
        and re.search(r"亏损|减值|费用|开支|折旧|摊销", simp)
    ):
        return -note_val, "indirect_cf_addback_opposite"
    if main_val > 0 and note_val < 0 and (
        bs_side == "liability"
        or _LIABILITY_OFFSET_RE.search(simp)
        or re.search(r"合同负债|合约负债|contractliabilities", compact(simp), re.IGNORECASE)
    ):
        return -note_val, "liability_offset_opposite"
    if (
        ((re.search(r"抵免.*支出", simp) and re.search(r"支出.*抵免", n_simp))
         or (re.search(r"支出.*抵免", simp) and re.search(r"抵免.*支出", n_simp)))
        and main_val != 0 and note_val != 0 and (main_val > 0) != (note_val > 0)
    ):
        return -note_val, "tax_presentation_opposite"
    if (
        main_val > 0
        and note_val < 0
        and re.match(r"^减[：:]", n_simp)
        and not re.match(r"^减[：:]", simp)
    ):
        return -note_val, "deduct_presentation_opposite"
    if (
        main_val > 0
        and note_val < 0
        and re.search(r"分出再保险财务收益|保险合同金融变动额", simp)
    ):
        return -note_val, "finance_income_presentation_opposite"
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
        composites: list[_L2CompositeTarget] = []
        for tbl in direct_tables:
            candidates.extend(_locate_in_table(tbl, q, is_single_item_note=is_single))
            comp = _collect_ifrs17_single_table_composite(tbl, q)
            if comp is not None:
                composites.append(comp)
        if child_tables:
            need_children = (
                (not candidates and not composites)
                or (candidates and max(sc for _, _, _, sc in candidates) < 75)
                or any(
                    re.search(r"互抵|列示净额|offset", to_simplified(t.title), re.IGNORECASE)
                    or _label_match_score(q.main_row.label, t.title) >= 70
                    for t in child_tables
                )
            )
            if need_children:
                for tbl in child_tables:
                    candidates.extend(_locate_in_table(tbl, q, is_single_item_note=is_single))
                    comp = _collect_ifrs17_single_table_composite(tbl, q)
                    if comp is not None:
                        composites.append(comp)

        if not candidates and not composites:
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

        # Check single-table IFRS 17 GMM+PAA composite target first if it outranks single candidates.
        best_single_score = max((sc for _, _, _, sc in candidates), default=-999)
        if composites and max(cp.score for cp in composites) >= best_single_score:
            best_cp = max(composites, key=lambda cp: cp.score)
            total_raw = Decimal("0")
            total_scaled = Decimal("0")
            ev = [
                EvidenceRef(q.main_row.phys_table_no, q.main_row.phys_row_idx, q.main_col.col_idx, q.main_row.label, q.main_row.raw_cells.get(q.main_col.col_idx, ""), q.main_value, "main"),
            ]
            parts_desc = []
            for t_i, r_i, c_i in zip(best_cp.tables, best_cp.rows, best_cp.cols):
                rv = r_i.values[c_i.col_idx]
                assert rv is not None
                n_unit = c_i.unit or t_i.unit or structure.default_unit
                mult = unit_multiplier(n_unit, main_unit) or Decimal("1")
                total_raw += rv
                total_scaled += rv * mult
                parts_desc.append(f"{t_i.table_id}({rv})")
                ev.append(EvidenceRef(r_i.phys_table_no, r_i.phys_row_idx, c_i.col_idx, f"{t_i.title[:16]}:{r_i.label}", r_i.raw_cells.get(c_i.col_idx, ""), rv, "note"))
            total_scaled, sign_conv = _resolve_sign_convention(q.main_row.label, q.main_value, total_scaled, statement_type=q.main_table.statement_type)
            checks.append(
                build_numeric_check(
                    level=CheckLevel.L2,
                    category="主表附注勾稽",
                    statement_or_note=stmt_label,
                    scope=q.scope,
                    period=q.period.label,
                    title=title,
                    formula=f"主表({q.main_value}) vs 附注{q.canonical_path}[{'+'.join(parts_desc)}]",
                    calculated=q.main_value,
                    disclosed=total_scaled,
                    tolerance=tolerance,
                    currency=main_curr,
                    unit=main_unit,
                    evidence=ev,
                    id_parts=(q.main_row.row_idx, q.main_col.col_idx, q.canonical_path, best_cp.tables[0].table_id, "ifrs17_comp"),
                    metadata={
                        "note_path": q.canonical_path,
                        "raw_ref": q.raw_ref,
                        "note_archetype": best_cp.tables[0].archetype.value,
                        "note_table_id": best_cp.tables[0].table_id,
                        "composite_mode": best_cp.formula_note,
                        "sign_convention": sign_conv,
                    },
                )
            )
            continue

        # Filter to top-tier structural score (NEVER compare numeric equality to pick a candidate!).
        best_score = max(sc for _, _, _, sc in candidates)
        top_cands = [c for c in candidates if c[3] == best_score]

        # Exact two-table IFRS 17 GMM + PAA partition sum (with optional IFRS 17.105A explicit IACF asset row).
        main_lbl_norm = normalize_acct_label(q.main_row.label)
        if len(top_cands) == 2 and _INS_CONTRACT_LINE_RE.match(main_lbl_norm):
            t0, r0, c0, _ = top_cands[0]
            t1, r1, c1, _ = top_cands[1]
            if t0.table_id != t1.table_id:
                m0, m1 = _detect_ifrs17_model_tag(t0), _detect_ifrs17_model_tag(t1)
                if {m0, m1} == {"gmm", "paa"}:
                    v0, v1 = r0.values[c0.col_idx], r1.values[c1.col_idx]
                    assert v0 is not None and v1 is not None
                    mult0 = unit_multiplier(c0.unit or t0.unit or structure.default_unit, main_unit) or Decimal("1")
                    mult1 = unit_multiplier(c1.unit or t1.unit or structure.default_unit, main_unit) or Decimal("1")
                    base_sum = v0 * mult0 + v1 * mult1
                    ev = [
                        EvidenceRef(q.main_row.phys_table_no, q.main_row.phys_row_idx, q.main_col.col_idx, q.main_row.label, q.main_row.raw_cells.get(q.main_col.col_idx, ""), q.main_value, "main"),
                        EvidenceRef(r0.phys_table_no, r0.phys_row_idx, c0.col_idx, f"{t0.title[:16]}:{r0.label}", r0.raw_cells.get(c0.col_idx, ""), v0, "note"),
                        EvidenceRef(r1.phys_table_no, r1.phys_row_idx, c1.col_idx, f"{t1.title[:16]}:{r1.label}", r1.raw_cells.get(c1.col_idx, ""), v1, "note"),
                    ]
                    parts_str = f"{t0.table_id}({v0})+{t1.table_id}({v1})"
                    comp_mode = "IFRS17(GMM+PAA双表合计)"
                    tbl_id_tag = f"{t0.table_id}+{t1.table_id}"
                    # Optional IFRS 17.105A explicit IACF asset adjustment for direct insurance contract assets/liabilities.
                    is_direct_bs = (
                        not _is_reins_text(main_lbl_norm)
                        and q.period.kind == "point"
                        and ("资产" in main_lbl_norm or "负债" in main_lbl_norm)
                    )
                    if is_direct_bs:
                        want_asset = "资产" in main_lbl_norm
                        iacf_row_key = "保险合约资产所列年末结余" if want_asset else "保险合约负债所列年末结余"
                        for tbl_x in tables:
                            iacf_r = next(
                                (rx for rx in tbl_x.rows if normalize_acct_label(rx.label) == iacf_row_key),
                                None,
                            )
                            if iacf_r is None:
                                continue
                            iacf_c = next(
                                (cx for cx in tbl_x.amount_columns if cx.period.year == q.period.year and iacf_r.values.get(cx.col_idx) is not None),
                                None,
                            )
                            if iacf_c is not None:
                                iv = iacf_r.values[iacf_c.col_idx]
                                assert iv is not None
                                mult_i = unit_multiplier(iacf_c.unit or tbl_x.unit or structure.default_unit, main_unit) or Decimal("1")
                                # Direct liability-sign table: Asset = -(gmm + paa) + iacf; Liability = (gmm + paa) - iacf.
                                if want_asset:
                                    base_sum = -base_sum + iv * mult_i
                                else:
                                    base_sum = base_sum - iv * mult_i
                                ev.append(EvidenceRef(iacf_r.phys_table_no, iacf_r.phys_row_idx, iacf_c.col_idx, f"{tbl_x.title[:16]}:{iacf_r.label}", iacf_r.raw_cells.get(iacf_c.col_idx, ""), iv, "note"))
                                parts_str += f"+IACF[{tbl_x.table_id}]({iv})"
                                comp_mode = "IFRS17(GMM+PAA+IACF三表合计)"
                                tbl_id_tag += f"+{tbl_x.table_id}"
                                break
                    sum_scaled, sign_conv = _resolve_sign_convention(
                        q.main_row.label, q.main_value, base_sum,
                        statement_type=q.main_table.statement_type, bs_side=q.bs_side,
                    )
                    checks.append(
                        build_numeric_check(
                            level=CheckLevel.L2,
                            category="主表附注勾稽",
                            statement_or_note=stmt_label,
                            scope=q.scope,
                            period=q.period.label,
                            title=title,
                            formula=f"主表({q.main_value}) vs 附注{q.canonical_path}[{parts_str}]",
                            calculated=q.main_value,
                            disclosed=sum_scaled,
                            tolerance=tolerance,
                            currency=main_curr,
                            unit=main_unit,
                            evidence=ev,
                            id_parts=(q.main_row.row_idx, q.main_col.col_idx, q.canonical_path, tbl_id_tag),
                            metadata={
                                "note_path": q.canonical_path,
                                "raw_ref": q.raw_ref,
                                "note_archetype": t0.archetype.value,
                                "note_table_id": tbl_id_tag,
                                "composite_mode": comp_mode,
                                "sign_convention": sign_conv,
                            },
                        )
                    )
                    continue

        # If multiple parallel tables in the same note agree in value (e.g. Note 9 by market & by collateral),
        # keep all for audit trace and verify equality; if any differs, mark MISMATCH / AMBIGUOUS honestly.
        distinct_scaled: list[tuple[LogicalTable, TableRow, TableColumn, Decimal, Decimal, Decimal, Decimal, str]] = []
        for tbl, r, col, _sc in top_cands:
            raw_nv = r.values[col.col_idx]
            assert raw_nv is not None
            n_unit = col.unit or tbl.unit or structure.default_unit
            eff_tol = tolerance
            # EPS unit alignment (e.g. main table in 美元/港元 vs note row explicitly labeled （美仙）/（港仙）/（分）).
            if q.main_eps_unit and re.search(r"[（(](?:美仙|港仙|仙|分)[)）]", to_simplified(r.label)):
                mult = unit_multiplier("仙", q.main_eps_unit) or Decimal("0.01")
                eff_tol = Decimal("0.01")
            elif q.main_eps_unit and re.search(r"[（(](?:美元|港元|港币|元)[)）]", to_simplified(r.label)):
                mult = Decimal("1")
                eff_tol = Decimal("0.01")
            else:
                mult = unit_multiplier(n_unit, main_unit) or Decimal("1")
            scaled_nv, sign_conv = _resolve_sign_convention(
                q.main_row.label, q.main_value, raw_nv * mult,
                note_label=r.label, statement_type=q.main_table.statement_type, bs_side=q.bs_side,
            )
            distinct_scaled.append((tbl, r, col, raw_nv, scaled_nv, mult, eff_tol, sign_conv))

        unique_vals = {x[4] for x in distinct_scaled}
        unique_tbls = {x[0].table_id for x in distinct_scaled}

        if len(unique_vals) == 1 or (is_single and len(unique_tbls) == len(distinct_scaled)):
            # Pick the one with smallest abs discrepancy? NO! For parallel breakdown tables of a single-item note,
            # report MISMATCH if any parallel table disagrees with main!
            chosen = distinct_scaled[0]
            if len(unique_vals) > 1:
                for cand in distinct_scaled:
                    if abs(q.main_value - cand[4]) > cand[6]:
                        chosen = cand
                        break
            tbl, r, col, raw_nv, scaled_nv, mult, eff_tol, sign_conv = chosen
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
                    tolerance=eff_tol,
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
                            for t, r, c, rv, _, _, _, _ in distinct_scaled[:8]
                        ],
                    },
                )
            )
    return checks
