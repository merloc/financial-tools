"""Report layouts and accounting relations for non-Xinhua issuers.

Each adapter only describes headings, labels and rules. The extraction and
evaluation path is shared, and never uses template amounts as evidence.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from report_profiles import money_defaults_for_company, profile_for_company


def normalized(value):
    return re.sub(r"\s+", "", value).replace("（续）", "").replace("（續）", "")


NUMERIC = re.compile(r"(?:\(?-?\d[\d,]*(?:\.\d+)?\)?|[－–—―-]|不适用|不適用|/)")
MOVEMENT_REVIEW_THRESHOLD = Decimal("1")
MOVEMENT_ENGINE = "同比变动筛查"
NOTE_REFERENCE = re.compile(r"\d{1,2}(?:\(\d{1,2}\))?(?:(?:/|,)\d{1,2}(?:\(\d{1,2}\))?)*")
PERIOD_HEADER = re.compile(r"(?:截至)?20\d{2}年|\d{1,2}月\d{1,2}日|止年度")


def decimal(token):
    if token in ("不适用", "不適用", "/"):
        return None
    if token in ("－", "–", "—", "―", "-"):
        return Decimal(0)
    if token.startswith("(") and token.endswith(")"):
        token = "-" + token[1:-1]
    try:
        return Decimal(token.replace(",", ""))
    except InvalidOperation:
        return None


def rule(code, description, target, *inputs):
    return (code, description, target, inputs)


CHINA_RULES = {
    "资产负债表": [
        rule("BS01", "资产总计 = 负债合计 + 股东权益合计", "资产总计", "负债合计", "股东权益合计"),
        rule("BS02", "资产总计 = 负债及股东权益总计", "资产总计", "负债及股东权益总计"),
        rule("BS03", "股东权益合计 = 归母权益 + 少数股东权益", "股东权益合计", "归属于母公司股东的股东权益合计", "少数股东权益"),
        rule("BS06", "所有者权益合计 = 权益构成项目之和", "股东权益合计", "实收资本（或股本）", "资本公积", "其他综合收益", "盈余公积", "一般风险准备", "未分配利润", "其他权益工具", "少数股东权益"),
    ],
    "利润表": [
        rule("PL01", "营业利润 = 营业收入 + 营业支出", "三、营业利润", "一、营业收入", "二、营业支出"),
        rule("PL02", "利润总额 = 营业利润 + 营业外收入 - 营业外支出", "四、利润总额", "三、营业利润", "加：营业外收入", "减：营业外支出"),
        rule("PL03", "净利润 = 利润总额 - 所得税费用", "五、净利润", "四、利润总额", "减：所得税费用"),
        rule("PL04", "综合收益总额 = 净利润 + 其他综合收益", "八、综合收益总额", "五、净利润", "七、其他综合收益的税后净额"),
        rule("PL05", "净利润 = 归母净利润 + 少数股东损益", "五、净利润", "归属于母公司股东的净利润", "少数股东损益"),
        rule("PL06", "净利润 = 持续经营净利润 + 终止经营净利润", "五、净利润", "持续经营净利润", "终止经营净利润"),
        rule("PL07", "其他综合收益税后净额 = 可重分类 + 不可重分类项目", "七、其他综合收益的税后净额", "以后将重分类进损益的其他综合收益", "以后不能重分类进损益的其他综合收益"),
    ],
    "现金流量表": [
        rule("CF01", "经营活动净额 = 经营流入小计 + 经营流出小计", "经营活动产生的现金流量净额", "经营活动现金流入小计", "经营活动现金流出小计"),
        rule("CF02", "投资活动净额 = 投资流入小计 + 投资流出小计", "投资活动产生的现金流量净额", "投资活动现金流入小计", "投资活动现金流出小计"),
        rule("CF03", "筹资活动净额 = 筹资流入小计 + 筹资流出小计", "筹资活动产生的现金流量净额", "筹资活动现金流入小计", "筹资活动现金流出小计"),
        rule("CF04", "现金净变动 = 三类活动净额 + 汇率影响", "现金净变动", "经营活动产生的现金流量净额", "投资活动产生的现金流量净额", "筹资活动产生的现金流量净额", "汇率影响"),
        rule("CF05", "期末现金 = 期初现金 + 现金净变动", "期末现金", "期初现金", "现金净变动"),
    ],
}

CHINA_ALIASES = {
    "现金净变动": ("五、现金及现金等价物净增加额", "五、现金及现金等价物净增加/（减少）额", "五、现金及现金等价物净增加/（ⲹ少）额"),
    "实收资本（或股本）": ("实收资本（或股本）", "实收资本", "股本"),
    "期初现金": ("加：期初现金及现金等价物余额",),
    "期末现金": ("六、期末现金及现金等价物余额",),
    "汇率影响": ("四、汇率变动对现金及现金等价物的影响",),
}

AIA_RULES = {
    "资产负债表": [
        rule("BS01", "总资产 = 总负债 + 总权益", "總資產", "總負債", "總權益"),
        rule("BS02", "总资产 = 总负债及权益", "總資產", "總負債及權益"),
        rule("BS03", "总权益 = 股东权益 + 非控股权益", "總權益", "友邦保險控股有限公司股東", "非控股權益"),
    ],
    "收入表": [
        rule("IS01", "保险服务业绩 = 保险收益 + 服务开支 + 再保险开支", "保險服務業績", "保險收益", "保險服務開支", "所持再保險合約的開支淨額"),
        rule("IS02", "投资回报 = 利息收益 + 其他投资回报 - 减值", "投資回報", "並非按公平值計入損益的金融資產", "按公平值計入損益的金融資產", "其他投資回報", "金融資產的減值虧損淨額"),
        rule("IS03", "投资业绩净额 = 投资回报及保险财务项目之和", "投資業績淨額", "投資回報", "保險合約的財務開支淨額", "所持再保險合約的財務收入淨額", "投資合約負債的變動", "合併投資基金第三方權益的變動"),
        rule("IS04", "税前溢利 = 联营公司溢利前溢利 + 联营公司溢利", "稅前溢利", "分佔聯營公司及合資公司溢利前溢利", "分佔聯營公司及合資公司溢利"),
        rule("IS05", "纯利 = 税前溢利 + 税项开支", "純利", "稅前溢利", "稅項開支"),
        rule("IS06", "纯利 = 股东应占纯利 + 非控股权益应占纯利", "純利", "友邦保險控股有限公司股東", "非控股權益"),
    ],
    "全面收入表": [
        rule("CI01", "全面收入 = 纯利 + 其他全面收入", "全面收入總額", "純利", "其他全面收入/（開支）總額"),
        rule("CI02", "全面收入 = 股东应占 + 非控股权益应占", "全面收入總額", "友邦保險控股有限公司股東", "非控股權益"),
    ],
    "现金流量表": [
        rule("CF01", "现金净变动 = 经营 + 投资 + 融资现金流", "現金及現金等價物增加/（減少）淨額", "經營活動提供的現金淨額", "投資活動使用的現金淨額", "融資活動使用的現金淨額"),
        rule("CF02", "年末现金 = 年初现金 + 净变动 + 汇率影响", "財政年末的現金及現金等價物", "財政年初的現金及現金等價物", "現金及現金等價物增加/（減少）淨額", "匯率變動對現金及現金等價物的影響"),
        rule("CF03", "现金流量表现金 = 财务状况表现金 + 银行透支", "合併現金流量表的現金及現金等價物", "合併財務狀況表的現金及現金等價物", "銀行透支"),
    ],
}

PROFILES = {
    "中国人寿": {"rules": CHINA_RULES, "aliases": CHINA_ALIASES},
    "友邦保险": {"rules": AIA_RULES, "aliases": {}},
}


def heading(page, profile):
    lines = [normalized(line) for line in (page.get("raw") or page.get("text", "")).splitlines() if normalized(line)]
    for index, line in enumerate(lines[:12]):
        if profile == "中国人寿":
            match = re.fullmatch(r"20\d{2}(?:年12月31日|年度)(合并|公司)(资产负债表|利润表|现金流量表|股东权益变动表)", line)
            if match:
                return match.group(2), match.group(1), line
        else:
            aia = {"合併收入表": "收入表", "合併全面收入表": "全面收入表", "合併財務狀況表": "资产负债表", "合併權益變動表": "权益变动表", "合併現金流量表": "现金流量表", "合併財務報表附註及重大會計政策資料": "财务报表附注"}
            if line in aia and index <= 2 and (line == "合併財務報表附註及重大會計政策資料" or "百萬美元" in lines[index + 1:index + 3]):
                return aia[line], "合并", line
    return None


def columns_for(section):
    if section["name"] in ("股东权益变动表", "权益变动表", "财务报表附注"):
        return []
    first_page = section["pages"][0]
    lines = [normalized(line) for line in (first_page.get("raw") or first_page.get("text", "")).splitlines() if normalized(line)]
    title_pos = next((i for i, line in enumerate(lines) if line.startswith(normalized(section["title"]))), 0)
    header = lines[title_pos + 1:title_pos + 35]
    years = re.findall(r"(20\d{2})年", "\n".join(header))
    if section["profile"] == "友邦保险":
        years = list(dict.fromkeys(years))[:2]
    elif section["name"] != "资产负债表":
        years = list(dict.fromkeys(years))
    if len(years) > 4:
        years = years[:4]
    if section["profile"] == "中国人寿" and section["name"] == "资产负债表" and len(years) == 4 and years[-1] == years[-2]:
        years[-1] += "年初"
    columns = [{"scope": section["scope"], "period": year} for year in years]
    if section["profile"] == "中国人寿" and len(columns) > 1 and any(
        "已重述" in line for line in header
    ):
        # The current period is separate from the marked comparative periods.
        if sum("已重述" in line for line in header) == len(columns) - 1:
            for index, column in enumerate(columns):
                column["restated"] = index > 0
    return columns


def discover(pages, profile):
    sections = []
    last = None
    for page in pages:
        found = heading(page, profile)
        if not found:
            continue
        name, scope, title = found
        key = (name, scope)
        if last is None or last["key"] != key:
            last = {"key": key, "name": name, "scope": scope, "title": title, "profile": profile, "pages": []}
            sections.append(last)
        last["pages"].append(page)
    for section in sections:
        section["columns"] = columns_for(section)
    return sections


def row_at(section, labels):
    labels = (labels,) if isinstance(labels, str) else labels
    width = len(section["columns"])
    if width < 2:
        return None
    matches = []
    for page in section["pages"]:
        lines = [line.strip() for line in (page.get("raw") or page.get("text", "")).splitlines() if line.strip()]
        for i in range(len(lines)):
            for span in (1, 2, 3):
                if i + span > len(lines) or normalized("".join(lines[i:i + span])) not in [normalized(label) for label in labels]:
                    continue
                tokens = []
                for line in lines[i + span:i + span + width + 3]:
                    value = normalized(line)
                    if NUMERIC.fullmatch(value):
                        tokens.append(value)
                    elif tokens:
                        break
                    else:
                        break
                if len(tokens) not in (width, width + 1):
                    continue
                tokens = tokens[-width:]
                parsed = [decimal(token) for token in tokens]
                if any(value is None and token not in ("不适用", "不適用", "/") for value, token in zip(parsed, tokens)):
                    continue
                matches.append({"label": "".join(lines[i:i + span]), "values": parsed, "tokens": tokens, "page": page["page"], "text": "".join(lines[i:i + span]) + "  " + "  ".join(tokens), "confidence": page["confidence"], "method": page["method"]})
                break
    return matches[-1] if matches and labels == "股东权益合计" else (matches[0] if matches else None)


def movement_checks(section, source, columns, currency="", unit=""):
    """Flag any comparable statement row with an absolute change above 100%."""
    results = []
    width = len(columns)
    pairs = []
    for left, right in zip(range(width), range(1, width)):
        first, second = columns[left], columns[right]
        first_year, second_year = str(first["period"]), str(second["period"])
        if first["scope"] != second["scope"] or not all(
            re.fullmatch(r"20\d{2}", year) for year in (first_year, second_year)
        ):
            continue
        if int(first_year) - int(second_year) == 1:
            pairs.append((left, right))
        elif int(second_year) - int(first_year) == 1:
            pairs.append((right, left))
    if not pairs:
        return results
    seen = set()
    for page in section["pages"]:
        lines = [line.strip() for line in (page.get("raw") or page.get("text", "")).splitlines() if line.strip()]
        skip_until = 0
        for index in range(len(lines)):
            if index < skip_until:
                continue
            for span in (1, 2, 3):
                if index + span > len(lines):
                    continue
                label_parts = lines[index:index + span]
                if any(
                    NUMERIC.fullmatch(normalized(part)) or NOTE_REFERENCE.fullmatch(normalized(part))
                    or PERIOD_HEADER.match(normalized(part))
                    for part in label_parts
                ) or any(part.endswith(("：", ":")) for part in label_parts[:-1]):
                    break
                label = "".join(label_parts)
                tokens = []
                start = index + span
                if start < len(lines):
                    reference = normalized(lines[start])
                    if NOTE_REFERENCE.fullmatch(reference) and not NUMERIC.fullmatch(reference):
                        start += 1
                for line in lines[start:start + width + 2]:
                    token = normalized(line)
                    if not NUMERIC.fullmatch(token):
                        break
                    tokens.append(token)
                if len(tokens) != width and not (
                    start == index + span and len(tokens) == width + 1 and NOTE_REFERENCE.fullmatch(tokens[0])
                ):
                    continue
                tokens = tokens[-width:]
                values = [decimal(token) for token in tokens]
                for current_index, prior_index in pairs:
                    current_column, prior_column = columns[current_index], columns[prior_index]
                    current_year, prior_year = current_column["period"], prior_column["period"]
                    current, prior = values[current_index], values[prior_index]
                    if current is None or prior in (None, 0) or abs(current - prior) <= abs(prior) * MOVEMENT_REVIEW_THRESHOLD:
                        continue
                    key = (page["page"], label, current_column["scope"], current_year, prior_year)
                    if key in seen:
                        continue
                    seen.add(key)
                    change = (current - prior) / abs(prior)
                    percentage = f"{change:.1%}"
                    if percentage in ("100.0%", "-100.0%"):
                        percentage = f"{change:.26%}".rstrip("%").rstrip("0") + "%"
                    evidence = [
                        {"page": page["page"], "text": label + "  " + tokens[i], "value": tokens[i], "confidence": page["confidence"], "method": page["method"], "table": section["name"], "label": label, "period": columns[i]["period"]}
                        for i in (current_index, prior_index)
                    ]
                    results.append({
                        "id": f"VAR-{section['name']}-{current_column['scope']}-{page['page']}-{len(results) + 1}-{current_year}",
                        "category": section["name"], "scope": f"{current_column['scope']} {current_year}/{prior_year}",
                        "description": f"{label}同比变动 {percentage}，绝对值超过 100%", "formula": "(本期数 - 上期数) / |上期数|",
                        "template_calculated": "", "template_disclosed": "", "template_status": "",
                        "template_note": "同比变动待复核", "severity": "中", "calculated": percentage,
                        "arithmetic_difference": "", "status": "待人工复核", "source_id": source["id"],
                        "source_name": source["name"], "evidence": evidence, "evidence_count": len(evidence),
                        "confidence": page["confidence"], "review": None, "disclosed": str(current),
                        "engine": MOVEMENT_ENGINE, "currency": currency, "unit": unit,
                    })
                skip_until = start + width
                break
    return results


def analyze(pages, source, meta, terminology=None):
    registered = profile_for_company(meta.get("company", ""))
    profile = registered.key if registered and registered.engine == "structured_adapter" else ""
    if profile not in PROFILES:
        return [], []
    config = PROFILES[profile]
    currency, unit = money_defaults_for_company(profile)
    sections = discover(pages, profile)
    catalog = [{"name": section["name"], "pages": [p["page"] for p in section["pages"]], "years": list(dict.fromkeys(c["period"] for c in section["columns"])), "scopes": [section["scope"]], "columns": section["columns"], "currency": currency, "unit": unit, "auto": section["name"] in config["rules"]} for section in sections]
    results = []
    for section in sections:
        checks = config["rules"].get(section["name"], [])
        labels = {label for _, _, target, inputs in checks for label in (target, *inputs)}
        rows = {}
        for label in labels:
            variants = config["aliases"].get(label, label)
            if isinstance(variants, str):
                variants = (variants,)
            if terminology:
                variants = (*variants, *terminology.aliases_for(label, section["name"], meta.get("industry")))
            rows[label] = row_at(section, variants)
        for code, description, target, inputs in checks:
            if code == "BS06":
                inputs = tuple(label for label in inputs if rows.get(label) is not None)
                if len(inputs) < 3 or rows.get(target) is None:
                    continue
            if rows[target] is None or any(rows[label] is None for label in inputs):
                continue
            relevant = [*(rows[label] for label in inputs), rows[target]]
            for index, column in enumerate(section["columns"]):
                values = [row["values"][index] for row in relevant]
                if any(value is None for value in values):
                    continue
                calculated = sum(values[:-1], Decimal(0))
                disclosed = values[-1]
                difference = calculated - disclosed
                confidence = min(row["confidence"] for row in relevant)
                status = "待人工复核" if confidence < 0.8 else "一致" if abs(difference) <= Decimal(1) else "不一致"
                evidence = [{"page": row["page"], "text": row["text"], "value": row["tokens"][index], "confidence": row["confidence"], "method": row["method"], "table": section["name"], "label": row["label"]} for row in relevant]
                results.append({"id": code + "-" + column["scope"] + column["period"], "category": section["name"], "scope": column["scope"] + " " + column["period"], "description": description, "formula": " + ".join(inputs), "template_calculated": "", "template_disclosed": "", "template_status": "", "template_note": "", "severity": "中" if status == "不一致" else "—", "calculated": str(calculated), "arithmetic_difference": str(difference), "status": status, "source_id": source["id"], "source_name": source["name"], "evidence": evidence, "evidence_count": len(evidence), "confidence": confidence, "review": None, "disclosed": str(disclosed), "engine": "自动筛查", "currency": currency, "unit": unit})
        if section["columns"]:
            results.extend(movement_checks(section, source, section["columns"], currency, unit))
    return catalog, results
