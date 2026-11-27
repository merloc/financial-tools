"""Report layouts and accounting relations for non-Xinhua issuers.

Each adapter only describes headings, labels and rules. The extraction and
evaluation path is shared, and never uses template amounts as evidence.
"""
from __future__ import annotations

import json
import os
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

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


ADAPTER_RULES_PATH = Path(os.environ.get(
    "ANNUAL_CHECK_ADAPTER_RULES",
    Path(__file__).resolve().parent / "config" / "report_adapter_rules.json",
))


def _normalize_rule(rule, statement):
    if not isinstance(rule, dict) or set(rule) != {"id", "description", "target", "inputs"}:
        raise ValueError(f"{statement} rule schema invalid: {rule!r}")
    rule_id = str(rule["id"] or "").strip()
    description = str(rule["description"] or "").strip()
    target = str(rule["target"] or "").strip()
    inputs = rule["inputs"]
    if not rule_id or not description or not target or not isinstance(inputs, list):
        raise ValueError(f"{statement} rule missing fields: {rule!r}")
    if not inputs or any(not isinstance(item, str) or not item.strip() for item in inputs):
        raise ValueError(f"{statement} rule inputs invalid: {rule!r}")
    return rule_id, description, target, tuple(item.strip() for item in inputs)


def load_adapter_profiles(path=None):
    """Load known issuer adapters from an independent JSON registry."""
    source = Path(path or ADAPTER_RULES_PATH)
    data = json.loads(source.read_text(encoding="utf-8-sig"))
    if data.get("schema_version") != 1 or not isinstance(data.get("profiles"), list):
        raise ValueError("adapter rules schema invalid")
    profiles = {}
    for raw in data["profiles"]:
        if not isinstance(raw, dict):
            raise ValueError("adapter profile must be an object")
        key = str(raw.get("key") or "").strip()
        if not key or key in profiles:
            raise ValueError(f"invalid or duplicate adapter profile: {key}")
        discovery = raw.get("discovery")
        if not isinstance(discovery, dict) or discovery.get("mode") not in ("regex", "exact", "xinhua_legacy"):
            raise ValueError(f"{key} discovery schema invalid")
        if discovery["mode"] == "regex" and not discovery.get("pattern"):
            raise ValueError(f"{key} regex discovery missing pattern")
        if discovery["mode"] == "exact" and not isinstance(discovery.get("headings"), dict):
            raise ValueError(f"{key} exact discovery missing headings")
        if discovery["mode"] == "xinhua_legacy" and not isinstance(discovery.get("titles"), dict):
            raise ValueError(f"{key} legacy discovery missing titles")
        column_policy = str(raw.get("column_policy") or "")
        if not column_policy:
            raise ValueError(f"{key} column_policy missing")
        aliases = raw.get("aliases")
        if not isinstance(aliases, dict):
            raise ValueError(f"{key} aliases must be an object")
        normalized_aliases = {}
        for label, values in aliases.items():
            if not isinstance(values, list) or not values or any(
                    not isinstance(value, str) or not value.strip() for value in values):
                raise ValueError(f"{key} alias invalid: {label}")
            normalized_aliases[str(label)] = tuple(value.strip() for value in values)
        rules = raw.get("rules")
        if not isinstance(rules, dict) or not rules:
            raise ValueError(f"{key} rules must be a non-empty object")
        normalized_rules = {}
        seen_ids = set()
        for statement, checks in rules.items():
            if not statement or not isinstance(checks, list) or not checks:
                raise ValueError(f"{key} statement rules invalid: {statement}")
            normalized = []
            for check in checks:
                item = _normalize_rule(check, statement)
                if item[0] in seen_ids:
                    raise ValueError(f"{key} duplicate rule id: {item[0]}")
                seen_ids.add(item[0])
                normalized.append(item)
            normalized_rules[str(statement)] = tuple(normalized)
        profiles[key] = {
            "discovery": dict(discovery),
            "column_policy": column_policy,
            "aliases": normalized_aliases,
            "rules": normalized_rules,
        }
    return profiles


PROFILES = load_adapter_profiles()
CHINA_RULES = PROFILES["中国人寿"]["rules"]
CHINA_ALIASES = PROFILES["中国人寿"]["aliases"]
AIA_RULES = PROFILES["友邦保险"]["rules"]

def heading(page, profile):
    config = PROFILES.get(profile)
    if not config:
        return None
    spec = config["discovery"]
    lines = [normalized(line) for line in (page.get("raw") or page.get("text", "")).splitlines() if normalized(line)]
    max_line = int(spec.get("max_line", 12))
    for index, line in enumerate(lines[:max_line + 1]):
        if spec["mode"] == "regex":
            match = re.fullmatch(spec["pattern"], line)
            if match:
                return match.group(int(spec["name_group"])), match.group(int(spec["scope_group"])), line
        else:
            name = spec["headings"].get(line)
            if name is None:
                continue
            required = spec.get("require_measure")
            context = lines[index + 1:index + 1 + int(spec.get("context_lines", 2))]
            if required and line not in spec.get("exempt_context_headings", []) and required not in context:
                continue
            return name, str(spec.get("scope") or "合并"), line
    return None


def columns_for(section):
    if section["name"] in ("股东权益变动表", "权益变动表", "财务报表附注"):
        return []
    first_page = section["pages"][0]
    lines = [normalized(line) for line in (first_page.get("raw") or first_page.get("text", "")).splitlines() if normalized(line)]
    title_pos = next((i for i, line in enumerate(lines) if line.startswith(normalized(section["title"]))), 0)
    header = lines[title_pos + 1:title_pos + 35]
    years = re.findall(r"(20\d{2})年", "\n".join(header))
    policy = PROFILES[section["profile"]]["column_policy"]
    if policy == "aia":
        years = list(dict.fromkeys(years))[:2]
    elif section["name"] != "资产负债表":
        years = list(dict.fromkeys(years))
    if len(years) > 4:
        years = years[:4]
    if policy == "china_life" and section["name"] == "资产负债表" and len(years) == 4 and years[-1] == years[-2]:
        years[-1] += "年初"
    columns = [{"scope": section["scope"], "period": year} for year in years]
    if policy == "china_life" and len(columns) > 1 and any(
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
