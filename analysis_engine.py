"""Discover statement sections and reconcile values from their own columns."""
from __future__ import annotations

import re
from decimal import Decimal
from report_adapters import PROFILES, movement_checks
from audit_core.extraction.amounts import detect_currency_unit

XINHUA_PROFILE = PROFILES["新华保险"]
TABLE_TITLES = dict(XINHUA_PROFILE["discovery"]["titles"])
NOTES_TITLE = str(XINHUA_PROFILE["discovery"].get("note_title") or "财务报表附注")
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
        title = next((line for line in lines[:22] if line in TABLE_TITLES or line == NOTES_TITLE), None)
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
            elif title == NOTES_TITLE and notes is None:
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


CHECKS = XINHUA_PROFILE["rules"]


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
            variants = XINHUA_PROFILE["aliases"].get(label, (label,))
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
