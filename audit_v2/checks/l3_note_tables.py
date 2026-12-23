"""Phase 3: Deterministic L3 note-table internal audit check engine.

Strictly structural & accounting-identity driven — ZERO numeric-closure guessing:
1. Vertical subtotal / total checks (memo rows excluded, dashes = 0, block-scoped)
2. Horizontal total / subtotal column checks (group-scoped for multi-level headers)
3. T2 Rollforward checks (opening + movements == closing, and NBV == Cost ± Dep ± Imp)
4. T4 Measure-column checks (gross ± provision == net)
"""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

from audit_v2.models.checks import AuditCheck, CheckLevel, EvidenceRef
from audit_v2.models.structure import (
    ColumnRole,
    DocumentStructure,
    LogicalTable,
    TableArchetype,
    TableColumn,
    TableRow,
)
from audit_v2.structure.text_utils import compact, to_simplified

from .common import (
    build_numeric_check,
    format_col_period,
    format_sum_formula,
    normalize_acct_label,
    row_ev,
)

_OPENING_RE = re.compile(r"^(?:年初|期初|于?财政年初)(?:余额|结余)?$|^(?:at|asat|于)?(?:20\d{2}年)?1月1日(?:之|的)?(?:结余|余额)?$|^(?:at|asat)?1january|^opening", re.IGNORECASE)
_CLOSING_RE = re.compile(r"^(?:年末|期末|于?财政年末)(?:余额|结余)?$|^(?:at|asat|于)?(?:20\d{2}年)?12月31日(?:之|的)?(?:结余|余额)?$|^(?:at|asat)?31december|^closing", re.IGNORECASE)
_NON_ADDITIVE_TOTAL_RE = re.compile(
    r"平均|均值|加权|每股|比例|占比|%|"
    r"(?:利率|汇率|税率|贴现率|折现率|毛利率|净利率|赔付率|费用率|综合成本率|退保率|折旧率|摊销率|收益率|资本化率|残值率|比率)(?:$|[（(])",
    re.IGNORECASE,
)
_COST_BLOCK_RE = re.compile(r"原值|原价|账面原值|成本|cost", re.IGNORECASE)
_DEP_BLOCK_RE = re.compile(r"(?:累计)?(?:折旧|摊销)(?:[╱/、及与和]减值(?:准备)?)?|depreciation|amorti[sz]ation", re.IGNORECASE)
_IMP_BLOCK_RE = re.compile(r"减值准备|信用损失准备|impairment|allowance", re.IGNORECASE)
_NBV_BLOCK_RE = re.compile(r"账面价值|账面净值|^净额$|^净值$|carrying\s+amount|net\s+book\s+value", re.IGNORECASE)
_CARRYING_ROW_RE = re.compile(r"^(?:账面价值|账面净值|净值|netbookvalue|carryingamount)", re.IGNORECASE)


def _table_label(table: LogicalTable) -> str:
    if table.note_path:
        return f"附注 {table.note_path} ({table.table_id})"
    return f"附注 ({table.table_id})"


