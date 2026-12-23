"""Phase 2: Deterministic L1 main-statement internal audit check engine.

Strictly structural & accounting-formula driven — ZERO numeric-closure guessing.
Covers PRC GAAP and HKFRS/IFRS main statements:
- Balance Sheet (资产负债表)
- Income Statement (利润表) & Statement of Comprehensive Income (全面收益表)
- Cash Flow Statement (现金流量表)
- Statement of Changes in Equity (股东权益变动表, 2D horizontal + vertical)
"""
from __future__ import annotations

import re
from decimal import Decimal

from audit_v2.models.checks import AuditCheck, CheckLevel, CheckStatus, EvidenceRef
from audit_v2.models.structure import (
    ColumnRole,
    DocumentStructure,
    LogicalTable,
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


def _find_rows(rows: list[TableRow], pattern: str) -> list[TableRow]:
    rx = re.compile(pattern, re.IGNORECASE)
    return [r for r in rows if not r.is_section_header and rx.search(normalize_acct_label(r.label))]


def _find_exact_rows(rows: list[TableRow], targets: set[str]) -> list[TableRow]:
    norm_targets = {compact(to_simplified(t)).lower() for t in targets}
    return [
        r for r in rows
        if not r.is_section_header and normalize_acct_label(r.label) in norm_targets
    ]


def _sum_check_for_rows(
    *,
    table: LogicalTable,
    col: TableColumn,
    total_row: TableRow,
    components: list[tuple[TableRow, int]],
    category: str,
    title: str,
    tolerance: Decimal,
    id_tag: str = "",
) -> AuditCheck | None:
    disclosed = total_row.values.get(col.col_idx)
    if disclosed is None:
        return None
    if not components:
        return None
    terms: list[tuple[str, Decimal, int]] = []
    ev: list[EvidenceRef] = []
    calc = Decimal("0")
    for comp_row, sign in components:
        val = comp_row.values.get(col.col_idx)
        if val is None:
            continue
        calc += val * sign
        terms.append((comp_row.label, val, sign))
        ev.append(row_ev(comp_row, col.col_idx, "component"))
    if not terms:
        return None
    ev.append(row_ev(total_row, col.col_idx, "total"))
    return build_numeric_check(
        level=CheckLevel.L1,
        category=category,
        statement_or_note=f"{table.statement_type} ({table.table_id})",
        scope=col.scope if col.scope != "unknown" else table.scope,
        period=format_col_period(col),
        title=title,
        formula=format_sum_formula(terms),
        calculated=calc,
        disclosed=disclosed,
        tolerance=tolerance,
        currency=col.currency or table.currency,
        unit=col.unit or table.unit,
        evidence=ev,
        id_parts=(table.table_id, col.col_idx, total_row.row_idx, id_tag),
    )


def _check_balance_sheet(table: LogicalTable, tolerance: Decimal) -> list[AuditCheck]:
    checks: list[AuditCheck] = []
    rows = table.rows
    asset_totals = _find_rows(rows, r"^(?:资产总计|资产合计|总资产|totalassets)$")
    liab_totals = _find_rows(rows, r"^(?:负债合计|负债总计|总负债|totalliabilities)$")
    net_asset_totals = _find_rows(rows, r"^(?:资产净值|净资产|netassets)$")
    liab_eq_totals = _find_rows(
        rows,
        r"^(?:负债及股东权益总计|负债和股东权益总计|负债及所有者权益总计|负债和所有者权益总计|"
        r"负债及权益总计|负债和权益总计|负债及权益合计|负债和权益合计|"
        r"总负债及权益|负债及权益总额|"
        r"totalequityandliabilities|totalliabilitiesandequity)$",
    )
    eq_parent_rows = _find_rows(
        rows,
        r"^(?:归属于母公司(?:股东|所有者)权益(?:合计)?|equityattributabletoowners|"
        r"(?:本公司|母公司)股东(?:权益)?$)",
    )
    eq_all_totals = _find_rows(
        rows,
        r"^(?:股东权益合计|所有者权益合计|权益合计|权益总计|总权益|权益总额|totalequity)$",
    )
    minority_eq_rows = _find_rows(rows, r"^(?:少数股东权益|非控制性权益|非控股(?:股东)?权益|non[- ]?controllinginterests)$")

    # Locate section headers for assets, liabilities, equity.
    asset_header_idx = -1
    liab_header_idx = -1
    equity_header_idx = -1
    for r in rows:
        norm = normalize_acct_label(r.label)
        if r.is_section_header:
            if asset_header_idx < 0 and norm in {"资产", "assets"}:
                asset_header_idx = r.row_idx
            elif liab_header_idx < 0 and norm in {"负债", "liabilities"}:
                liab_header_idx = r.row_idx
            elif equity_header_idx < 0 and norm in {"股东权益", "所有者权益", "权益", "本公司股东应占资本及储备", "equity"}:
                equity_header_idx = r.row_idx

    # Support HKEX unnamed parent-equity attribution rows (e.g. "<company>有限公司股东" right above 非控股权益).
    if not eq_parent_rows and minority_eq_rows:
        min_r = minority_eq_rows[0]
        if equity_header_idx < 0 or min_r.row_idx > equity_header_idx:
            cand_parent = next(
                (
                    r for r in reversed(rows)
                    if r.row_idx < min_r.row_idx
                    and not r.is_section_header
                    and re.search(r"(?:控股有限公司|有限公司)股东$", normalize_acct_label(r.label))
                ),
                None,
            )
            if cand_parent is not None and min_r.row_idx - cand_parent.row_idx <= 2:
                eq_parent_rows = [cand_parent]

    # Handle PRC tables where BOTH parent-equity subtotal and total-equity row are titled "股东权益合计".
    eq_parent_row: TableRow | None = eq_parent_rows[0] if eq_parent_rows else None
    eq_total_row: TableRow | None = None
    if len(eq_all_totals) >= 2 and eq_parent_row is None:
        eq_parent_row = eq_all_totals[0]
        eq_total_row = eq_all_totals[-1]
    elif eq_all_totals:
        eq_total_row = eq_all_totals[-1]

    asset_total = asset_totals[0] if asset_totals else None
    liab_total = liab_totals[0] if liab_totals else None
    net_asset_total = net_asset_totals[0] if net_asset_totals else None
    liab_eq_total = liab_eq_totals[0] if liab_eq_totals else None

    # Support HKEX unnamed total-assets / total-liabilities rows immediately before 负债 / 资产净值 boundaries.
    if asset_total is None and liab_header_idx > 0:
        cand_at = next(
            (
                r for r in reversed(rows)
                if (asset_header_idx < r.row_idx < liab_header_idx)
                and not r.is_section_header
                and r.has_any_amount
                and r.raw_label == ""
                and (r.is_total or r.has_top_border or r.has_bottom_border)
            ),
            None,
        )
        if cand_at is not None and liab_header_idx - cand_at.row_idx <= 2:
            asset_total = cand_at
    if liab_total is None and net_asset_total is not None:
        liab_start_probe = liab_header_idx if liab_header_idx >= 0 else (asset_total.row_idx if asset_total else -1)
        cand_lt = next(
            (
                r for r in reversed(rows)
                if liab_start_probe < r.row_idx < net_asset_total.row_idx
                and not r.is_section_header
                and r.has_any_amount
                and r.raw_label == ""
                and (r.is_total or r.has_top_border or r.has_bottom_border)
            ),
            None,
        )
        if cand_lt is not None and net_asset_total.row_idx - cand_lt.row_idx <= 2:
            liab_total = cand_lt

    # Identify liability start index (after 资产总计 or after 负债 section header).
    liab_start_idx = (asset_total.row_idx + 1) if asset_total else 0
    if liab_header_idx >= 0 and liab_header_idx >= liab_start_idx - 1:
        liab_start_idx = liab_header_idx + 1
    for r in rows:
        if r.is_section_header and normalize_acct_label(r.label) in {"负债", "负债和权益", "负债及权益", "liabilities"}:
            if r.row_idx >= liab_start_idx:
                liab_start_idx = r.row_idx + 1
                break

    for col in table.amount_columns:
        cidx = col.col_idx
        # 1a. Verify unnamed horizontal-rule subtotals inside Asset section (e.g. 金融投资：/ 固定资产 groups).
        if asset_total and asset_total.values.get(cidx) is not None:
            asset_sub_rows = [
                r for r in rows
                if asset_header_idx < r.row_idx < asset_total.row_idx
                and not r.is_section_header
                and r.is_subtotal
                and r.raw_label == ""
                and r.values.get(cidx) is not None
            ]
            for s_row in asset_sub_rows:
                # Start right after the nearest preceding colon-ended/group header or prior subtotal.
                g_start = asset_header_idx + 1 if asset_header_idx >= 0 else 0
                for prev_r in reversed(rows):
                    if prev_r.row_idx >= s_row.row_idx:
                        continue
                    if prev_r.is_subtotal or prev_r.is_total:
                        g_start = prev_r.row_idx + 1
                        break
                    if (prev_r.is_section_header or not prev_r.has_any_amount) and prev_r.label.strip():
                        g_start = prev_r.row_idx + 1
                        break
                sub_comps = [
                    (r, 1) for r in rows
                    if g_start <= r.row_idx < s_row.row_idx
                    and not r.is_section_header
                    and not r.is_memo
                    and not r.is_total
                    and not r.is_subtotal
                    and r.values.get(cidx) is not None
                ]
                if len(sub_comps) >= 2:
                    chk = _sum_check_for_rows(
                        table=table, col=col, total_row=s_row, components=sub_comps,
                        category="主表内部勾稽", title="资产分组小计(匿名横线)", tolerance=tolerance, id_tag="asset_anon_sub",
                    )
                    if chk:
                        checks.append(chk)

        # 1. Total assets == sum of asset detail rows before asset_total.
        if asset_total and asset_total.values.get(col.col_idx) is not None:
            comps = [
                (r, 1) for r in rows
                if r.row_idx < asset_total.row_idx
                and not r.is_section_header
                and not r.is_memo
                and not r.is_total
                and not r.is_subtotal
                and r.values.get(col.col_idx) is not None
            ]
            # If asset section uses category subtotals (e.g. 流动资产合计 + 非流动资产合计), sum subtotals instead.
            subtots = [
                r for r in rows
                if r.row_idx < asset_total.row_idx
                and not r.is_section_header
                and re.search(r"^(?:流动资产合计|非流动资产合计|totalcurrentassets|totalnon[- ]?currentassets)$", normalize_acct_label(r.label))
                and r.values.get(col.col_idx) is not None
            ]
            if len(subtots) >= 2:
                comps = [(r, 1) for r in subtots]
            at_title = "资产总计明细加总" if asset_total.raw_label == "" else f"{asset_total.label}明细加总"
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=asset_total, components=comps,
                category="主表内部勾稽", title=at_title, tolerance=tolerance, id_tag="assets_sum",
            )
            if chk:
                checks.append(chk)

        # 2. Total liabilities == sum of liability detail rows.
        if liab_total and liab_total.values.get(col.col_idx) is not None:
            subtots = [
                r for r in rows
                if liab_start_idx <= r.row_idx < liab_total.row_idx
                and not r.is_section_header
                and re.search(r"^(?:流动负债合计|非流动负债合计|totalcurrentliabilities|totalnon[- ]?currentliabilities)$", normalize_acct_label(r.label))
                and r.values.get(col.col_idx) is not None
            ]
            if len(subtots) >= 2:
                comps = [(r, 1) for r in subtots]
            else:
                comps = [
                    (r, 1) for r in rows
                    if liab_start_idx <= r.row_idx < liab_total.row_idx
                    and not r.is_section_header
                    and not r.is_memo
                    and not r.is_total
                    and not r.is_subtotal
                    and r.values.get(col.col_idx) is not None
                ]
            lt_title = "负债合计明细加总" if liab_total.raw_label == "" else f"{liab_total.label}明细加总"
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=liab_total, components=comps,
                category="主表内部勾稽", title=lt_title, tolerance=tolerance, id_tag="liab_sum",
            )
            if chk:
                checks.append(chk)

        # 3. Equity section start index.
        if equity_header_idx >= 0:
            eq_start = equity_header_idx + 1
        elif net_asset_total and eq_total_row and net_asset_total.row_idx < eq_total_row.row_idx:
            eq_start = net_asset_total.row_idx + 1
        elif liab_total and eq_total_row and liab_total.row_idx < eq_total_row.row_idx:
            eq_start = liab_total.row_idx + 1
        elif asset_total:
            eq_start = asset_total.row_idx + 1
        else:
            eq_start = 0

        # 3a. Cascading unnamed horizontal-rule subtotals inside equity section (e.g. 股本+储备=小计1; 小计1+永续债=小计2).
        if eq_total_row and eq_total_row.values.get(cidx) is not None:
            eq_anon_subs = [
                r for r in rows
                if eq_start <= r.row_idx < eq_total_row.row_idx
                and not r.is_section_header
                and r.is_subtotal
                and r.raw_label == ""
                and r.values.get(cidx) is not None
            ]
            prev_eq_sub: TableRow | None = None
            for s_row in eq_anon_subs:
                start_scan = (prev_eq_sub.row_idx + 1) if prev_eq_sub is not None else eq_start
                s_comps = ([(prev_eq_sub, 1)] if prev_eq_sub is not None else []) + [
                    (r, 1) for r in rows
                    if start_scan <= r.row_idx < s_row.row_idx
                    and not r.is_section_header
                    and not r.is_memo
                    and not r.is_total
                    and not r.is_subtotal
                    and r.values.get(cidx) is not None
                ]
                if len(s_comps) >= 2:
                    chk = _sum_check_for_rows(
                        table=table, col=col, total_row=s_row, components=s_comps,
                        category="主表内部勾稽", title="权益分组小计(匿名横线)", tolerance=tolerance, id_tag="eq_anon_sub",
                    )
                    if chk:
                        checks.append(chk)
                prev_eq_sub = s_row

        # Parent equity subtotal (when distinct from total equity).
        if eq_parent_row and eq_parent_row.values.get(col.col_idx) is not None:
            comps = [
                (r, 1) for r in rows
                if eq_start <= r.row_idx < eq_parent_row.row_idx
                and not r.is_section_header
                and not r.is_memo
                and not r.is_total
                and not r.is_subtotal
                and r.values.get(col.col_idx) is not None
            ]
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=eq_parent_row, components=comps,
                category="主表内部勾稽", title="归属于母公司股东权益合计", tolerance=tolerance, id_tag="eq_parent",
            )
            if chk:
                checks.append(chk)

        # Total equity.
        if eq_total_row and eq_total_row.values.get(col.col_idx) is not None:
            if eq_parent_row and eq_parent_row.row_idx < eq_total_row.row_idx and eq_parent_row.values.get(col.col_idx) is not None:
                mi_between = [
                    r for r in minority_eq_rows
                    if eq_parent_row.row_idx < r.row_idx < eq_total_row.row_idx
                    and r.values.get(col.col_idx) is not None
                ]
                comps = [(eq_parent_row, 1)] + [(r, 1) for r in mi_between]
                title = "股东权益合计(归母+少数)"
            else:
                comps = [
                    (r, 1) for r in rows
                    if eq_start <= r.row_idx < eq_total_row.row_idx
                    and not r.is_section_header
                    and not r.is_memo
                    and not r.is_total
                    and not r.is_subtotal
                    and r.values.get(col.col_idx) is not None
                ]
                title = f"{eq_total_row.label}明细加总"
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=eq_total_row, components=comps,
                category="主表内部勾稽", title=title, tolerance=tolerance, id_tag="eq_total",
            )
            if chk:
                checks.append(chk)

        # 4. Total liabilities and equity == Total liabilities + Total equity.
        if liab_eq_total and liab_total and eq_total_row:
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=liab_eq_total,
                components=[(liab_total, 1), (eq_total_row, 1)],
                category="主表内部勾稽", title="负债及股东权益总计=负债+权益", tolerance=tolerance, id_tag="liab_plus_eq",
            )
            if chk:
                checks.append(chk)

        # 4b. HKEX Net Assets identities: Net Assets == Total Assets - Total Liabilities, and Net Assets == Total Equity.
        if net_asset_total and net_asset_total.values.get(cidx) is not None:
            if asset_total and liab_total and asset_total.values.get(cidx) is not None and liab_total.values.get(cidx) is not None:
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=net_asset_total,
                    components=[(asset_total, 1), (liab_total, -1)],
                    category="主表平衡勾稽", title="资产净值=总资产-总负债", tolerance=tolerance, id_tag="net_assets_calc",
                )
                if chk:
                    checks.append(chk)
            if eq_total_row and eq_total_row.values.get(cidx) is not None:
                nav = net_asset_total.values[cidx]
                eqv = eq_total_row.values[cidx]
                checks.append(
                    build_numeric_check(
                        level=CheckLevel.L1,
                        category="主表平衡勾稽",
                        statement_or_note=f"{table.statement_type} ({table.table_id})",
                        scope=col.scope if col.scope != "unknown" else table.scope,
                        period=format_col_period(col),
                        title="资产净值 == 总权益",
                        formula=f"{net_asset_total.label}({nav}) vs {eq_total_row.label}({eqv})",
                        calculated=nav,
                        disclosed=eqv,
                        tolerance=tolerance,
                        currency=col.currency or table.currency,
                        unit=col.unit or table.unit,
                        evidence=[row_ev(net_asset_total, cidx, "component"), row_ev(eq_total_row, cidx, "total")],
                        id_parts=(table.table_id, cidx, "nav_eq_identity"),
                    )
                )

        # 5. Balance sheet identity: Total assets == Total liabilities and equity.
        if asset_total and liab_eq_total:
            av = asset_total.values.get(col.col_idx)
            lev = liab_eq_total.values.get(col.col_idx)
            if av is not None and lev is not None:
                checks.append(
                    build_numeric_check(
                        level=CheckLevel.L1,
                        category="主表平衡勾稽",
                        statement_or_note=f"{table.statement_type} ({table.table_id})",
                        scope=col.scope if col.scope != "unknown" else table.scope,
                        period=format_col_period(col),
                        title="资产总计 == 负债及股东权益总计",
                        formula=f"{asset_total.label}({av}) vs {liab_eq_total.label}({lev})",
                        calculated=av,
                        disclosed=lev,
                        tolerance=tolerance,
                        currency=col.currency or table.currency,
                        unit=col.unit or table.unit,
                        evidence=[row_ev(asset_total, col.col_idx, "component"), row_ev(liab_eq_total, col.col_idx, "total")],
                        id_parts=(table.table_id, col.col_idx, "bs_identity"),
                    )
                )
    return checks


