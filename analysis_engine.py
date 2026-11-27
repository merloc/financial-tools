"""Discover statement sections and reconcile values from their own columns."""
from __future__ import annotations

import re
from decimal import Decimal
from report_adapters import movement_checks
from audit_core.extraction.amounts import detect_currency_unit

TABLE_TITLES = {
    "合并及公司资产负债表": "资产负债表",
    "合并及公司利润表": "利润表",
    "合并及公司现金流量表": "现金流量表",
    "合并股东权益变动表": "合并股东权益变动表",
    "公司股东权益变动表": "公司股东权益变动表",
}
VALUE = re.compile(r"(?:\(?-?\d[\d,]*(?:\.\d+)?\)?|[－–—―-]|/)")


def clean(text):
    return re.sub(r"\s+", "", text)


def parse_value(text):
    if text == "/":
        return None
    if text in "－–—―-":
        return Decimal(0)
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return Decimal(text.replace(",", ""))
    except Exception:
        return None


def discover(pages):
    sections = []
    current = None
    notes = None
    for page in pages:
        lines = [clean(line) for line in (page.get("raw") or page.get("text", "")).splitlines() if clean(line)]
        title = next((line for line in lines[:22] if line in TABLE_TITLES or line == "财务报表附注"), None)
        if title:
            current = None
            if title in TABLE_TITLES:
                header = "\n".join(lines[:35])
                years = list(dict.fromkeys(re.findall(r"20\d{2}(?=年|年度)", header)))[:2]
                if years:
                    currency, unit = detect_currency_unit(header)
                    current = {"name": TABLE_TITLES[title], "title": title, "pages": [], "years": years,
                               "scopes": ["合并", "公司"] if "合并及公司" in title else ["合并" if title.startswith("合并") else "公司"],
                               "currency": currency, "unit": unit}
                    sections.append(current)
            elif title == "财务报表附注" and notes is None:
                notes = {"name": "财务报表附注", "title": title, "pages": [], "years": [], "scopes": []}
                sections.append(notes)
        if current:
            current["pages"].append(page)
            if not current.get("currency") or not current.get("unit"):
                currency, unit = detect_currency_unit("\n".join(lines[:35]))
                current["currency"] = current.get("currency") or currency
                current["unit"] = current.get("unit") or unit
            if "股东权益变动表" in current["name"]:
                for year in re.findall(r"(20\d{2})年12月31日止年度", page.get("raw") or page.get("text", "")):
                    if year not in current["years"]:
                        current["years"].append(year)
        elif notes and not title:
            notes["pages"].append(page)
    return sections


def row_at(section, label):
    """Read a named row only when four adjacent disclosure columns are present."""
    labels = (label,) if isinstance(label, str) else label
    expected_columns = len(section.get("scopes") or []) * len(section.get("years") or [])
    if expected_columns < 1:
        return None
    matches = []
    for page in section["pages"]:
        lines = [line.strip() for line in (page.get("raw") or page.get("text", "")).splitlines() if line.strip()]
        for i, line in enumerate(lines):
            end = None
            matched = next((candidate for candidate in labels if clean(line) == clean(candidate)), None)
            if matched:
                end = i + 1
            elif i + 1 < len(lines) and (matched := next((candidate for candidate in labels if clean(line + lines[i + 1]) == clean(candidate)), None)):
                end = i + 2
            elif i + 2 < len(lines) and (matched := next((candidate for candidate in labels if clean(line + lines[i + 1] + lines[i + 2]) == clean(candidate)), None)):
                end = i + 3
            if end is None:
                continue
            tokens = []
            raw = []
            for next_line in lines[end:end + 8]:
                compact = clean(next_line)
                if VALUE.fullmatch(compact):
                    tokens.append(compact)
                    raw.append(next_line)
                elif tokens:
                    break
                else:
                    break
            if len(tokens) not in (expected_columns, expected_columns + 1):
                continue
            values = tokens[-expected_columns:]
            parsed = [parse_value(token) for token in values]
            if any(value is None and token != "/" for value, token in zip(parsed, values)):
                continue
            matches.append({"label": matched, "values": parsed, "tokens": values, "page": page["page"], "text": matched + "  " + "  ".join(raw), "confidence": page["confidence"], "method": page["method"]})
    if "股东权益合计" in labels:
        return matches[-1] if matches else None
    return matches[0] if matches else None