def _check_vertical_totals(table: LogicalTable, tolerance: Decimal) -> list[AuditCheck]:
    checks: list[AuditCheck] = []
    # Skip facing-spread right-hand continuation pages where every amount row is unlabeled.
    if all(r.raw_label == "" for r in table.rows if not r.is_section_header and r.has_any_amount):
        return checks
    is_rf = table.archetype == TableArchetype.T2_ROLLFORWARD
    # Detect whether the table uses signed-negative expense presentation (so "减：" recoveries stay +1).
    has_neg_amounts = any(
        (v is not None and v < 0)
        for r in table.rows
        for v in r.values.values()
    )
    use_algebraic_sign = table.is_signed_expense_presentation or has_neg_amounts
    # Check CAS 25 earned-premium upstream rows so revenue total never double-counts them.
    has_earned_prem = any(normalize_acct_label(r.label) == "已赚保费" for r in table.rows)
    earned_prem_children = {"保险业务收入", "分出保费", "提取未到期责任准备金"}

    # Detect parent-row + >= 2 consecutive dash-prefixed child breakdown rows (e.g. "保险服务开支" -> "－并非按...").
    _dash_child_re = re.compile(r"^[-–—－]\s*\S")
    non_hdr_rows = [r for r in table.rows if not r.is_section_header and r.has_any_amount]
    all_dash_prefixed = bool(non_hdr_rows) and all(_dash_child_re.match(r.label.strip()) for r in non_hdr_rows)
    dash_child_parent: dict[int, TableRow] = {}
    dash_parent_children: dict[int, list[TableRow]] = defaultdict(list)
    if not all_dash_prefixed:
        ri_d = 0
        while ri_d < len(table.rows):
            pr = table.rows[ri_d]
            if (
                not pr.is_section_header
                and pr.has_any_amount
                and pr.raw_label.strip()
                and not _dash_child_re.match(pr.label.strip())
                and not pr.is_total
            ):
                children: list[TableRow] = []
                rj = ri_d + 1
                while rj < len(table.rows):
                    cr = table.rows[rj]
                    if cr.is_section_header:
                        break
                    if cr.has_any_amount and _dash_child_re.match(cr.label.strip()):
                        children.append(cr)
                        rj += 1
                    else:
                        break
                if len(children) >= 2:
                    dash_parent_children[pr.row_idx] = children
                    for cr in children:
                        dash_child_parent[cr.row_idx] = pr
                    ri_d = rj
                    continue
            ri_d += 1

    _MAJOR_SECTION_RESET_RE = re.compile(
        r"^(?:原值|原价|累计折旧|累计摊销|减值准备|账面价值|账面净值|"
        r"保险服务收入|保险服务费用|保险服务开支|分出保费|摊回保险服务|现金流量|相关综合收益|"
        r"合并收入表及合并全面收入表变动|综合收益变动|资产|负债|权益|收入|支出|利润|"
        r"表示为|呈列为|附注|注[：:]?|"
        r"assets|liabilities|equity|income\s+statement|comprehensive\s+income|"
        r"operating\s+activities|investing\s+activities|financing\s+activities|"
        r"cash\s+flows?|insurance\s+revenue|insurance\s+service\s+expenses|"
        r"segment\s+assets|segment\s+liabilities|statement\s+of|represented\s+by)",
        re.IGNORECASE,
    )
    _SUB_RESET_RE = re.compile(
        r"^(?:原值|原价|累计折旧|累计摊销|减值准备|账面价值|账面净值|"
        r"现金流量|按币种|外币|表示为|呈列为|assets|liabilities|equity|cash\s+flows?)",
        re.IGNORECASE,
    )
    _BALANCE_EDGE_RE = re.compile(
        r"^(?:年初|期初|年末|期末|于?财政年初|于?财政年末)|(?:年初|期初|年末|期末)(?:余额|结余|的|账面|$)|"
        r"^(?:opening|closing)|at1january|at31december|asat1january|asat31december|"
        r"^于?(?:20\d{2}年)?(?:1月1日|12月31日)(?:$|的|之)",
        re.IGNORECASE,
    )
    _INV_COMP_RE = re.compile(r"^(?:投资成分|investmentcomponents?)$", re.IGNORECASE)
    _CURRENCY_BREAKDOWN_RE = re.compile(r"^(?:人民币|美元|港币|欧元|日元|英镑|其他外币|其他币种)$")
    _BY_DIM_SEC_RE = re.compile(r"^按.+")
    _BY_DIM_SUB_RE = re.compile(r"^小计[（(]按.+[）)]$")

    for col in table.amount_columns:
        cidx = col.col_idx
        if col.measure_role in {"original_currency", "share_count"}:
            continue
        detail_buf: list[tuple[TableRow, int]] = []
        sub_buf: list[tuple[TableRow, int]] = []
        last_block = ""
        has_seen_non_curr_sub = False
        pending_is_currency_block = False
        saw_by_dim_hdr = False
        last_gross_row: TableRow | None = None
        last_isres_row: TableRow | None = None
        last_nir_row: TableRow | None = None

        # Emit dash-child breakdown checks once per parent row.
        for p_idx, children in dash_parent_children.items():
            p_row = next((r for r in table.rows if r.row_idx == p_idx), None)
            if p_row is None or p_row.values.get(cidx) is None:
                continue
            c_terms = [(cr, cr.values[cidx], 1) for cr in children if cr.values.get(cidx) is not None]
            if len(c_terms) >= 2:
                calc_d = sum((v for _, v, _ in c_terms), Decimal("0"))
                ev_d = [row_ev(cr, cidx, "component") for cr, _, _ in c_terms] + [row_ev(p_row, cidx, "total")]
                checks.append(build_numeric_check(
                    level=CheckLevel.L3,
                    category="附注纵向小计",
                    statement_or_note=_table_label(table),
                    scope=col.scope if col.scope != "unknown" else table.scope,
                    period=format_col_period(col),
                    title=f"{table.title[:20]} · {p_row.label}",
                    formula=format_sum_formula([(cr.label, v, s) for cr, v, s in c_terms]),
                    calculated=calc_d,
                    disclosed=p_row.values[cidx],
                    tolerance=tolerance,
                    currency=col.currency or table.currency,
                    unit=col.unit or table.unit,
                    evidence=ev_d,
                    id_parts=(table.table_id, cidx, p_row.row_idx, "v_dash"),
                ))

        for row in table.rows:
            if row.block_name != last_block and row.block_name:
                detail_buf.clear()
                sub_buf.clear()
                last_block = row.block_name
                has_seen_non_curr_sub = False
                pending_is_currency_block = False
                saw_by_dim_hdr = False
                last_gross_row = None
            if row.is_section_header:
                simp_h = to_simplified(row.label).strip()
                if _BY_DIM_SEC_RE.match(simp_h):
                    saw_by_dim_hdr = True
                if _MAJOR_SECTION_RESET_RE.search(simp_h):
                    detail_buf.clear()
                    last_gross_row = None
                if _SUB_RESET_RE.search(simp_h):
                    sub_buf.clear()
                continue
            val = row.values.get(cidx)
            if val is None:
                continue
            if row.is_memo:
                continue
            if row.row_idx in dash_child_parent:
                continue
            norm_lbl = normalize_acct_label(row.label)
            if _BALANCE_EDGE_RE.search(norm_lbl):
                # Reset buffers at every opening/closing snapshot row (critical for IFRS 17 multi-panel tables).
                detail_buf.clear()
                sub_buf.clear()
                has_seen_non_curr_sub = False
                pending_is_currency_block = False
                saw_by_dim_hdr = False
                last_gross_row = None
                last_isres_row = None
                last_nir_row = None
                continue
            if _NON_ADDITIVE_TOTAL_RE.search(row.label):
                continue

            # Reset buffer at IFRS 17 intermediate rollforward banner rows (e.g. '合并收入表及合并全面收入表变动总额现金流量').
            if re.search(r"合并收入表及合并全面收入表变动总额|全面收入表变动总额", norm_lbl):
                detail_buf.clear()
                sub_buf.clear()
                last_isres_row = None
                last_nir_row = None
                continue

            # Track IFRS 17 credit-loss reconciliation: 账面值总额 + 亏损拨备 == 摊销成本/账面净值.
            if norm_lbl in {"账面值总额", "账面余额", "grosscarryingamount"}:
                last_gross_row = row
            if (
                last_gross_row is not None
                and norm_lbl in {"摊销成本", "账面净值", "账面价值", "amortisedcost", "amortizedcost", "carryingamount"}
                and len(detail_buf) == 1
                and re.search(r"亏损拨备|减值准备|信用损失准备|lossallowance|impairment", normalize_acct_label(detail_buf[0][0].label))
                and last_gross_row.values.get(cidx) is not None
            ):
                gv = last_gross_row.values[cidx]
                pv = detail_buf[0][0].values[cidx]
                if pv is not None:
                    p_sign = 1 if (use_algebraic_sign or pv <= 0) else -1
                    calc_ac = gv + pv * p_sign
                    terms_ac = [(last_gross_row.label, gv, 1), (detail_buf[0][0].label, pv, p_sign)]
                    ev_ac = [row_ev(last_gross_row, cidx, "component"), row_ev(detail_buf[0][0], cidx, "component"), row_ev(row, cidx, "total")]
                    checks.append(build_numeric_check(
                        level=CheckLevel.L3,
                        category="附注纵向小计",
                        statement_or_note=_table_label(table),
                        scope=col.scope if col.scope != "unknown" else table.scope,
                        period=format_col_period(col),
                        title=f"{table.title[:20]} · {row.label}",
                        formula=format_sum_formula(terms_ac),
                        calculated=calc_ac,
                        disclosed=val,
                        tolerance=tolerance,
                        currency=col.currency or table.currency,
                        unit=col.unit or table.unit,
                        evidence=ev_ac,
                        id_parts=(table.table_id, cidx, row.row_idx, "v_gross_prov"),
                    ))
                    detail_buf.clear()
                    sub_buf.clear()
                    last_gross_row = None
                    continue

            # Skip trailing leaked header year rows (e.g. unlabeled row containing only 2025, 2024).
            if row.raw_label == "" and row.values:
                non_null_vals = [v for v in row.values.values() if v is not None]
                if non_null_vals and all(v == int(v) and 1990 <= int(v) <= 2099 for v in non_null_vals):
                    continue
            # Track IFRS 17 cascade rows: "保险服务业绩", "投资回报", "净投资业绩"/"投资业绩净额".
            if norm_lbl in {"保险服务业绩", "insuranceserviceresult"}:
                filtered_det = [
                    x for x in detail_buf
                    if not re.search(r"年化新保费|总加权保费", to_simplified(x[0].label))
                ]
                has_inv_comp = any(_INV_COMP_RE.search(normalize_acct_label(x[0].label)) for x in filtered_det)
                cascade_comps = [] if has_inv_comp else (sub_buf if len(sub_buf) >= 2 else (filtered_det if len(filtered_det) >= 2 else []))
                if cascade_comps:
                    calc = sum((r.values[cidx] * s for r, s in cascade_comps if r.values.get(cidx) is not None), Decimal("0"))
                    terms = [(r.label, r.values[cidx], s) for r, s in cascade_comps if r.values.get(cidx) is not None]
                    ev = [row_ev(r, cidx, "component") for r, _ in cascade_comps] + [row_ev(row, cidx, "total")]
                    checks.append(build_numeric_check(
                        level=CheckLevel.L3,
                        category="附注纵向小计",
                        statement_or_note=_table_label(table),
                        scope=col.scope if col.scope != "unknown" else table.scope,
                        period=format_col_period(col),
                        title=f"{table.title[:20]} · {row.label}",
                        formula=format_sum_formula(terms),
                        calculated=calc,
                        disclosed=val,
                        tolerance=tolerance,
                        currency=col.currency or table.currency,
                        unit=col.unit or table.unit,
                        evidence=ev,
                        id_parts=(table.table_id, cidx, row.row_idx, "v_isres"),
                    ))
                last_isres_row = row
                detail_buf.clear()
                sub_buf.clear()
                continue

            if norm_lbl == "投资回报":
                # If 投资回报 has dash-prefixed children (already checked via v_dash), treat it as a single term.
                if row.row_idx not in dash_parent_children and len(detail_buf) >= 2:
                    calc = sum((r.values[cidx] * s for r, s in detail_buf if r.values.get(cidx) is not None), Decimal("0"))
                    terms = [(r.label, r.values[cidx], s) for r, s in detail_buf if r.values.get(cidx) is not None]
                    ev = [row_ev(r, cidx, "component") for r, _ in detail_buf] + [row_ev(row, cidx, "total")]
                    checks.append(build_numeric_check(
                        level=CheckLevel.L3,
                        category="附注纵向小计",
                        statement_or_note=_table_label(table),
                        scope=col.scope if col.scope != "unknown" else table.scope,
                        period=format_col_period(col),
                        title=f"{table.title[:20]} · {row.label}",
                        formula=format_sum_formula(terms),
                        calculated=calc,
                        disclosed=val,
                        tolerance=tolerance,
                        currency=col.currency or table.currency,
                        unit=col.unit or table.unit,
                        evidence=ev,
                        id_parts=(table.table_id, cidx, row.row_idx, "v_inv_casc"),
                    ))
                detail_buf = [(row, 1)]
                sub_buf.clear()
                continue

            if norm_lbl in {"净投资业绩", "投资业绩净额", "netinvestmentresult"}:
                if len(detail_buf) >= 2:
                    calc = sum((r.values[cidx] * s for r, s in detail_buf if r.values.get(cidx) is not None), Decimal("0"))
                    terms = [(r.label, r.values[cidx], s) for r, s in detail_buf if r.values.get(cidx) is not None]
                    ev = [row_ev(r, cidx, "component") for r, _ in detail_buf] + [row_ev(row, cidx, "total")]
                    checks.append(build_numeric_check(
                        level=CheckLevel.L3,
                        category="附注纵向小计",
                        statement_or_note=_table_label(table),
                        scope=col.scope if col.scope != "unknown" else table.scope,
                        period=format_col_period(col),
                        title=f"{table.title[:20]} · {row.label}",
                        formula=format_sum_formula(terms),
                        calculated=calc,
                        disclosed=val,
                        tolerance=tolerance,
                        currency=col.currency or table.currency,
                        unit=col.unit or table.unit,
                        evidence=ev,
                        id_parts=(table.table_id, cidx, row.row_idx, "v_inv_casc"),
                    ))
                last_nir_row = row
                detail_buf.clear()
                sub_buf.clear()
                continue

            if row.is_subtotal:
                if len(detail_buf) >= 2:
                    calc = sum((r.values[cidx] * s for r, s in detail_buf if r.values.get(cidx) is not None), Decimal("0"))
                    terms = [(r.label, r.values[cidx], s) for r, s in detail_buf if r.values.get(cidx) is not None]
                    ev = [row_ev(r, cidx, "component") for r, _ in detail_buf] + [row_ev(row, cidx, "total")]
                    checks.append(build_numeric_check(
                        level=CheckLevel.L3,
                        category="附注纵向小计",
                        statement_or_note=_table_label(table),
                        scope=col.scope if col.scope != "unknown" else table.scope,
                        period=format_col_period(col),
                        title=f"{table.title[:20]} · {row.label}",
                        formula=format_sum_formula(terms),
                        calculated=calc,
                        disclosed=val,
                        tolerance=tolerance,
                        currency=col.currency or table.currency,
                        unit=col.unit or table.unit,
                        evidence=ev,
                        id_parts=(table.table_id, cidx, row.row_idx, "v_sub"),
                    ))
                if (
                    saw_by_dim_hdr
                    and sub_buf
                    and _BY_DIM_SUB_RE.match(compact(to_simplified(row.label)))
                    and _BY_DIM_SUB_RE.match(compact(to_simplified(sub_buf[-1][0].label)))
                ):
                    sub_buf[-1] = (row, 1)
                elif len(detail_buf) >= 1:
                    sub_buf.append((row, 1))
                has_seen_non_curr_sub = True
                saw_by_dim_hdr = False
                detail_buf.clear()
                continue

            if row.is_total:
                # If a table starts with an opening balance row (e.g. 年初余额) and ends with an unlabelled total (closing balance),
                # skip it here since it represents a rollforward equation (opening + movements = closing), not a vertical detail sum.
                first_data = next((r for r in table.rows if not r.is_section_header and r.has_any_amount), None)
                if (
                    first_data is not None
                    and _OPENING_RE.search(normalize_acct_label(first_data.label))
                    and row.row_idx == max(r.row_idx for r in table.rows if r.has_any_amount)
                ):
                    detail_buf.clear()
                    sub_buf.clear()
                    continue
                if pending_is_currency_block and len(detail_buf) >= 2:
                    comps = detail_buf
                elif (
                    norm_lbl in {"除税前溢利", "税前溢利", "profitbeforetax", "profitbeforetaxation"}
                    and last_isres_row is not None
                    and last_nir_row is not None
                    and last_isres_row.values.get(cidx) is not None
                    and last_nir_row.values.get(cidx) is not None
                ):
                    comps = [(last_isres_row, 1), (last_nir_row, 1)] + detail_buf
                elif (
                    norm_lbl in {"综合收益变动合计", "全面收益变动合计", "totalchangesincomprehensiveincome"}
                    and last_isres_row is not None
                    and last_isres_row.values.get(cidx) is not None
                ):
                    comps = [(last_isres_row, 1)] + detail_buf
                elif sub_buf and detail_buf:
                    comps = sub_buf + detail_buf
                elif sub_buf:
                    comps = sub_buf
                else:
                    comps = detail_buf
                if len(comps) >= 2 and not (row.raw_label == "" and all(r.raw_label == "" for r, _ in comps)):
                    if re.search(r"现金流量合计|totalcashflows", norm_lbl, re.IGNORECASE):
                        comps = [(r, s) for r, s in comps if not _INV_COMP_RE.search(normalize_acct_label(r.label))]
                    if len(comps) >= 2:
                        calc = sum((r.values[cidx] * s for r, s in comps if r.values.get(cidx) is not None), Decimal("0"))
                        terms = [(r.label, r.values[cidx], s) for r, s in comps if r.values.get(cidx) is not None]
                        ev = [row_ev(r, cidx, "component") for r, _ in comps] + [row_ev(row, cidx, "total")]
                        checks.append(build_numeric_check(
                            level=CheckLevel.L3,
                            category="附注纵向合计",
                            statement_or_note=_table_label(table),
                            scope=col.scope if col.scope != "unknown" else table.scope,
                            period=format_col_period(col),
                            title=f"{table.title[:20]} · {row.label}",
                            formula=format_sum_formula(terms),
                            calculated=calc,
                            disclosed=val,
                            tolerance=tolerance,
                            currency=col.currency or table.currency,
                            unit=col.unit or table.unit,
                            evidence=ev,
                            id_parts=(table.table_id, cidx, row.row_idx, "v_tot"),
                        ))
                detail_buf.clear()
                sub_buf.clear()
                has_seen_non_curr_sub = False
                pending_is_currency_block = False
                last_isres_row = None
                last_nir_row = None
                continue

            # Reset buffer before a parallel currency breakdown block (e.g. Note 8 货币资金).
            if has_seen_non_curr_sub and not pending_is_currency_block and _CURRENCY_BREAKDOWN_RE.fullmatch(norm_lbl):
                detail_buf.clear()
                pending_is_currency_block = True

            # Skip upstream CAS 25 earned-premium components when 已赚保费 is present in the same table.
            if has_earned_prem and norm_lbl in earned_prem_children:
                continue

            # Under IFRS 17 initial recognition tables, "未来现金流出现值的估计" is preceded by its
            # components ("保险获取现金流量", "其他") without a section header; treat it as replacing those children.
            if norm_lbl == "未来现金流出现值的估计" and detail_buf:
                while detail_buf and normalize_acct_label(detail_buf[-1][0].label) in {"保险获取现金流量", "其他"}:
                    detail_buf.pop()

            # Regular additive detail row.
            eff_sign = 1 if use_algebraic_sign else (-1 if (row.sign_hint < 0 and val > 0) else 1)
            detail_buf.append((row, eff_sign))
    return checks