def _check_income_statement(table: LogicalTable, tolerance: Decimal) -> list[AuditCheck]:
    checks: list[AuditCheck] = []
    rows = table.rows
    is_signed = table.is_signed_expense_presentation

    def find_one(pattern: str) -> TableRow | None:
        hits = _find_rows(rows, pattern)
        return hits[0] if hits else None

    def find_one_amt(pattern: str) -> TableRow | None:
        hits = _find_rows(rows, pattern)
        for h in hits:
            if h.has_any_amount:
                return h
        return hits[0] if hits else None

    # PRC markers
    rev_tot = find_one(r"^营业收入$|^营业总收入$")
    exp_tot = find_one(r"^营业支出$|^营业总成本$|^营业总支出$")
    op_prof = find_one(r"^营业利润$")
    nonop_inc = find_one(r"^营业外收入$")
    nonop_exp = find_one(r"^营业外支出$")
    prof_before = find_one(r"^利润总额$")
    inc_tax = find_one(r"^所得税费用$")
    net_prof = find_one(r"^净利润$")
    cont_prof = find_one(r"^持续经营净利润$")
    disc_prof = find_one(r"^终止经营净利润$")
    parent_np = find_one(r"^归属于母公司(?:股东|所有者)的净利润$")
    mi_np = find_one(r"^(?:少数股东损益|归属于少数股东的净利润)$")
    oci_tot = find_one(r"^其他综合收益的税后净额$")
    parent_oci = find_one(r"^归属于母公司(?:股东|所有者)的其他综合收益(?:的税后净额)?$")
    mi_oci = find_one(r"^归属于少数股东的其他综合收益(?:的税后净额)?$")
    oci_nonreclass = find_one(r"^不能重分类进损益的其他综合收益$")
    oci_reclass = find_one(r"^将重分类进损益的其他综合收益$")
    tci_tot = find_one(r"^综合收益总额$")
    parent_tci = find_one(r"^归属于母公司(?:股东|所有者)的综合收益总额$")
    mi_tci = find_one(r"^归属于少数股东的综合收益总额$")

    # HKFRS / IFRS markers (English + Chinese)
    ins_res = find_one_amt(r"^(?:insuranceserviceresult|保险服务业绩)$")
    interest_rev = find_one_amt(r"^利息收益$")
    inv_ret = find_one_amt(r"^投资回报$")
    net_inv_res = find_one_amt(r"^(?:投资业绩净额|净投资业绩|netinvestmentresult)$")
    pre_assoc_prof = find_one_amt(r"^分占联营公司及合资公司溢利前溢利$")
    hk_rev_tot = find_one_amt(r"^(?:收入合计|营业总收入合计)$")
    hk_exp_tot = find_one_amt(r"^(?:保险服务费用及其他费用合计|支出合计|费用合计)$")
    en_pbt = find_one_amt(r"^(?:profitbefore(?:income)?tax(?:ation)?|税前利润|税前溢利|除税前溢利|除税前利润)$")
    en_tax = find_one_amt(
        r"^(?:incometax(?:expense)?|taxation|所得税费用|所得税|税项开支|"
        r"税项抵免[╱/][（(]?支出[)）]?|税项支出[╱/][（(]?抵免[)）]?)$"
    )
    en_np = find_one_amt(r"^(?:(?:net)?profit(?:fortheyear|aftertaxation)|本年利润|年度溢利|本年净利润|净利润|纯利|除税后溢利)$")
    hk_oci_reclass = find_one_amt(r"^在后续期间可被?重分类至损益的其他综合收益净额$")
    hk_oci_nonreclass = find_one_amt(r"^在后续期间不可重分类至损益的其他综合收益净额$")
    # HKEX OCI sections often end with plain "小计" under "随后可/不会重新分类至损益的项目：".
    if hk_oci_reclass is None:
        sec_r = next(
            (r for r in rows if r.is_section_header and re.search(r"随后可(?:能)?重新分类至损益", normalize_acct_label(r.label))),
            None,
        )
        if sec_r is not None:
            hk_oci_reclass = next(
                (
                    r for r in rows
                    if r.row_idx > sec_r.row_idx and r.has_any_amount
                    and (normalize_acct_label(r.label) == "小计" or (r.is_subtotal and r.raw_label == ""))
                ),
                None,
            )
    if hk_oci_nonreclass is None:
        sec_nr = next(
            (r for r in rows if r.is_section_header and re.search(r"随后不会重新分类至损益|将不会重新分类至损益", normalize_acct_label(r.label))),
            None,
        )
        if sec_nr is not None:
            hk_oci_nonreclass = next(
                (
                    r for r in rows
                    if r.row_idx > sec_nr.row_idx and r.has_any_amount
                    and (normalize_acct_label(r.label) == "小计" or (r.is_subtotal and r.raw_label == ""))
                ),
                None,
            )
    en_oci = find_one_amt(
        r"^(?:othercomprehensiveincomefortheyear(?:,?netoftax)?|其他综合收益(?:的)?税后净额|"
        r"本年其他综合收益(?:的)?税后净额|本年其他综合收益|"
        r"其他全面收入(?:[╱/][（(]?开支[)）]?)?总额|其他综合收益总额)$"
    )
    en_tci = find_one_amt(
        r"^(?:totalcomprehensiveincomefortheyear|综合收益总额|本年综合收益总额|本年度综合收益总额|"
        r"全面收益总额|本年全面收益总额|全面收入总额|年度全面收入总额)$"
    )

    for col in table.amount_columns:
        cidx = col.col_idx
        # --- PRC cascade ---
        earned_prem = find_one(r"^已赚保费$")
        ins_biz_rev = find_one(r"^保险业务收入$")
        ceded_prem = find_one(r"^分出保费$")
        unearned_res = find_one(r"^提取未到期责任准备金$")
        if earned_prem and ins_biz_rev and earned_prem.values.get(cidx) is not None:
            ep_comps: list[tuple[TableRow, int]] = [(ins_biz_rev, 1)]
            if ceded_prem and ceded_prem.values.get(cidx) is not None:
                cv = ceded_prem.values[cidx]
                ep_comps.append((ceded_prem, 1 if (is_signed or (cv is not None and cv < 0)) else -1))
            if unearned_res and unearned_res.values.get(cidx) is not None:
                uv = unearned_res.values[cidx]
                ep_comps.append((unearned_res, 1 if (is_signed or (uv is not None and uv < 0)) else -1))
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=earned_prem, components=ep_comps,
                category="主表内部勾稽", title="已赚保费=保费收入-分出-未到期", tolerance=tolerance, id_tag="prc_ep",
            )
            if chk:
                checks.append(chk)

        if rev_tot and exp_tot and rev_tot.row_idx < exp_tot.row_idx:
            ep_children = {
                r.row_idx for r in (ins_biz_rev, ceded_prem, unearned_res)
                if r is not None and earned_prem is not None and r.row_idx > earned_prem.row_idx
            }
            rev_comps = [
                (r, 1) for r in rows
                if rev_tot.row_idx < r.row_idx < exp_tot.row_idx
                and not r.is_section_header and not r.is_memo
                and r.row_idx not in ep_children
                and r.values.get(cidx) is not None
            ]
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=rev_tot, components=rev_comps,
                category="主表内部勾稽", title="一、营业收入小计", tolerance=tolerance, id_tag="prc_rev",
            )
            if chk:
                checks.append(chk)

        if exp_tot and op_prof and exp_tot.row_idx < op_prof.row_idx:
            exp_comps = [
                (r, 1 if is_signed else r.sign_hint) for r in rows
                if exp_tot.row_idx < r.row_idx < op_prof.row_idx
                and not r.is_section_header and not r.is_memo
                and r.values.get(cidx) is not None
            ]
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=exp_tot, components=exp_comps,
                category="主表内部勾稽", title="二、营业支出小计", tolerance=tolerance, id_tag="prc_exp",
            )
            if chk:
                checks.append(chk)

        if op_prof and rev_tot and exp_tot:
            ev_sign = 1 if (exp_tot.values.get(cidx) or 0) <= 0 else -1
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=op_prof,
                components=[(rev_tot, 1), (exp_tot, ev_sign)],
                category="主表内部勾稽", title="三、营业利润=营业收入-营业支出", tolerance=tolerance, id_tag="prc_op",
            )
            if chk:
                checks.append(chk)

        if prof_before and op_prof:
            comps: list[tuple[TableRow, int]] = [(op_prof, 1)]
            if nonop_inc:
                comps.append((nonop_inc, 1))
            if nonop_exp:
                ne_val = nonop_exp.values.get(cidx)
                comps.append((nonop_exp, 1 if (is_signed or (ne_val is not None and ne_val < 0)) else -1))
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=prof_before, components=comps,
                category="主表内部勾稽", title="四、利润总额=营业利润+营业外收支", tolerance=tolerance, id_tag="prc_pbt",
            )
            if chk:
                checks.append(chk)

        if net_prof and prof_before and inc_tax:
            tx_val = inc_tax.values.get(cidx)
            tx_sign = 1 if (is_signed or (tx_val is not None and tx_val < 0)) else -1
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=net_prof,
                components=[(prof_before, 1), (inc_tax, tx_sign)],
                category="主表内部勾稽", title="五、净利润=利润总额-所得税", tolerance=tolerance, id_tag="prc_np",
            )
            if chk:
                checks.append(chk)

        if net_prof and cont_prof:
            comps = [(cont_prof, 1)]
            if disc_prof and disc_prof.values.get(cidx) is not None:
                comps.append((disc_prof, 1))
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=net_prof, components=comps,
                category="主表内部勾稽", title="净利润=持续经营+终止经营", tolerance=tolerance, id_tag="prc_np_cont",
            )
            if chk:
                checks.append(chk)

        if net_prof and parent_np and mi_np and parent_np.values.get(cidx) is not None and mi_np.values.get(cidx) is not None:
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=net_prof,
                components=[(parent_np, 1), (mi_np, 1)],
                category="主表内部勾稽", title="净利润=归母+少数股东损益", tolerance=tolerance, id_tag="prc_np_attr",
            )
            if chk:
                checks.append(chk)

        # OCI sub-groups (order-agnostic: either 不能重分类 or 将重分类 may appear first).
        if oci_nonreclass and oci_reclass:
            end_nr = min(
                (r.row_idx for r in (oci_reclass, mi_oci, tci_tot) if r is not None and r.row_idx > oci_nonreclass.row_idx),
                default=len(rows),
            )
            nr_comps = [
                (r, 1) for r in rows
                if oci_nonreclass.row_idx < r.row_idx < end_nr
                and not r.is_section_header and not r.is_memo
                and r.values.get(cidx) is not None
            ]
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=oci_nonreclass, components=nr_comps,
                category="主表内部勾稽", title="不能重分类进损益的其他综合收益小计", tolerance=tolerance, id_tag="prc_oci_nr",
            )
            if chk:
                checks.append(chk)

            end_rc = min(
                (r.row_idx for r in (oci_nonreclass, mi_oci, tci_tot) if r is not None and r.row_idx > oci_reclass.row_idx),
                default=len(rows),
            )
            rc_comps = [
                (r, 1) for r in rows
                if oci_reclass.row_idx < r.row_idx < end_rc
                and not r.is_section_header and not r.is_memo
                and r.values.get(cidx) is not None
            ]
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=oci_reclass, components=rc_comps,
                category="主表内部勾稽", title="将重分类进损益的其他综合收益小计", tolerance=tolerance, id_tag="prc_oci_rc",
            )
            if chk:
                checks.append(chk)

            if parent_oci and parent_oci.values.get(cidx) is not None:
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=parent_oci,
                    components=[(oci_nonreclass, 1), (oci_reclass, 1)],
                    category="主表内部勾稽", title="归母其他综合收益=(一)+(二)", tolerance=tolerance, id_tag="prc_oci_parent",
                )
                if chk:
                    checks.append(chk)

        if oci_tot and oci_tot.values.get(cidx) is not None:
            if parent_oci and mi_oci and parent_oci.values.get(cidx) is not None and mi_oci.values.get(cidx) is not None:
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=oci_tot,
                    components=[(parent_oci, 1), (mi_oci, 1)],
                    category="主表内部勾稽", title="其他综合收益=归母+少数", tolerance=tolerance, id_tag="prc_oci_attr",
                )
                if chk:
                    checks.append(chk)
            elif oci_nonreclass and oci_reclass:
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=oci_tot,
                    components=[(oci_nonreclass, 1), (oci_reclass, 1)],
                    category="主表内部勾稽", title="其他综合收益=(一)+(二)", tolerance=tolerance, id_tag="prc_oci_sum",
                )
                if chk:
                    checks.append(chk)

        if tci_tot and net_prof and oci_tot:
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=tci_tot,
                components=[(net_prof, 1), (oci_tot, 1)],
                category="主表内部勾稽", title="七、综合收益总额=净利润+其他综合收益", tolerance=tolerance, id_tag="prc_tci",
            )
            if chk:
                checks.append(chk)

        if tci_tot and parent_tci and mi_tci and parent_tci.values.get(cidx) is not None and mi_tci.values.get(cidx) is not None:
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=tci_tot,
                components=[(parent_tci, 1), (mi_tci, 1)],
                category="主表内部勾稽", title="综合收益总额=归母+少数", tolerance=tolerance, id_tag="prc_tci_attr",
            )
            if chk:
                checks.append(chk)

        if parent_tci and parent_np and parent_oci and parent_tci.values.get(cidx) is not None:
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=parent_tci,
                components=[(parent_np, 1), (parent_oci, 1)],
                category="主表内部勾稽", title="归母综合收益=归母净利润+归母OCI", tolerance=tolerance, id_tag="prc_ptci",
            )
            if chk:
                checks.append(chk)

        if mi_tci and mi_np and mi_oci and mi_tci.values.get(cidx) is not None:
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=mi_tci,
                components=[(mi_np, 1), (mi_oci, 1)],
                category="主表内部勾稽", title="少数股东综合收益=少数损益+少数OCI", tolerance=tolerance, id_tag="prc_mtci",
            )
            if chk:
                checks.append(chk)

        # --- HKFRS / IFRS cascade (English + Chinese; skip on PRC statements to avoid duplicates) ---
        if prof_before is None and op_prof is None:
            if ins_res and ins_res.values.get(cidx) is not None:
                comps = [
                    (r, 1) for r in rows
                    if r.row_idx < ins_res.row_idx
                    and not r.is_section_header and not r.is_memo
                    and not r.is_subtotal and not r.is_total
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=ins_res, components=comps,
                    category="主表内部勾稽", title=f"{ins_res.label}小计" if re.search(r"[\u4e00-\u9fff]", ins_res.label) else "Insurance service result",
                    tolerance=tolerance, id_tag="en_ins",
                )
                if chk:
                    checks.append(chk)

            if hk_rev_tot and hk_rev_tot.values.get(cidx) is not None:
                comps = [
                    (r, 1) for r in rows
                    if r.row_idx < hk_rev_tot.row_idx
                    and not r.is_section_header and not r.is_memo
                    and not r.is_subtotal and not r.is_total
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=hk_rev_tot, components=comps,
                    category="主表内部勾稽", title=f"{hk_rev_tot.label}明细加总",
                    tolerance=tolerance, id_tag="hk_rev",
                )
                if chk:
                    checks.append(chk)

            if hk_exp_tot and hk_exp_tot.values.get(cidx) is not None:
                e_start = (hk_rev_tot.row_idx + 1) if (hk_rev_tot and hk_rev_tot.row_idx < hk_exp_tot.row_idx) else 0
                comps = [
                    (r, 1) for r in rows
                    if e_start <= r.row_idx < hk_exp_tot.row_idx
                    and not r.is_section_header and not r.is_memo
                    and not r.is_subtotal and not r.is_total
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=hk_exp_tot, components=comps,
                    category="主表内部勾稽", title=f"{hk_exp_tot.label}明细加总",
                    tolerance=tolerance, id_tag="hk_exp",
                )
                if chk:
                    checks.append(chk)

            interest_children_idxs: set[int] = set()
            if interest_rev and interest_rev.has_any_amount and interest_rev.values.get(cidx) is not None:
                cand_ic = [
                    r for r in rows
                    if interest_rev.row_idx < r.row_idx <= interest_rev.row_idx + 2
                    and not r.is_section_header
                    and not r.is_total
                    and not r.is_subtotal
                    and "金融资产" in normalize_acct_label(r.label)
                    and r.values.get(cidx) is not None
                ]
                if len(cand_ic) == 2:
                    interest_children_idxs = {r.row_idx for r in cand_ic}
                    chk = _sum_check_for_rows(
                        table=table, col=col, total_row=interest_rev,
                        components=[(r, 1) for r in cand_ic],
                        category="主表内部勾稽", title="利息收益明细小计",
                        tolerance=tolerance, id_tag="hk_int_rev",
                    )
                    if chk:
                        checks.append(chk)

            if inv_ret and inv_ret.values.get(cidx) is not None:
                ir_start = (ins_res.row_idx + 1) if (ins_res and ins_res.row_idx < inv_ret.row_idx) else 0
                ir_comps = [
                    (r, 1) for r in rows
                    if ir_start <= r.row_idx < inv_ret.row_idx
                    and r.row_idx not in interest_children_idxs
                    and not r.is_section_header and not r.is_memo
                    and not r.is_total and not r.is_subtotal
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=inv_ret, components=ir_comps,
                    category="主表内部勾稽", title=f"{inv_ret.label}小计",
                    tolerance=tolerance, id_tag="hk_inv_ret",
                )
                if chk:
                    checks.append(chk)

            if net_inv_res and inv_ret and inv_ret.row_idx < net_inv_res.row_idx and net_inv_res.values.get(cidx) is not None:
                nir_comps = [(inv_ret, 1)] + [
                    (r, 1) for r in rows
                    if inv_ret.row_idx < r.row_idx < net_inv_res.row_idx
                    and not r.is_section_header and not r.is_memo
                    and not r.is_total and not r.is_subtotal
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=net_inv_res, components=nir_comps,
                    category="主表内部勾稽", title=f"{net_inv_res.label}小计",
                    tolerance=tolerance, id_tag="hk_net_inv_res",
                )
                if chk:
                    checks.append(chk)

            if pre_assoc_prof and pre_assoc_prof.values.get(cidx) is not None:
                if ins_res and net_inv_res and ins_res.row_idx < net_inv_res.row_idx < pre_assoc_prof.row_idx:
                    pa_comps = [(ins_res, 1), (net_inv_res, 1)] + [
                        (r, 1) for r in rows
                        if net_inv_res.row_idx < r.row_idx < pre_assoc_prof.row_idx
                        and not r.is_section_header and not r.is_memo
                        and not r.is_total and not r.is_subtotal
                        and r.values.get(cidx) is not None
                    ]
                    chk = _sum_check_for_rows(
                        table=table, col=col, total_row=pre_assoc_prof, components=pa_comps,
                        category="主表内部勾稽", title=pre_assoc_prof.label,
                        tolerance=tolerance, id_tag="hk_pre_assoc",
                    )
                    if chk:
                        checks.append(chk)

            if en_pbt and en_pbt.values.get(cidx) is not None:
                if pre_assoc_prof and pre_assoc_prof.row_idx < en_pbt.row_idx and pre_assoc_prof.values.get(cidx) is not None:
                    comps = [(pre_assoc_prof, 1)] + [
                        (r, 1) for r in rows
                        if pre_assoc_prof.row_idx < r.row_idx < en_pbt.row_idx
                        and not r.is_section_header and not r.is_memo
                        and not r.is_total and not r.is_subtotal
                        and r.values.get(cidx) is not None
                    ]
                elif ins_res and net_inv_res and ins_res.row_idx < net_inv_res.row_idx < en_pbt.row_idx:
                    comps = [(ins_res, 1), (net_inv_res, 1)] + [
                        (r, 1) for r in rows
                        if net_inv_res.row_idx < r.row_idx < en_pbt.row_idx
                        and not r.is_section_header and not r.is_memo
                        and not r.is_total and not r.is_subtotal
                        and r.values.get(cidx) is not None
                    ]
                elif ins_res and ins_res.row_idx < en_pbt.row_idx:
                    start_idx = ins_res.row_idx + 1
                    comps = [(ins_res, 1)] + [
                        (r, 1) for r in rows
                        if start_idx <= r.row_idx < en_pbt.row_idx
                        and not r.is_section_header and not r.is_memo
                        and r.values.get(cidx) is not None
                    ]
                elif hk_rev_tot and hk_exp_tot and hk_rev_tot.row_idx < hk_exp_tot.row_idx < en_pbt.row_idx:
                    exp_v = hk_exp_tot.values.get(cidx)
                    exp_sign = 1 if (is_signed or (exp_v is not None and exp_v <= 0)) else -1
                    comps = [(hk_rev_tot, 1), (hk_exp_tot, exp_sign)] + [
                        (r, 1) for r in rows
                        if hk_exp_tot.row_idx < r.row_idx < en_pbt.row_idx
                        and not r.is_section_header and not r.is_memo
                        and r.values.get(cidx) is not None
                    ]
                else:
                    comps = [
                        (r, 1) for r in rows
                        if r.row_idx < en_pbt.row_idx
                        and not r.is_section_header and not r.is_memo
                        and r.values.get(cidx) is not None
                    ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=en_pbt, components=comps,
                    category="主表内部勾稽",
                    title=en_pbt.label if re.search(r"[\u4e00-\u9fff]", en_pbt.label) else "Profit before income tax",
                    tolerance=tolerance, id_tag="en_pbt",
                )
                if chk:
                    checks.append(chk)

            if en_np and en_pbt and en_tax and en_pbt.row_idx < en_np.row_idx:
                tx_val = en_tax.values.get(cidx)
                tx_sign = 1 if (is_signed or (tx_val is not None and tx_val < 0)) else -1
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=en_np,
                    components=[(en_pbt, 1), (en_tax, tx_sign)],
                    category="主表内部勾稽",
                    title=f"{en_np.label}={en_pbt.label}+{en_tax.label}" if re.search(r"[\u4e00-\u9fff]", en_np.label) else "Net profit = PBT + Income tax",
                    tolerance=tolerance, id_tag="en_np",
                )
                if chk:
                    checks.append(chk)

            for sub_row, sec_pat, tag in (
                (hk_oci_reclass, r"在后续期间可被?重分类至损益的项目|随后可(?:能)?重新分类至损益", "hk_oci_rc"),
                (hk_oci_nonreclass, r"在后续期间不可重分类至损益的项目|随后不会重新分类至损益|将不会重新分类至损益", "hk_oci_nr"),
            ):
                if sub_row is None or sub_row.values.get(cidx) is None:
                    continue
                sec_start = 0
                for r in rows:
                    if r.row_idx >= sub_row.row_idx:
                        break
                    rn = normalize_acct_label(r.label)
                    if r.is_section_header and re.search(sec_pat, rn):
                        sec_start = r.row_idx + 1
                if sec_start == 0:
                    prev_bounds = [
                        r.row_idx + 1 for r in (en_np, hk_oci_reclass, hk_oci_nonreclass)
                        if r is not None and r.row_idx < sub_row.row_idx
                    ]
                    sec_start = max(prev_bounds) if prev_bounds else 0
                sub_comps = [
                    (r, 1) for r in rows
                    if sec_start <= r.row_idx < sub_row.row_idx
                    and not r.is_section_header and not r.is_memo
                    and not r.is_subtotal and not r.is_total
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=sub_row, components=sub_comps,
                    category="主表内部勾稽", title=sub_row.label, tolerance=tolerance, id_tag=tag,
                )
                if chk:
                    checks.append(chk)

            if en_oci and en_oci.values.get(cidx) is not None:
                if (
                    hk_oci_reclass and hk_oci_nonreclass
                    and hk_oci_reclass.row_idx < en_oci.row_idx
                    and hk_oci_nonreclass.row_idx < en_oci.row_idx
                    and hk_oci_reclass.values.get(cidx) is not None
                    and hk_oci_nonreclass.values.get(cidx) is not None
                ):
                    comps = [(hk_oci_reclass, 1), (hk_oci_nonreclass, 1)]
                else:
                    start_idx = (en_np.row_idx + 1) if (en_np and en_np.row_idx < en_oci.row_idx) else 0
                    comps = [
                        (r, 1) for r in rows
                        if start_idx <= r.row_idx < en_oci.row_idx
                        and not r.is_section_header and not r.is_memo
                        and not r.is_subtotal and not r.is_total
                        and r.values.get(cidx) is not None
                    ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=en_oci, components=comps,
                    category="主表内部勾稽",
                    title=en_oci.label if re.search(r"[\u4e00-\u9fff]", en_oci.label) else "Other comprehensive income",
                    tolerance=tolerance, id_tag="en_oci",
                )
                if chk:
                    checks.append(chk)

            if en_tci and en_np and en_tci.values.get(cidx) is not None and en_np.row_idx < en_tci.row_idx:
                if en_oci and en_oci.row_idx < en_tci.row_idx and en_oci.values.get(cidx) is not None:
                    tci_comps = [(en_np, 1), (en_oci, 1)]
                    tci_title = f"{en_tci.label}={en_np.label}+{en_oci.label}" if re.search(r"[\u4e00-\u9fff]", en_tci.label) else "Total comprehensive income"
                else:
                    tci_comps = [(en_np, 1)] + [
                        (r, 1) for r in rows
                        if en_np.row_idx < r.row_idx < en_tci.row_idx
                        and not r.is_section_header and not r.is_memo
                        and not r.is_subtotal and not r.is_total
                        and r.values.get(cidx) is not None
                    ]
                    tci_title = f"{en_tci.label}=溢利+OCI明细" if re.search(r"[\u4e00-\u9fff]", en_tci.label) else "Total comprehensive income"
                if len(tci_comps) >= 2:
                    chk = _sum_check_for_rows(
                        table=table, col=col, total_row=en_tci,
                        components=tci_comps,
                        category="主表内部勾稽",
                        title=tci_title,
                        tolerance=tolerance, id_tag="en_tci",
                    )
                    if chk:
                        checks.append(chk)

            # HKFRS attribution blocks ("Owners of the parent" / "本公司股东" / "*有限公司股东" + "Non-controlling interests" / "非控股权益").
            for anchor, tag in ((en_np, "en_np_attr"), (en_tci, "en_tci_attr")):
                if anchor is None or anchor.values.get(cidx) is None:
                    continue
                owners = next(
                    (
                        r for r in rows
                        if r.row_idx > anchor.row_idx
                        and r.row_idx - anchor.row_idx <= 4
                        and re.search(r"ownersoftheparent|^(?:母公司股东|本公司股东|归属于母公司股东)(?:权益)?$|有限公司股东(?:权益)?$", normalize_acct_label(r.label))
                    ),
                    None,
                )
                nci = next(
                    (
                        r for r in rows
                        if owners is not None
                        and r.row_idx > owners.row_idx
                        and r.row_idx - owners.row_idx <= 2
                        and re.search(r"non[- ]?controllinginterests|^(?:非控制性权益|非控股(?:股东)?权益|少数股东权益|少数股东损益)$", normalize_acct_label(r.label))
                    ),
                    None,
                )
                if owners and nci:
                    chk = _sum_check_for_rows(
                        table=table, col=col, total_row=anchor,
                        components=[(owners, 1), (nci, 1)],
                        category="主表内部勾稽", title=f"{anchor.label} attribution" if not re.search(r"[\u4e00-\u9fff]", anchor.label) else f"{anchor.label}(归母+非控制性权益)",
                        tolerance=tolerance, id_tag=tag,
                    )
                    if chk:
                        checks.append(chk)
    return checks


