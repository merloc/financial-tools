"""Statement, header and local row structure recognition."""
from __future__ import annotations

import re

from .amounts import amount_tokens, detect_currency_unit
from .models import StatementSection
from .methods import REGION_OCR, TARGET_OCR


STATEMENT_ALIASES = {
    "资产负债表": ("资产负债表", "资产负债表（合并）", "财务状况表", "財務狀況表"),
    "利润表": ("利润表", "损益表", "損益表", "综合损益表"),
    "收入表": ("收入表", "合併收入表"),
    "全面收入表": ("全面收入表", "合併全面收入表"),
    "现金流量表": ("现金流量表", "現金流量表"),
    "股东权益变动表": ("股东权益变动表", "股東權益變動表", "权益变动表", "權益變動表"),
    "附注": ("财务报表附注", "財務報表附註", "财务报表附注及重大会计政策", "財務報表附註及重大會計政策資料"),
}
YEAR_PATTERN = re.compile(r"20\d{2}(?:年初|年末|年度|年)?")


def compact(text):
    return re.sub(r"\s+", "", str(text or "")).replace("（续）", "").replace("（續）", "")


def statement_title(line):
    value = compact(line)
    for statement, aliases in STATEMENT_ALIASES.items():
        if value in aliases or any(value.endswith(alias) and len(value) <= len(alias) + 12 for alias in aliases):
            return statement
    return ""


def periods(text):
    found = []
    for match in YEAR_PATTERN.findall(str(text or "")):
        value = match.replace("年初", "").replace("年末", "").replace("年度", "").replace("年", "")
        if value not in found:
            found.append(value)
    return found[:8]


def period_columns(text):
    found = []
    for match in YEAR_PATTERN.finditer(str(text or "")):
        value = match.group().replace("年初", "").replace("年末", "").replace("年度", "").replace("年", "")
        if value not in found:
            found.append(value)
    return found[:8]


def scope(text):
    value = compact(text)
    if any(token in value for token in ("母公司", "本公司", "公司资产", "公司利润", "公司现金")):
        return "母公司"
    if any(token in value for token in ("合并", "合併", "本集团", "本集團")):
        return "合并"
    return "未知"


def _lines(page):
    return [line.strip() for line in (page.get("raw") or page.get("text") or "").splitlines() if line.strip()]


def _title_scopes(title, context):
    value = compact(title)
    if any(token in value for token in ("合并及公司", "合併及公司")):
        return ["合并", "母公司"]
    if any(token in value for token in ("母公司", "本公司")) or value.startswith(("公司资产", "公司利润", "公司现金", "公司股东")):
        return ["母公司"]
    if any(token in value for token in ("合并", "合併", "本集团", "本集團")):
        return ["合并"]
    return [scope(context)]


def _append_section_page(section, page, lines, title_line):
    section.pages.append(page.get("page"));
    context = "\n".join(lines[:40])
    if not section.periods:
        section.periods = periods(context)
    currency, unit = detect_currency_unit(context)
    section.currency = section.currency or currency
    section.unit = section.unit or unit
    section.evidence.append({"page": page.get("page"), "text": title_line or "表格延续", "method": page.get("method")})


def detect_sections(pages, candidates=None):
    sections = []
    current = None
    candidate_pages = {candidate.page for candidate in candidates or []}
    for page in pages:
        lines = _lines(page)
        title_index = next((i for i, line in enumerate(lines[:45])
                            if statement_title(line) != "附注" and statement_title(line)
                            and (_looks_like_statement(lines, i)
                                 or (page.get("page") in candidate_pages and page.get("method") in (REGION_OCR, TARGET_OCR)
                                     and not any("目录" in value or "目錄" in value for value in lines[:12])))), None)
        if title_index is not None:
            title = statement_title(lines[title_index])
            title_line = lines[title_index]
            context = "\n".join(lines[max(0, title_index - 3): title_index + 40])
            currency, unit = detect_currency_unit(context)
            title_scopes = _title_scopes(title_line, context)
            continuation = any(token in compact(title_line) for token in ("续", "續", "续表", "續表"))
            previous = sections[-1] if sections else None
            same_statement = previous is not None and previous.name == title and previous.scopes == title_scopes
            consecutive_titled_page = same_statement and previous.pages and previous.pages[-1] == page.get("page") - 1
            if same_statement and (continuation or consecutive_titled_page):
                _append_section_page(previous, page, lines, title_line)
                current = previous
                continue
            current = StatementSection(
                name=title, raw_title=title_line, pages=[page.get("page")],
                periods=periods(context), scopes=title_scopes, currency=currency, unit=unit,
                confidence=round(float(page.get("confidence", 0.0)) * 0.98, 3),
                evidence=[{"page": page.get("page"), "text": title_line, "method": page.get("method")}],
            )
            year_columns = _header_periods(lines, title_index)
            scope_blocks = title_scopes[:]
            if len(title_scopes) == 1 and scope_blocks[0] == "未知":
                scope_blocks = [value for value in (
                    "合并" if "合并" in context or "合併" in context else "",
                    "母公司" if "母公司" in context or "本公司" in context else "",
                ) if value] or ["未知"]
            current.columns = [{"scope": column_scope, "period": year}
                               for column_scope in scope_blocks for year in year_columns]
            sections.append(current)
            continue
        if current and page.get("page") == (current.pages[-1] + 1 if current.pages and current.pages[-1] is not None else None) and _is_continuation(lines, current):
            _append_section_page(current, page, lines, "表格延续")
    return sections

def _is_continuation(lines, section):
    if not lines:
        return False
    text = compact(" ".join(lines[:25]))
    if any(statement_title(line) for line in lines[:25]):
        return False
    if section.name == "附注" or any("财务报表附注" in line or "財務報表附註" in line for line in lines[:10]):
        return False
    return any("财务报告" in line or "財務報告" in line for line in lines[:10]) and sum(bool(amount_tokens(line)) for line in lines[:65]) >= 5


def _looks_like_statement(lines, title_index):
    """Reject table-of-contents and note pages that merely mention a statement title."""
    window = lines[title_index:min(len(lines), title_index + 75)]
    numeric_lines = sum(bool(amount_tokens(line)) for line in window)
    has_years = len(period_columns("\n".join(window[:18]))) >= 2
    header_context = " ".join(lines[max(0, title_index - 6):min(len(lines), title_index + 18)])
    has_financial_heading = any(token in header_context for token in ("财务报告", "財務報告", "第十二节", "第十二節"))
    has_scope_header = any(token in header_context for token in ("合并", "合併")) and "公司" in header_context
    has_unit = bool(detect_currency_unit(header_context)[1])
    preceding = " ".join(lines[max(0, title_index - 20):title_index])
    if any(token in preceding for token in ("流动性分析", "流動性分析", "财务摘要", "財務摘要")):
        return False
    return numeric_lines >= 3 and (has_years or has_unit) and (has_financial_heading or has_scope_header or numeric_lines >= 10)


def _header_periods(lines, title_index):
    header = "\n".join(lines[title_index:min(len(lines), title_index + 22)])
    found = period_columns(header)
    if found:
        return found
    return periods(header)


def row_candidates(lines, index, terminology, statement, industry=""):
    raw = compact(lines[index])
    if not raw or re.search(r"\d", raw):
        return []
    candidates = terminology.match(raw, statement, industry) if terminology else []
    if candidates:
        return [(raw, candidates, 1)]
    for width in (2, 3):
        if index + width <= len(lines):
            label = compact("".join(lines[index:index + width]))
            candidates = terminology.match(label, statement, industry) if terminology else []
            if candidates:
                return [(label, candidates, width)]
    return []