CHECKS = {
    "资产负债表": [
        ("BS01", "资产总计 = 负债合计 + 股东权益合计", "资产总计", ["负债合计", "股东权益合计"]),
        ("BS02", "资产总计 = 负债及股东权益总计", "资产总计", ["负债及股东权益总计"]),
        ("BS03", "股东权益合计 = 母公司股东权益 + 少数股东权益", "股东权益合计", ["归属于母公司股东的股东权益合计", "少数股东权益"]),
        ("BS04", "资产总计 = 各资产项目之和", "资产总计", ["货币资金", "衍生金融资产", "买入返售金融资产", "其他应收款", "定期存款", "交易性金融资产", "债权投资", "其他债权投资", "其他权益工具投资", "分出再保险合同资产", "长期股权投资", "存出资本保证金", "投资性房地产", "固定资产", "在建工程", "使用权资产", "无形资产", "递延所得税资产", "其他资产"]),
        ("BS05", "负债合计 = 各负债项目之和", "负债合计", ["交易性金融负债", "衍生金融负债", "卖出回购金融资产款", "预收保费", "应付手续费及佣金", "应付职工薪酬", "应交税费", "其他应付款", "保险合同负债", "应付债券", "租赁负债", "递延收益", "递延所得税负债", "其他负债"]),
        ("BS06", "所有者权益合计 = 权益构成项目之和", "股东权益合计", ["实收资本（或股本）", "资本公积", "其他综合收益", "盈余公积", "一般风险准备", "未分配利润", "其他权益工具", "少数股东权益"]),
    ],
    "利润表": [
        ("PL01", "营业利润 = 营业收入 + 营业支出", "三、营业利润", ["一、营业收入", "二、营业支出"]),
        ("PL02", "利润总额 = 营业利润 + 营业外收入 - 营业外支出", "四、利润总额", ["三、营业利润", "加：营业外收入", "减：营业外支出"]),
        ("PL03", "净利润 = 利润总额 - 所得税费用", "五、净利润", ["四、利润总额", "减：所得税费用"]),
        ("PL04", "综合收益总额 = 净利润 + 其他综合收益", "七、综合收益总额", ["五、净利润", "六、其他综合收益的税后净额"]),
        ("PL05", "净利润 = 归母净利润 + 少数股东损益", "五、净利润", ["归属于母公司股东的净利润", "少数股东损益"]),
        ("PL06", "净利润 = 持续经营净利润 + 终止经营净利润", "五、净利润", ["持续经营净利润", "终止经营净利润"]),
        ("PL07", "其他综合收益税后净额 = 可重分类 + 不可重分类项目", "六、其他综合收益的税后净额", ["以后将重分类进损益的其他综合收益", "以后不能重分类进损益的其他综合收益"]),
    ],
    "现金流量表": [
        ("CF01", "经营活动净额 = 经营流入小计 + 经营流出小计", "经营活动产生的现金流量净额", ["经营活动现金流入小计", "经营活动现金流出小计"]),
        ("CF02", "投资活动净额 = 投资流入小计 + 投资流出小计", "投资活动产生的现金流量净额", ["投资活动现金流入小计", "投资活动现金流出小计"]),
        ("CF03", "筹资活动净额 = 筹资流入小计 + 筹资流出小计", "筹资活动产生的现金流量净额", ["筹资活动现金流入小计", "筹资活动现金流出小计"]),
        ("CF04", "现金净增加额 = 三类活动净额 + 汇率影响", "五、现金及现金等价物净增加额", ["经营活动产生的现金流量净额", "投资活动产生的现金流量净额", "筹资活动产生的现金流量净额", "四、汇率变动对现金及现金等价物的影响额"]),
        ("CF05", "年末现金 = 年初现金 + 现金净增加额", "六、年末现金及现金等价物余额", ["加：年初现金及现金等价物余额", "五、现金及现金等价物净增加额"]),
    ],
}


def analyze(pages, source, meta, terminology=None):
    sections = discover(pages)
    catalog = [{"name": section["name"], "pages": [p["page"] for p in section["pages"]],
                "years": section["years"], "scopes": section["scopes"],
                "currency": section.get("currency", ""), "unit": section.get("unit", ""),
                "auto": bool(CHECKS.get(section["name"]))} for section in sections]
    results = []
    for section in sections:
        checks = CHECKS.get(section["name"], [])
        labels = {label for _, _, target, inputs in checks for label in [target, *inputs]}
        rows = {}
        for label in labels:
            variants = ("实收资本（或股本）", "实收资本", "股本") if label == "实收资本（或股本）" else (label,)
            if terminology:
                variants += terminology.aliases_for(label, section["name"], meta.get("industry"))
            rows[label] = row_at(section, variants)
        for rule_id, description, target, inputs in checks:
            if rule_id == "BS06":
                inputs = [label for label in inputs if rows.get(label) is not None]
                if len(inputs) < 3 or rows.get(target) is None:
                    continue
            columns = [(s, y) for s in section["scopes"] for y in section["years"]] if section["years"] else []
            for col, (scope, year) in enumerate(columns):
                if col >= 4:
                    continue
                operands = [rows.get(label) for label in inputs]
                disclosed = rows.get(target)
                if not disclosed or any(row is None for row in operands):
                    continue
                relevant = [*operands, disclosed]
                values = [row["values"][col] for row in relevant]
                if any(value is None for value in values):
                    continue
                calculated = sum(values[:-1], Decimal(0))
                difference = calculated - values[-1]
                confidence = min(row["confidence"] for row in relevant)
                status = "待人工复核" if confidence < 0.8 else ("一致" if abs(difference) <= Decimal(1) else "不一致")
                evidence = [{"page": row["page"], "text": row["text"], "value": row["tokens"][col], "confidence": row["confidence"], "method": row["method"], "table": section["name"], "label": row["label"]} for row in relevant]
                results.append({"id": rule_id + "-" + scope + year, "category": section["name"], "scope": scope + " " + year, "description": description, "formula": " + ".join(inputs), "template_calculated": "", "template_disclosed": "", "template_status": "", "template_note": "", "severity": "中" if status == "不一致" else "—", "calculated": str(calculated), "arithmetic_difference": str(difference), "status": status, "source_id": source["id"], "source_name": source["name"], "evidence": evidence, "evidence_count": len(evidence), "confidence": confidence, "review": None, "disclosed": str(values[-1]), "engine": "自动筛查", "currency": section.get("currency", ""), "unit": section.get("unit", "")})
        if checks:
            columns = [{"scope": scope, "period": year} for scope in section["scopes"] for year in section["years"]]
            results.extend(movement_checks(section, source, columns, section.get("currency", ""), section.get("unit", "")))
    return catalog, results