def _check_cash_flow(table: LogicalTable, tolerance: Decimal) -> list[AuditCheck]:
    checks: list[AuditCheck] = []
    rows = table.rows

    def find_one(pattern: str) -> TableRow | None:
        hits = _find_rows(rows, pattern)
        return hits[0] if hits else None

    def find_one_amt(pattern: str) -> TableRow | None:
        hits = _find_rows(rows, pattern)
        for h in hits:
            if h.has_any_amount:
                return h
        return hits[0] if hits else None

    # PRC & HKFRS cash flow milestones
    op_in = find_one(r"^经营活动现金流入小计$")
    op_out = find_one(r"^经营活动现金流出小计$")
    op_net = find_one_amt(r"^经营(?:活动|业务).*(?:现金|资金)(?:流量)?净额$|^netcash(?:flows?)?.*operating")
    inv_in = find_one(r"^投资活动现金流入小计$")
    inv_out = find_one(r"^投资活动现金流出小计$")
    inv_net = find_one_amt(r"^投资(?:活动|业务).*(?:现金|资金)(?:流量)?净额$|^netcash(?:flows?)?.*investing")
    fin_in = find_one(r"^筹资活动现金流入小计$")
    fin_out = find_one(r"^筹资活动现金流出小计$")
    fin_net = find_one_amt(r"^(?:筹资|融资)(?:活动|业务).*(?:现金|资金)(?:流量)?净额$|^netcash(?:flows?)?.*financing")
    fx_eff = find_one_amt(
        r"汇率变动(?:对现金(?:及现金等价物)?)?的影响|汇率转变影响|"
        r"effects?offoreignexchangerate|effects?ofexchangerate|exchangeratedifferences"
    )
    net_inc = find_one_amt(
        r"^现金及现金等价物(?:净)?(?:增加|减少)(?:[╱/][（(]?(?:减少|增加)[)）]?)?净?额$|"
        r"^netincrease(?:/\(decrease\))?incash|^net(?:increase|decrease)incash"
    )
    open_bal = find_one_amt(r"(?:于)?(?:财政)?(?:年初|期初|1月1日)(?:的)?现金及现金等价物(?:余额)?|cashandcashequivalentsat(?:the)?(?:beginning|1january)")
    close_bal = find_one_amt(r"(?:于)?(?:财政)?(?:年末|期末|12月31日)(?:的)?现金及现金等价物(?:余额)?|cashandcashequivalentsat(?:the)?(?:end|31december)")
    cf_before_wc = find_one_amt(
        r"^营运资本变动前的经营活动现金流量$|^营运资金变动前之经营(?:亏损|溢利|利润)$|"
        r"^operating(?:cashflows?|loss|profit)before(?:movements|changes)inworkingcapital"
    )
    cf_from_ops = find_one_amt(
        r"^经营(?:活动|业务)(?:所)?产生(?:的|之)现金$|^cash(?:generatedfrom|usedin)operations"
    )

    # Activity section start boundaries (for detail sums when inflow/outflow subtotals exist or direct HKFRS).
    def find_sec_start(pattern: str, fallback: int) -> int:
        rx = re.compile(pattern, re.IGNORECASE)
        for r in rows:
            if r.is_section_header and rx.search(normalize_acct_label(r.label)):
                return r.row_idx + 1
        return fallback

    op_sec_idx = find_sec_start(r"经营活动|经营业务|operatingactivities", -1)
    inv_sec_idx = find_sec_start(r"投资活动|投资业务|investingactivities", -1)
    fin_sec_idx = find_sec_start(r"筹资活动|融资活动|融资业务|financingactivities", -1)

    # Generic "小计" fallback for HKEX Chinese cash flow sections.
    if op_net is None and op_sec_idx >= 0:
        upper = min(
            [idx for idx in (inv_sec_idx, fin_sec_idx, net_inc.row_idx if net_inc else -1) if idx >= op_sec_idx],
            default=len(rows),
        )
        subs = [r for r in rows if op_sec_idx <= r.row_idx < upper and r.has_any_amount and normalize_acct_label(r.label) == "小计"]
        if subs:
            op_net = subs[-1]
    if inv_net is None and inv_sec_idx >= 0:
        upper = min(
            [idx for idx in (fin_sec_idx, net_inc.row_idx if net_inc else -1) if idx >= inv_sec_idx],
            default=len(rows),
        )
        subs = [r for r in rows if inv_sec_idx <= r.row_idx < upper and r.has_any_amount and normalize_acct_label(r.label) == "小计"]
        if subs:
            inv_net = subs[-1]
    if fin_net is None and fin_sec_idx >= 0:
        upper = min(
            [idx for idx in (fx_eff.row_idx if fx_eff else -1, net_inc.row_idx if net_inc else -1) if idx >= fin_sec_idx],
            default=len(rows),
        )
        subs = [r for r in rows if fin_sec_idx <= r.row_idx < upper and r.has_any_amount and normalize_acct_label(r.label) == "小计"]
        if subs:
            fin_net = subs[-1]

    op_start = op_sec_idx if op_sec_idx >= 0 else 0
    inv_start = inv_sec_idx if inv_sec_idx >= 0 else ((op_net.row_idx + 1) if op_net else 0)
    fin_start = fin_sec_idx if fin_sec_idx >= 0 else ((inv_net.row_idx + 1) if inv_net else 0)

    is_signed = table.is_signed_expense_presentation

    for col in table.amount_columns:
        cidx = col.col_idx
        # Indirect-method operating milestones (e.g., HKFRS Chinese cash flow statements).
        if op_net and not (op_in and op_out):
            if cf_before_wc and op_start <= cf_before_wc.row_idx < op_net.row_idx and cf_before_wc.values.get(cidx) is not None:
                wc_comps = [
                    (r, 1) for r in rows
                    if op_start <= r.row_idx < cf_before_wc.row_idx
                    and not r.is_section_header and not r.is_memo and not r.is_subtotal
                    and (
                        not r.is_total
                        or bool(re.search(
                            r"^(?:税前利润|除税前溢利|除税前利润|利润总额|净利润|本年利润|年度溢利|profitbefore(?:income)?tax|(?:net)?profitfortheyear)$",
                            normalize_acct_label(r.label),
                        ))
                    )
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=cf_before_wc, components=wc_comps,
                    category="主表内部勾稽", title=cf_before_wc.label, tolerance=tolerance, id_tag="cf_before_wc",
                )
                if chk:
                    checks.append(chk)
            if (
                cf_before_wc and cf_from_ops
                and cf_before_wc.row_idx < cf_from_ops.row_idx < op_net.row_idx
                and cf_before_wc.values.get(cidx) is not None
                and cf_from_ops.values.get(cidx) is not None
            ):
                ops_comps = [(cf_before_wc, 1)] + [
                    (r, 1) for r in rows
                    if cf_before_wc.row_idx < r.row_idx < cf_from_ops.row_idx
                    and not r.is_section_header and not r.is_memo and not r.is_subtotal and not r.is_total
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=cf_from_ops, components=ops_comps,
                    category="主表内部勾稽", title=cf_from_ops.label, tolerance=tolerance, id_tag="cf_from_ops",
                )
                if chk:
                    checks.append(chk)

        for act_name, start_idx, sub_in, sub_out, net_row in (
            ("经营活动", op_start, op_in, op_out, op_net),
            ("投资活动", inv_start, inv_in, inv_out, inv_net),
            ("筹资活动", fin_start, fin_in, fin_out, fin_net),
        ):
            if sub_in and sub_in.values.get(cidx) is not None:
                comps = [
                    (r, 1) for r in rows
                    if start_idx <= r.row_idx < sub_in.row_idx
                    and not r.is_section_header and not r.is_memo and not r.is_subtotal and not r.is_total
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=sub_in, components=comps,
                    category="主表内部勾稽", title=f"{act_name}现金流入小计", tolerance=tolerance, id_tag=f"{act_name}_in",
                )
                if chk:
                    checks.append(chk)
            if sub_out and sub_out.values.get(cidx) is not None:
                o_start = (sub_in.row_idx + 1) if sub_in else start_idx
                comps = [
                    (r, 1) for r in rows
                    if o_start <= r.row_idx < sub_out.row_idx
                    and not r.is_section_header and not r.is_memo and not r.is_subtotal and not r.is_total
                    and r.values.get(cidx) is not None
                ]
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=sub_out, components=comps,
                    category="主表内部勾稽", title=f"{act_name}现金流出小计", tolerance=tolerance, id_tag=f"{act_name}_out",
                )
                if chk:
                    checks.append(chk)
            if net_row and net_row.values.get(cidx) is not None:
                if sub_in and sub_out and sub_in.values.get(cidx) is not None and sub_out.values.get(cidx) is not None:
                    out_v = sub_out.values[cidx]
                    out_sign = 1 if (is_signed or (out_v is not None and out_v < 0)) else -1
                    chk = _sum_check_for_rows(
                        table=table, col=col, total_row=net_row,
                        components=[(sub_in, 1), (sub_out, out_sign)],
                        category="主表内部勾稽", title=f"{act_name}现金流量净额", tolerance=tolerance, id_tag=f"{act_name}_net",
                    )
                    if chk:
                        checks.append(chk)
                else:
                    if act_name == "经营活动" and cf_from_ops and start_idx <= cf_from_ops.row_idx < net_row.row_idx and cf_from_ops.values.get(cidx) is not None:
                        comps = [(cf_from_ops, 1)] + [
                            (r, 1) for r in rows
                            if cf_from_ops.row_idx < r.row_idx < net_row.row_idx
                            and not r.is_section_header and not r.is_memo and not r.is_subtotal and not r.is_total
                            and r.values.get(cidx) is not None
                        ]
                    elif act_name == "经营活动" and cf_before_wc and start_idx <= cf_before_wc.row_idx < net_row.row_idx and cf_before_wc.values.get(cidx) is not None:
                        comps = [(cf_before_wc, 1)] + [
                            (r, 1) for r in rows
                            if cf_before_wc.row_idx < r.row_idx < net_row.row_idx
                            and not r.is_section_header and not r.is_memo and not r.is_subtotal and not r.is_total
                            and r.values.get(cidx) is not None
                        ]
                    else:
                        comps = [
                            (r, 1) for r in rows
                            if start_idx <= r.row_idx < net_row.row_idx
                            and not r.is_section_header and not r.is_memo and not r.is_subtotal and not r.is_total
                            and r.values.get(cidx) is not None
                        ]
                    chk = _sum_check_for_rows(
                        table=table, col=col, total_row=net_row, components=comps,
                        category="主表内部勾稽", title=f"{act_name}现金流量净额(明细加总)", tolerance=tolerance, id_tag=f"{act_name}_net_direct",
                    )
                    if chk:
                        checks.append(chk)

        if net_inc and net_inc.values.get(cidx) is not None:
            comps = []
            for r in (op_net, inv_net, fin_net):
                if r and r.values.get(cidx) is not None:
                    comps.append((r, 1))
            if fx_eff and fx_eff.row_idx < net_inc.row_idx and fx_eff.values.get(cidx) is not None:
                comps.append((fx_eff, 1))
            if len(comps) >= 2:
                chk = _sum_check_for_rows(
                    table=table, col=col, total_row=net_inc, components=comps,
                    category="主表内部勾稽", title="现金及现金等价物净增加额", tolerance=tolerance, id_tag="cf_net_inc",
                )
                if chk:
                    checks.append(chk)

        if close_bal and open_bal and net_inc:
            close_comps = [(open_bal, 1), (net_inc, 1)]
            if (
                fx_eff
                and net_inc.row_idx < fx_eff.row_idx < close_bal.row_idx
                and fx_eff.values.get(cidx) is not None
            ):
                close_comps.append((fx_eff, 1))
                close_title = "期末现金及现金等价物余额=期初+净增加额+汇率影响"
            else:
                close_title = "期末现金及现金等价物余额=期初+净增加额"
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=close_bal,
                components=close_comps,
                category="主表内部勾稽", title=close_title, tolerance=tolerance, id_tag="cf_close",
            )
            if chk:
                checks.append(chk)
    return checks