def _check_horizontal_totals(table: LogicalTable, tolerance: Decimal) -> list[AuditCheck]:
    checks: list[AuditCheck] = []
    amt_cols = table.amount_columns
    total_cols = [c for c in amt_cols if c.is_total_col or c.is_subtotal_col]
    if not total_cols or len(amt_cols) < 3:
        return checks

    # Group by header parent prefix (group_key).
    by_group: dict[tuple[str, ...], list[TableColumn]] = defaultdict(list)
    for c in amt_cols:
        by_group[c.group_key].append(c)

    # Fold stray single-column or single-year banner group back into the flat root group ()
    # when the root group already contains a total column (common in single-year segment tables).
    if () in by_group and any(c.is_total_col for c in by_group[()]):
        yr_gks = [gk for gk in by_group if len(gk) == 1 and re.search(r"20\d{2}", gk[0])]
        fold_keys: list[tuple[str, ...]] = []
        for gk, gcols in by_group.items():
            if len(gk) == 1 and len(gcols) == 1 and not gcols[0].is_total_col and not gcols[0].is_subtotal_col and re.match(r"^20\d{2}年度?$", gk[0].replace(" ", "")):
                fold_keys.append(gk)
            elif len(yr_gks) == 1 and gk == yr_gks[0] and not any(c.is_total_col or c.is_subtotal_col for c in gcols):
                fold_keys.append(gk)
        for gk in fold_keys:
            by_group[()].extend(by_group.pop(gk))
        by_group[()].sort(key=lambda c: c.col_idx)

    # Track direct child-group subtotal columns so a grand total sums direct leaves + child subtotals (never double-counting).
    subtotal_col_by_group: dict[tuple[str, ...], list[TableColumn]] = {
        gk: [c for c in gcols if c.is_subtotal_col]
        for gk, gcols in by_group.items()
        if any(c.is_subtotal_col for c in gcols)
    }

    all_unlabeled = bool(table.rows) and all(
        not r.raw_label.strip() and not r.label.strip()
        for r in table.rows
        if not r.is_section_header and r.has_any_amount
    )
    _fcf_hdr_re = re.compile(r"现值.*估计|风险\s*调整|present\s*value|risk\s*adjustment", re.IGNORECASE)
    _csm_trans_re = re.compile(
        r"公允价值法|公平值法|追溯.*法|其他.*合[同约]|fair\s*value\s*approach|retrospective|other.*contracts",
        re.IGNORECASE,
    )

    for gkey, gcols in by_group.items():
        gtotals = [c for c in gcols if c.is_total_col or c.is_subtotal_col]
        if not gtotals:
            continue
        for tcol in gtotals:
            comp_cols: list[TableColumn] = []
            if tcol.is_subtotal_col:
                prev_subs = [c for c in amt_cols if c.col_idx < tcol.col_idx and c.is_subtotal_col]
                # On an unlabeled facing-spread right-hand page, the FIRST subtotal column sums
                # columns from both left-hand and right-hand pages and cannot be checked alone.
                if all_unlabeled and not prev_subs:
                    continue
                if prev_subs and gkey == ():
                    comp_cols = [
                        c for c in amt_cols
                        if prev_subs[-1].col_idx < c.col_idx < tcol.col_idx
                        and not c.is_total_col
                        and not c.is_subtotal_col
                        and c.measure_role not in {"original_currency", "share_count"}
                    ]
                    sibs = comp_cols
                else:
                    sibs = [
                        c for c in gcols
                        if c.col_idx != tcol.col_idx
                        and not c.is_total_col
                        and not c.is_subtotal_col
                        and c.measure_role != "original_currency"
                    ]
            else:
                same_grp_subs = [c for c in gcols if c.col_idx < tcol.col_idx and c.is_subtotal_col]
                direct_sibs = [
                    c for c in gcols
                    if c.col_idx != tcol.col_idx
                    and not c.is_total_col
                    and not c.is_subtotal_col
                    and c.measure_role != "original_currency"
                ]
                if len(same_grp_subs) >= 2:
                    # Multi-subtotal grand total (e.g. facing-spread GMM Subtotal + PAA Subtotal = Total).
                    sibs = sorted(
                        same_grp_subs + [c for c in direct_sibs if same_grp_subs[-1].col_idx < c.col_idx < tcol.col_idx],
                        key=lambda c: c.col_idx,
                    )
                else:
                    # Grand total column: take direct non-total siblings in same group + immediate child-group subtotals.
                    child_comps: list[TableColumn] = []
                    for cgk, ccols in by_group.items():
                        if len(cgk) == len(gkey) + 1 and cgk[: len(gkey)] == gkey:
                            if cgk in subtotal_col_by_group:
                                child_subs = subtotal_col_by_group[cgk]
                                max_sub_idx = max(s.col_idx for s in child_subs)
                                child_comps.extend(child_subs)
                                # Include sibling columns sitting AFTER the child subtotal inside the same parent group
                                # (e.g. Perpetual subordinated capital securities after Ordinary shareholders sub-total).
                                child_comps.extend(
                                    c for c in ccols
                                    if c.col_idx > max_sub_idx
                                    and not c.is_total_col
                                    and not c.is_subtotal_col
                                    and c.measure_role != "original_currency"
                                )
                            elif not any(c.is_total_col for c in ccols) and not re.search(r"20\d{2}", cgk[-1]):
                                child_comps.extend(
                                    c for c in ccols
                                    if not c.is_total_col and not c.is_subtotal_col and c.measure_role != "original_currency"
                                )
                    # Keep only columns strictly to the left of tcol if possible.
                    sibs = sorted(direct_sibs + child_comps, key=lambda c: c.col_idx)

            if not comp_cols:
                left_sibs = [c for c in sibs if c.col_idx < tcol.col_idx]
                comp_cols = left_sibs if len(left_sibs) >= 2 else sibs
                # IFRS 17 CSM transition-method subtotal column inside flat root group ():
                # [PVFCF, RA, FairValue, ModRetro, Other, Subtotal, Total] -> Subtotal = trailing CSM cols only.
                if (
                    tcol.is_subtotal_col
                    and gkey == ()
                    and any(c.is_total_col and c.col_idx > tcol.col_idx for c in gcols)
                    and len(left_sibs) >= 4
                ):
                    tail_csm: list[TableColumn] = []
                    for lc in reversed(left_sibs):
                        if _csm_trans_re.search(to_simplified(" ".join(lc.header_path))):
                            tail_csm.append(lc)
                        else:
                            break
                    tail_csm.reverse()
                    leading = left_sibs[: len(left_sibs) - len(tail_csm)]
                    if (
                        len(tail_csm) >= 2
                        and leading
                        and all(_fcf_hdr_re.search(to_simplified(" ".join(lc.header_path))) for lc in leading)
                    ):
                        comp_cols = tail_csm
            # When a bilingual wrapped banner splits a single-period table's column group keys in half
            # (e.g. English half vs Chinese half), gather all non-total/non-subtotal columns left of tcol.
            if (
                tcol.is_total_col
                and len(gkey) >= 1
                and () not in by_group
                and not any(re.search(r"20\d{2}", gk) for gk in gkey)
                and not any(c.is_subtotal_col for c in amt_cols if c.col_idx < tcol.col_idx)
                and len(by_group) >= 2
                and not any(
                    any(re.search(r"20\d{2}", gk) for gk in ogk)
                    for ogk in by_group if ogk != gkey
                )
            ):
                all_left = [
                    c for c in amt_cols
                    if c.col_idx < tcol.col_idx
                    and not c.is_total_col
                    and not c.is_subtotal_col
                    and c.measure_role not in {"original_currency", "share_count"}
                ]
                all_leaves = [compact(to_simplified(c.leaf_header)).lower() for c in all_left if c.leaf_header.strip()]
                if len(all_left) > len(comp_cols) and len(all_leaves) == len(set(all_leaves)):
                    comp_cols = all_left
            if len(comp_cols) < 2:
                continue
            # Guard against multi-period tables whose column groups collapsed with duplicate leaf labels
            # (e.g. two '非亏损合同' + two '亏损合同' across 2025 and 2024).
            leaf_names = [compact(to_simplified(c.leaf_header)).lower() for c in comp_cols if c.leaf_header.strip()]
            if len(leaf_names) != len(set(leaf_names)) and not all(c.is_subtotal_col for c in comp_cols):
                continue
            for row in table.rows:
                if row.is_section_header or _NON_ADDITIVE_TOTAL_RE.search(row.label):
                    continue
                tval = row.values.get(tcol.col_idx)
                if tval is None:
                    continue
                vals = [(c, row.values.get(c.col_idx)) for c in comp_cols if row.values.get(c.col_idx) is not None]
                if len(vals) < 2:
                    continue
                calc = sum((v for _, v in vals), Decimal("0"))
                ev = [
                    EvidenceRef(row.phys_table_no, row.phys_row_idx, c.col_idx, c.leaf_header, row.raw_cells.get(c.col_idx, ""), v, "component")
                    for c, v in vals
                ]
                ev.append(row_ev(row, tcol.col_idx, "total"))
                checks.append(build_numeric_check(
                    level=CheckLevel.L3,
                    category="附注横向合计",
                    statement_or_note=_table_label(table),
                    scope=tcol.scope if tcol.scope != "unknown" else table.scope,
                    period=format_col_period(tcol),
                    title=f"{table.title[:16]} · {row.label[:18]}(横向)",
                    formula=format_sum_formula([(c.leaf_header or f"c{c.col_idx}", v, 1) for c, v in vals]),
                    calculated=calc,
                    disclosed=tval,
                    tolerance=tolerance,
                    currency=tcol.currency or table.currency,
                    unit=tcol.unit or table.unit,
                    evidence=ev,
                    id_parts=(table.table_id, row.row_idx, tcol.col_idx, "h_tot"),
                ))
    return checks


def _extract_edge_year(label: str) -> str:
    m = re.search(r"(20\d{2})", label or "")
    return m.group(1) if m else "latest"


def _check_rollforward(table: LogicalTable, tolerance: Decimal) -> list[AuditCheck]:
    checks: list[AuditCheck] = []
    if table.archetype != TableArchetype.T2_ROLLFORWARD:
        return checks

    # Partition rows by block_name (e.g. 原值 / 累计折旧 / 减值准备 / 账面价值),
    # also honoring unlabelled heading rows (e.g. "Accumulated depreciation and impairment").
    blocks: dict[str, list[TableRow]] = defaultdict(list)
    cur_block = ""
    for row in table.rows:
        simp = to_simplified(row.label).strip()
        is_block_hdr = (
            not row.has_any_amount
            and 0 < len(simp) <= 50
            and (
                bool(re.fullmatch(r"(?:原值|原价|账面原值|成本|累计折旧|累计摊销|减值准备|信用损失准备|账面价值|账面净值|累计折旧及减值(?:准备)?|累计摊销及减值(?:准备)?|(?:累计)?(?:折旧|摊销)[╱/、及与和]减值(?:准备)?)[：:]?", simp))
                or bool(re.fullmatch(r"(?:cost|accumulated\s+(?:depreciation|amorti[sz]ation)(?:\s+and\s+impairment)?|impairment(?:\s+allowance|\s+provision|\s+losses)?|net\s+book\s+value|carrying\s+amount)[:：]?", simp, re.IGNORECASE))
            )
        )
        if is_block_hdr:
            cur_block = simp.rstrip("：:").strip()
            continue
        bname = row.block_name or cur_block or "__main__"
        if row.block_name and not cur_block:
            cur_block = row.block_name
        elif row.block_name and row.block_name != cur_block:
            # Keep detected unlabelled block heading active if row.block_name stayed stuck on prior block.
            if (
                (_DEP_BLOCK_RE.search(to_simplified(cur_block)) or _IMP_BLOCK_RE.search(to_simplified(cur_block)))
                and _COST_BLOCK_RE.search(to_simplified(row.block_name))
            ):
                bname = cur_block
            else:
                cur_block = row.block_name
        blocks[bname].append(row)

    # Index closing rows by (block_name, year_or_latest) -> {col_idx: TableRow}.
    closing_by_block_year: dict[str, dict[str, dict[int, TableRow]]] = defaultdict(lambda: defaultdict(dict))

    for bname, brows in blocks.items():
        if bname != "__main__" and _NBV_BLOCK_RE.search(to_simplified(bname)):
            # NBV block holds 年末/年初 snapshot rows, verified by cross-block identity below.
            for r in brows:
                if not r.is_section_header and _CLOSING_RE.search(normalize_acct_label(r.label)):
                    yk = _extract_edge_year(r.label)
                    for c in table.amount_columns:
                        if r.values.get(c.col_idx) is not None:
                            closing_by_block_year[bname][yk][c.col_idx] = r
            continue

        # Collect all opening/closing balance snapshot rows in sequence to handle multi-year rollforwards
        # (e.g. 1 Jan 2024 -> 31 Dec 2024 -> 31 Dec 2025) without double-counting intermediate closing rows.
        edge_rows = [
            r for r in brows
            if not r.is_section_header
            and (
                _OPENING_RE.search(normalize_acct_label(r.label))
                or _CLOSING_RE.search(normalize_acct_label(r.label))
            )
        ]
        if len(edge_rows) < 2:
            continue

        for open_r, close_r in zip(edge_rows, edge_rows[1:]):
            if open_r.row_idx >= close_r.row_idx:
                continue
            if not _CLOSING_RE.search(normalize_acct_label(close_r.label)):
                continue
            yk = _extract_edge_year(close_r.label)
            between = [
                r for r in brows
                if open_r.row_idx < r.row_idx < close_r.row_idx
                and not r.is_section_header
                and not r.is_memo
                and not r.is_subtotal
                and not r.is_total
            ]
            if not between:
                continue
            for col in table.amount_columns:
                cidx = col.col_idx
                ov = open_r.values.get(cidx)
                cv = close_r.values.get(cidx)
                if ov is None or cv is None:
                    continue
                closing_by_block_year[bname][yk][cidx] = close_r
                comps = [(open_r, ov, 1)] + [
                    (r, r.values[cidx], -1 if (r.sign_hint < 0 and r.values[cidx] > 0) else 1)
                    for r in between
                    if r.values.get(cidx) is not None
                ]
                calc = sum((v * s for _, v, s in comps), Decimal("0"))
                ev = [row_ev(r, cidx, "opening" if r is open_r else "component") for r, _, _ in comps]
                ev.append(row_ev(close_r, cidx, "closing"))
                disp_bname = "" if bname == "__main__" else f"/{bname}"
                checks.append(build_numeric_check(
                    level=CheckLevel.L3,
                    category="附注滚存核对",
                    statement_or_note=_table_label(table),
                    scope=col.scope if col.scope != "unknown" else table.scope,
                    period=yk if yk != "latest" else format_col_period(col),
                    title=f"{table.title[:16]}{disp_bname} · {col.leaf_header or cidx} 期初+变动=期末",
                    formula=format_sum_formula([(r.label, v, s) for r, v, s in comps]),
                    calculated=calc,
                    disclosed=cv,
                    tolerance=tolerance,
                    currency=col.currency or table.currency,
                    unit=col.unit or table.unit,
                    evidence=ev,
                    id_parts=(table.table_id, bname, cidx, close_r.row_idx, "rf_bal"),
                ))

    # Cross-block carrying amount identity: Closing NBV == Closing Cost ± Closing Dep ± Closing Imp (same year!).
    cost_key = next(
        (
            k for k in closing_by_block_year
            if _COST_BLOCK_RE.search(to_simplified(k))
            and not _DEP_BLOCK_RE.search(to_simplified(k))
            and not _IMP_BLOCK_RE.search(to_simplified(k))
            and not _NBV_BLOCK_RE.search(to_simplified(k))
        ),
        None,
    )
    nbv_key = next((k for k in closing_by_block_year if _NBV_BLOCK_RE.search(to_simplified(k))), None)
    dep_keys = [k for k in closing_by_block_year if _DEP_BLOCK_RE.search(to_simplified(k))]
    imp_keys = [
        k for k in closing_by_block_year
        if _IMP_BLOCK_RE.search(to_simplified(k)) and k not in dep_keys
    ]
    if cost_key and nbv_key:
        for yk, nbv_col_map in sorted(closing_by_block_year[nbv_key].items()):
            cost_col_map = closing_by_block_year[cost_key].get(yk)
            if not cost_col_map:
                continue
            for col in table.amount_columns:
                cidx = col.col_idx
                cost_r = cost_col_map.get(cidx)
                nbv_r = nbv_col_map.get(cidx)
                if not cost_r or not nbv_r:
                    continue
                cv = cost_r.values.get(cidx)
                nv = nbv_r.values.get(cidx)
                if cv is None or nv is None:
                    continue
                terms: list[tuple[TableRow, Decimal, int, str]] = [(cost_r, cv, 1, cost_key)]
                for dk in dep_keys:
                    dr = closing_by_block_year[dk].get(yk, {}).get(cidx)
                    if dr and dr.values.get(cidx) is not None:
                        dv = dr.values[cidx]
                        terms.append((dr, dv, 1 if dv <= 0 else -1, dk))
                for ik in imp_keys:
                    ir = closing_by_block_year[ik].get(yk, {}).get(cidx)
                    if ir and ir.values.get(cidx) is not None:
                        iv = ir.values[cidx]
                        terms.append((ir, iv, 1 if iv <= 0 else -1, ik))
                calc = sum((v * s for _, v, s, _ in terms), Decimal("0"))
                ev = [row_ev(r, cidx, "component") for r, _, _, _ in terms] + [row_ev(nbv_r, cidx, "total")]
                checks.append(build_numeric_check(
                    level=CheckLevel.L3,
                    category="附注账面价值核对",
                    statement_or_note=_table_label(table),
                    scope=col.scope if col.scope != "unknown" else table.scope,
                    period=yk if yk != "latest" else format_col_period(col),
                    title=f"{table.title[:16]} · {col.leaf_header or cidx} 期末账面价值",
                    formula=format_sum_formula([(name, v, s) for _, v, s, name in terms]),
                    calculated=calc,
                    disclosed=nv,
                    tolerance=tolerance,
                    currency=col.currency or table.currency,
                    unit=col.unit or table.unit,
                    evidence=ev,
                    id_parts=(table.table_id, cidx, yk, "rf_nbv"),
                ))
    return checks