def _check_equity_changes(table: LogicalTable, tolerance: Decimal) -> list[AuditCheck]:
    checks: list[AuditCheck] = []
    amt_cols = table.amount_columns
    if len(amt_cols) < 2:
        return checks

    # Detect horizontal total / subtotal columns.
    total_eq_col: TableColumn | None = None
    parent_sub_col: TableColumn | None = None
    for c in amt_cols:
        joined = normalize_acct_label(" ".join(c.header_path))
        leaf_n = normalize_acct_label(re.sub(r"(?:\$['’]000|千元|万元|百万元|美元|港元|港币|元|\s)+$", "", to_simplified(c.leaf_header)))
        if c.is_total_col or re.search(r"股东权益合计|所有者权益合计|权益合计|权益总计|总权益|totalequity$|^total$|^总额$|^合计$", leaf_n) or re.search(r"股东权益合计|所有者权益合计|权益合计|权益总计|totalequity$", joined):
            total_eq_col = c
        elif c.is_subtotal_col or re.search(r"归属于母公司.*小计|普通股股东小计|equityattributabletoowners|ordinaryshareholderssub-?total|subtotal", joined):
            parent_sub_col = c
    # If table has a rightmost total col not explicitly tagged, check last col header.
    if total_eq_col is None and amt_cols[-1].is_total_col:
        total_eq_col = amt_cols[-1]

    # Facing-spread right-hand continuation tables (all amount rows unlabeled) lack left-page equity cols;
    # skip parent-subtotal sum and check only total_eq_col == parent_sub_col + mi_cols.
    is_unlabeled_right_spread = all(
        r.raw_label == "" for r in table.rows if not r.is_section_header and r.has_any_amount
    )

    # 1. Horizontal checks per data row.
    if total_eq_col is not None:
        comp_cols = [c for c in amt_cols if c.col_idx < total_eq_col.col_idx]
        if parent_sub_col is not None:
            p_comps = [c for c in amt_cols if c.col_idx < parent_sub_col.col_idx]
            mi_cols = [c for c in amt_cols if parent_sub_col.col_idx < c.col_idx < total_eq_col.col_idx]
        else:
            p_comps = []
            mi_cols = []
        for row in table.rows:
            if row.is_section_header:
                continue
            tot_v = row.values.get(total_eq_col.col_idx)
            if tot_v is None:
                continue
            # Parent subtotal horizontal check (skip on unlabeled right-hand spread continuation pages).
            if parent_sub_col is not None and row.values.get(parent_sub_col.col_idx) is not None and p_comps:
                if not is_unlabeled_right_spread:
                    p_vals = [(c, row.values.get(c.col_idx)) for c in p_comps if row.values.get(c.col_idx) is not None]
                    if p_vals:
                        calc = sum((v for _, v in p_vals), Decimal("0"))
                        ev = [EvidenceRef(row.phys_table_no, row.phys_row_idx, c.col_idx, c.leaf_header, row.raw_cells.get(c.col_idx, ""), v, "component") for c, v in p_vals]
                        ev.append(row_ev(row, parent_sub_col.col_idx, "total"))
                        checks.append(build_numeric_check(
                            level=CheckLevel.L1,
                            category="权益表横向勾稽",
                            statement_or_note=f"{table.statement_type} ({table.table_id})",
                            scope=table.scope,
                            period=format_col_period(total_eq_col),
                            title=f"{row.label} 归母小计(横向)",
                            formula=format_sum_formula([(c.leaf_header, v, 1) for c, v in p_vals]),
                            calculated=calc,
                            disclosed=row.values[parent_sub_col.col_idx],
                            tolerance=tolerance,
                            currency=table.currency,
                            unit=table.unit,
                            evidence=ev,
                            id_parts=(table.table_id, row.row_idx, "eq_h_parent"),
                        ))
                # Total equity == parent subtotal + minority interests.
                t_comps = [(parent_sub_col, row.values[parent_sub_col.col_idx])] + [
                    (c, row.values[c.col_idx]) for c in mi_cols if row.values.get(c.col_idx) is not None
                ]
            else:
                t_comps = [(c, row.values[c.col_idx]) for c in comp_cols if row.values.get(c.col_idx) is not None]
            if len(t_comps) >= 2:
                calc = sum((v for _, v in t_comps), Decimal("0"))
                ev = [EvidenceRef(row.phys_table_no, row.phys_row_idx, c.col_idx, c.leaf_header, row.raw_cells.get(c.col_idx, ""), v, "component") for c, v in t_comps]
                ev.append(row_ev(row, total_eq_col.col_idx, "total"))
                checks.append(build_numeric_check(
                    level=CheckLevel.L1,
                    category="权益表横向勾稽",
                    statement_or_note=f"{table.statement_type} ({table.table_id})",
                    scope=table.scope,
                    period=format_col_period(total_eq_col),
                    title=f"{row.label} 合计(横向)",
                    formula=format_sum_formula([(c.leaf_header, v, 1) for c, v in t_comps]),
                    calculated=calc,
                    disclosed=tot_v,
                    tolerance=tolerance,
                    currency=table.currency,
                    unit=table.unit,
                    evidence=ev,
                    id_parts=(table.table_id, row.row_idx, "eq_h_total"),
                ))

    # 2. Vertical rollforward check: Opening + Movements == Closing per column.
    # Support multi-year stacked equity tables (e.g. 2024 open..close followed by 2025 open..close)
    # by pairing each opening row with the immediately following closing row.
    open_rows = [
        r for r in table.rows
        if not r.is_section_header and re.search(r"1月1日|年初余额|期初余额|balanceat1january|at1january", normalize_acct_label(r.label))
    ]
    close_rows = [
        r for r in table.rows
        if not r.is_section_header and re.search(r"12月31日|年末余额|期末余额|balanceat31december|at31december", normalize_acct_label(r.label))
    ]
    rf_pairs: list[tuple[TableRow, TableRow]] = []
    used_close: set[int] = set()
    for open_r in open_rows:
        next_close = next((cr for cr in close_rows if cr.row_idx > open_r.row_idx and cr.row_idx not in used_close), None)
        if next_close is not None:
            rf_pairs.append((open_r, next_close))
            used_close.add(next_close.row_idx)
    if not rf_pairs and open_rows and close_rows and open_rows[0].row_idx < close_rows[-1].row_idx:
        rf_pairs.append((open_rows[0], close_rows[-1]))

    for pair_idx, (open_r, close_r) in enumerate(rf_pairs):
        between = [
            r for r in table.rows
            if open_r.row_idx < r.row_idx < close_r.row_idx
            and not r.is_section_header
            and not r.is_memo
        ]
        if not between:
            continue
        # Only treat a row as an all-movements summary when it isn't a wrapped label like "本年增减变动金额综合收益总额".
        movement_total_rows = [
            r for r in between
            if re.search(r"增减变动金额|本期增减|本年增减|totalchanges", normalize_acct_label(r.label))
            and not re.search(r"综合收益总额|totalcomprehensive", normalize_acct_label(r.label))
        ]
        tag = f"eq_v_rf_{pair_idx}" if len(rf_pairs) > 1 else "eq_v_rf"
        yr_m = re.search(r"(20\d{2})", close_r.label)
        pair_tag = f"({yr_m.group(1)})" if yr_m and len(rf_pairs) > 1 else ""
        for col in amt_cols:
            cidx = col.col_idx
            ov = open_r.values.get(cidx)
            cv = close_r.values.get(cidx)
            if ov is None or cv is None:
                continue
            if movement_total_rows and movement_total_rows[0].values.get(cidx) is not None:
                mv = movement_total_rows[0]
                comps = [(open_r, 1), (mv, 1)]
            else:
                valid_between = [r for r in between if r.values.get(cidx) is not None]
                if not valid_between:
                    continue
                tci_summary_rows = [
                    r for r in valid_between
                    if re.search(
                        r"^(?:本年|本年度|年度|年内)?(?:综合收益|全面收益|全面收入)(?:[╱/][（(]?开支[)）]?)?总额|"
                        r"^totalcomprehensiveincome",
                        normalize_acct_label(r.label),
                    )
                ]
                # Exclude profit + all OCI rows between profit and each TCI summary row (handles HKEX multi-row OCI).
                tci_excluded_idxs: set[int] = set()
                for tci_r in tci_summary_rows:
                    np_r = next(
                        (
                            r for r in reversed(valid_between)
                            if r.row_idx < tci_r.row_idx
                            and re.search(
                                r"^(?:本年|本年度)?(?:净利润|年度溢利|本年溢利|溢利|利润)|^纯利$|^(?:net)?profitfortheyear$",
                                normalize_acct_label(r.label),
                            )
                        ),
                        None,
                    )
                    if np_r is not None:
                        for r_in in valid_between:
                            if np_r.row_idx <= r_in.row_idx < tci_r.row_idx:
                                tci_excluded_idxs.add(r_in.row_idx)
                        tci_comps = [
                            (r_in, 1) for r_in in valid_between
                            if np_r.row_idx <= r_in.row_idx < tci_r.row_idx
                        ]
                        if len(tci_comps) >= 2 and tci_r.values.get(cidx) is not None:
                            tci_chk = _sum_check_for_rows(
                                table=table, col=col, total_row=tci_r, components=tci_comps,
                                category="权益表纵向勾稽",
                                title=f"{col.leaf_header or col.col_idx} {tci_r.label[:14]}小计",
                                tolerance=tolerance, id_tag=f"{tag}_tci_{tci_r.row_idx}",
                            )
                            if tci_chk:
                                checks.append(tci_chk)
                min_ind = min(r.indent for r in valid_between)
                top_between = []
                in_profit_dist = False
                profit_dist_ind = 0
                for r in valid_between:
                    if r.row_idx in tci_excluded_idxs:
                        continue
                    rn = normalize_acct_label(r.label)
                    if any(
                        0 < tci_r.row_idx - r.row_idx <= 3
                        for tci_r in tci_summary_rows
                    ) and re.search(
                        r"^(?:本年)?净利润$|^(?:本年)?年度溢利$|^本年利润$|^其他综合收益|^(?:net)?profitfortheyear$|^othercomprehensiveincome",
                        rn,
                    ):
                        continue
                    is_pd_child = bool(re.search(r"^(?:提取盈余公积|提取一般风险准备|对股东|对所有者|其他利润分配|appropriation)", rn))
                    if is_pd_child and in_profit_dist:
                        continue
                    if re.search(r"^利润分配$|profitdistribution", rn):
                        in_profit_dist = True
                        profit_dist_ind = r.indent
                        top_between.append(r)
                        continue
                    if in_profit_dist and r.indent <= profit_dist_ind and not is_pd_child:
                        in_profit_dist = False
                    if r.indent > min_ind + 40 and any(
                        re.search(r"综合收益总额|利润分配|所有者投入|与所有者", normalize_acct_label(p.label))
                        and p.indent + 40 < r.indent and p.row_idx < r.row_idx
                        for p in valid_between
                    ):
                        continue
                    top_between.append(r)
                comps = [(open_r, 1)] + [(r, 1) for r in top_between]
            chk = _sum_check_for_rows(
                table=table, col=col, total_row=close_r, components=comps,
                category="权益表纵向勾稽",
                title=f"{col.leaf_header or col.col_idx} 年初+变动=年末{pair_tag}",
                tolerance=tolerance, id_tag=tag,
            )
            if chk:
                checks.append(chk)
    return checks


def run_l1_checks(
    structure: DocumentStructure,
    *,
    tolerance: Decimal = Decimal("1"),
) -> list[AuditCheck]:
    """Run deterministic L1 checks across all main statements."""
    checks: list[AuditCheck] = []
    for table in structure.main_tables:
        if table.statement_type == "资产负债表":
            checks.extend(_check_balance_sheet(table, tolerance))
        elif table.statement_type in {"利润表", "全面收益表"}:
            checks.extend(_check_income_statement(table, tolerance))
        elif table.statement_type == "现金流量表":
            checks.extend(_check_cash_flow(table, tolerance))
        elif table.statement_type == "股东权益变动表":
            checks.extend(_check_equity_changes(table, tolerance))
    return checks