def _check_measure_columns(table: LogicalTable, tolerance: Decimal) -> list[AuditCheck]:
    """T4: verify gross ± provision == net within each period/scope column group."""
    checks: list[AuditCheck] = []
    if table.archetype != TableArchetype.T4_MEASURE_COLUMNS:
        return checks
    by_group: dict[tuple[str, str], dict[str, TableColumn]] = defaultdict(dict)
    for c in table.amount_columns:
        if c.measure_role in {"gross", "provision", "net"}:
            key = (c.scope, c.period.label or "/".join(c.group_key))
            by_group[key][c.measure_role] = c

    for (_sc, _plbl), role_map in by_group.items():
        gross_c = role_map.get("gross")
        prov_c = role_map.get("provision")
        net_c = role_map.get("net")
        if not (gross_c and prov_c and net_c):
            continue
        for row in table.rows:
            if row.is_section_header:
                continue
            gv = row.values.get(gross_c.col_idx)
            pv = row.values.get(prov_c.col_idx)
            nv = row.values.get(net_c.col_idx)
            if gv is None or pv is None or nv is None:
                continue
            p_sign = 1 if pv <= 0 else -1
            calc = gv + pv * p_sign
            ev = [
                row_ev(row, gross_c.col_idx, "component"),
                row_ev(row, prov_c.col_idx, "component"),
                row_ev(row, net_c.col_idx, "total"),
            ]
            checks.append(build_numeric_check(
                level=CheckLevel.L3,
                category="附注计量对照",
                statement_or_note=_table_label(table),
                scope=net_c.scope if net_c.scope != "unknown" else table.scope,
                period=format_col_period(net_c),
                title=f"{table.title[:16]} · {row.label[:18]} 余额-准备=净值",
                formula=format_sum_formula([(gross_c.leaf_header, gv, 1), (prov_c.leaf_header, pv, p_sign)]),
                calculated=calc,
                disclosed=nv,
                tolerance=tolerance,
                currency=net_c.currency or table.currency,
                unit=net_c.unit or table.unit,
                evidence=ev,
                id_parts=(table.table_id, row.row_idx, net_c.col_idx, "t4_gp_net"),
            ))
    return checks


def run_l3_checks(
    structure: DocumentStructure,
    *,
    tolerance: Decimal = Decimal("1"),
) -> list[AuditCheck]:
    """Run deterministic L3 checks across all non-T5 note & supplementary tables."""
    checks: list[AuditCheck] = []
    for table in structure.note_tables:
        if table.archetype == TableArchetype.T5_NON_ARITHMETIC:
            continue
        checks.extend(_check_vertical_totals(table, tolerance))
        checks.extend(_check_horizontal_totals(table, tolerance))
        checks.extend(_check_rollforward(table, tolerance))
        checks.extend(_check_measure_columns(table, tolerance))
    return checks
