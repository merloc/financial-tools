"""Issuer-neutral title, header, period, scope, currency and unit binding."""
from __future__ import annotations

import re
from collections import Counter
from datetime import date

from audit_core.extraction.amounts import detect_currency_unit
from audit_core.facts import SHARED_SCOPE

from .grammar import load_grammar
from audit_core.note_refs import parse_reference

YEAR_RE = re.compile(r"(20\d{2})(?:\s*年)?(?:\s*(?:12月31日|年度|年末|年初|末|初))?")
ATTRIBUTION_YEAR_RE = re.compile(
    r"(?:计入|列入|計入|歸入|归入|归属于|歸屬於|属于|屬於)"
    r"\s*(?:19|20)\d{2}\s*年度?",
    re.IGNORECASE,
)
NON_REPORTING_YEAR_RE = re.compile(
    r"(?:于|於|在)?\s*(?:19|20)\d{2}\s*年"
    r"(?:\d{1,2}月\d{1,2}日)?\s*"
    r"(?:到期|期限|发行|發行|成立|设立|設立|回购|回購|获批|獲批)",
    re.IGNORECASE,
)
REPORTING_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
SCOPE_MAP = {
    "合并": "合并", "合併": "合并", "本集团": "合并", "本集團": "合并",
    "母公司": "母公司", "本公司": "母公司", "公司": "母公司",
    "consolidated": "合并", "group": "合并",
    "company": "母公司", "parentcompany": "母公司",
}
MONTH_NUMBERS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def normalize_text(value):
    return re.sub(r"\s+", "", str(value or "")).replace("（", "(").replace("）", ")").replace("：", ":")


_TITLE_YEAR_PREFIX = re.compile(
    r"^(?:截至)?(?:19|20)\d{2}年(?:12月31日)?(?:止年度|年度|度)?"
)
_TITLE_NUMBER_PREFIX = re.compile(
    r"^(?:[一二三四五六七八九十百]+|\d{1,3})[、.．]"
)
_TITLE_CONTINUATION_SUFFIX = re.compile(
    r"(?:[（(](?:续|續|continued)[）)]|-?continued)$",
    re.IGNORECASE,
)
_TITLE_METADATA_SPLIT = re.compile(
    r"(?:单位:|金額單位:|金额单位:|除特别注明外|除特別註明外)"
)


def _title_core(text):
    compact = normalize_text(text)
    compact = _TITLE_METADATA_SPLIT.split(compact, maxsplit=1)[0]
    compact = _TITLE_YEAR_PREFIX.sub("", compact)
    compact = _TITLE_NUMBER_PREFIX.sub("", compact)
    compact = _TITLE_CONTINUATION_SUFFIX.sub("", compact)
    return compact.strip(":：-—_")


def _sentence_like(compact):
    if not compact:
        return False
    if re.search(r"[。！？；%]", compact):
        return True
    if re.search(r"[\u3400-\u9fff]", compact) and "，" in compact:
        return True
    return len(compact) > 100


def classify_statement(text, grammar=None):
    """Classify by shared accounting semantics, never by issuer name."""
    grammar = grammar or load_grammar()[0]
    compact = normalize_text(text)
    if not compact:
        return "未知表格"
    title_compact = _TITLE_METADATA_SPLIT.split(compact, maxsplit=1)[0]
    core = _title_core(title_compact)
    if not core or _sentence_like(title_compact):
        return "未知表格"
    folded = core.casefold()
    note_terms = grammar["title_terms"].get("附注", [])
    if any(
        normalize_text(term)
        and normalize_text(term).casefold() in title_compact.casefold()
        for term in note_terms
    ):
        return "附注"
    numbered = bool(_TITLE_NUMBER_PREFIX.match(title_compact)) or bool(
        _TITLE_YEAR_PREFIX.match(title_compact)
    )
    if numbered and any(
        marker in folded
        for marker in ("注释", "註釋", "附注", "附註", "补充资料", "補充資料")
    ):
        return "附注"
    matches = []
    for statement, terms in grammar["title_terms"].items():
        if statement == "附注":
            continue
        for term in terms:
            normalized = normalize_text(term)
            if (
                normalized
                and folded.endswith(normalized.casefold())
                and not any(
                    marker in folded
                    for marker in ("补充资料", "補充資料", "项目注释", "項目註釋")
                )
            ):
                matches.append((len(normalized), statement))
    if not matches:
        return "未知表格"
    return max(matches, key=lambda item: (item[0], item[1]))[1]


def find_title_line(lines, grammar=None):
    grammar = grammar or load_grammar()[0]
    for index, line in enumerate(lines[:30]):
        statement = classify_statement(line.text, grammar)
        if statement != "未知表格":
            return index, statement, line.text
    return None, "未知表格", ""


def infer_period_kind(statement_type, header_text=""):
    if statement_type in {"资产负债表"}:
        return "as_of"
    if statement_type in {"利润表", "全面收入表", "现金流量表", "股东权益变动表"}:
        return "flow"
    compact = normalize_text(header_text)
    folded = compact.casefold()
    if any(token in folded for token in (
        "yearended", "fortheyear", "periodended", "yearly",
    )):
        return "flow"
    if any(token in compact for token in ("年度", "本期", "上期")):
        return "flow"
    if any(token in folded for token in (
        "asat", "asof", "at31december", "at31december",
    )):
        return "as_of"
    if any(token in compact for token in ("年末", "期末", "12月31日")):
        return "as_of"
    if "截至" in compact:
        return "flow"
    return "unknown"


def scope_from_text(value):
    compact = normalize_text(value)
    folded = compact.casefold()
    if any(token in compact for token in (
        "合并及公司", "合併及公司",
        "合并及母公司", "合併及母公司",
        "本集团及本公司", "本集團及本公司",
        "本集团和本公司", "本集團和本公司",
    )):
        return ["合并", "母公司"]
    if (
        any(token in compact for token in ("本集团", "本集團"))
        and any(token in compact for token in ("本公司", "母公司"))
    ):
        return ["合并", "母公司"]
    found = [
        scope for token, scope in SCOPE_MAP.items()
        if token in compact or token.casefold() in folded
    ]
    if "母公司" in found:
        return ["母公司"]
    if "合并" in found:
        return ["合并"]
    return []


def _year_from_text(value):
    match = YEAR_RE.search(value or "")
    return match.group(1) if match else ""


def _masked_header_years(value):
    compact = normalize_text(value)
    compact = ATTRIBUTION_YEAR_RE.sub(" ", compact)
    compact = NON_REPORTING_YEAR_RE.sub(" ", compact)
    return list(dict.fromkeys(
        match.group(1)
        for match in REPORTING_YEAR_RE.finditer(compact)
    ))


def reporting_year_from_header(value):
    """Return one explicit reporting year, excluding attribution/term years."""

    years = _masked_header_years(value)
    return years[0] if len(years) == 1 else ""


def is_attribution_only_header(value):
    compact = normalize_text(value)
    return bool(
        ATTRIBUTION_YEAR_RE.search(compact)
        and not _masked_header_years(compact)
    )


def period_from_header_text(value, kind="unknown"):
    year = reporting_year_from_header(value)
    if not year:
        return {}
    compact = normalize_text(value).casefold()
    resolved_kind = kind if kind in {"as_of", "flow"} else "unknown"
    if resolved_kind == "unknown":
        if re.search(
            r"截至.*(?:止年度|年度)|yearended|fortheyear|年度",
            compact,
        ):
            resolved_kind = "flow"
        elif re.search(r"(?:12月31日|31december|年末|期末)", compact):
            resolved_kind = "as_of"
    if resolved_kind == "unknown":
        resolved_kind = "as_of"
    result = {
        "year": year,
        "kind": resolved_kind,
        "restatement": "restated" if _restatement_from_text(value) == "restated" else "unknown",
    }
    date_match = re.search(
        r"((?:19|20)\d{2})年(\d{1,2})月(\d{1,2})日",
        compact,
    )
    if date_match:
        year_value = int(date_match.group(1))
        month_value = int(date_match.group(2))
        day_value = int(date_match.group(3))
    else:
        english_date = re.search(
            r"(\d{1,2})\s+([A-Za-z]{3,9})\s*,?\s*((?:19|20)\d{2})",
            str(value or ""),
            re.IGNORECASE,
        )
        month_value = (
            MONTH_NUMBERS.get(english_date.group(2).casefold())
            if english_date else None
        )
        if english_date and month_value:
            year_value = int(english_date.group(3))
            day_value = int(english_date.group(1))
        else:
            year_value = month_value = day_value = None
    if year_value and month_value and day_value:
        try:
            exact = date(
                year_value,
                month_value,
                day_value,
            ).isoformat()
        except ValueError:
            exact = ""
        if exact:
            if resolved_kind == "as_of":
                result["as_of"] = exact
            else:
                result["start_date"] = f"{year_value:04d}-01-01"
                result["end_date"] = exact
    return result


def _context_period_sequence(context_text, kind):
    """Read an explicit date/year sequence from the page context."""

    compact = normalize_text(str(context_text or "")[:1200])
    matches = list(re.finditer(
        r"(?P<full>(?:19|20)\d{2}年\d{1,2}月\d{1,2}日)|"
        r"(?P<year>(?:19|20)\d{2})年度",
        compact,
    ))
    periods = []
    for match in matches:
        if match.group("full"):
            period = period_from_header_text(match.group("full"), kind=kind)
        elif kind in {"flow", "as_of"}:
            year = match.group("year")
            period = {
                "year": year,
                "kind": kind,
                "restatement": "unknown",
            }
        else:
            period = {}
        if period and (not periods or periods[-1] != period):
            periods.append(period)
    return periods


def column_header_group(value):
    compact = normalize_text(value)
    compact = ATTRIBUTION_YEAR_RE.sub("", compact)
    compact = NON_REPORTING_YEAR_RE.sub("", compact)
    compact = re.sub(
        r"(?:截至|截至止)?(?:19|20)\d{2}"
        r"(?:年(?:度|末|初)?(?:12月31日)?|12月31日)?",
        "",
        compact,
    )
    compact = re.sub(r"(?:19|20)\d{2}年度?", "", compact)
    compact = re.sub(r"(?:12月31日|31december|yearended|fortheyear)", "", compact, flags=re.I)
    return compact.strip(":：-—_/")


def _restatement_from_text(value):
    compact = normalize_text(value)
    return "restated" if any(token in compact for token in ("重述", "重列", "經重列", "经重列")) else "unknown"


def _nearest_column(table, x, tolerance):
    candidates = [(abs(column.x_center - x), index) for index, column in enumerate(table.columns)
                  if column.x_center is not None]
    if not candidates:
        return None
    distance, index = min(candidates)
    return index if distance <= tolerance else None


def _located_word_centers(line, pattern):
    locations = []
    for token in line.tokens:
        text = str(token.get("text") or "")
        bbox = token.get("bbox")
        if not bbox:
            continue
        for match in pattern.finditer(text):
            ratio = (match.start() + match.end()) / (2 * max(1, len(text)))
            x = float(bbox[0]) + (float(bbox[2]) - float(bbox[0])) * ratio
            locations.append((x, match.group(0)))
    return locations


def _assign_periods(table, header_lines, statement_type, tolerance):
    year_locations = []
    for line in header_lines:
        line_located = False
        for token in line.tokens:
            text = str(token.get("text") or "")
            bbox = token.get("bbox")
            if not text or not bbox:
                continue
            years = [
                match.group(1)
                for match in YEAR_RE.finditer(text)
                if match.group(1)
            ]
            if not years:
                continue
            line_located = True
            if len(years) == 1:
                x = (float(bbox[0]) + float(bbox[2])) / 2
                allowance = min(70.0, max(0.0, (float(bbox[2]) - float(bbox[0])) / 2))
                year_locations.append((x, years[0], text, allowance))
            else:
                for match in YEAR_RE.finditer(text):
                    year = match.group(1)
                    if not year:
                        continue
                    ratio = (match.start() + match.end()) / (2 * max(1, len(text)))
                    x = float(bbox[0]) + (float(bbox[2]) - float(bbox[0])) * ratio
                    year_locations.append((x, year, match.group(0), 0.0))
        if line_located:
            continue
        for token in line.numeric_tokens:
            if token.get("kind") != "period":
                continue
            year = _year_from_text(token.get("raw") or token.get("text") or "")
            if year and token.get("x_center") is not None:
                year_locations.append((
                    float(token["x_center"]),
                    year,
                    str(token.get("raw") or token.get("text") or ""),
                    0.0,
                ))
    if not year_locations:
        return []
    unique_years = list(dict.fromkeys(year for _, year, _, _ in year_locations))
    assigned = {}
    for x, year, text, allowance in year_locations:
        column = _nearest_column(
            table,
            x,
            tolerance + allowance,
        )
        if column is not None:
            assigned.setdefault(column, (year, text))
    if len(unique_years) == 1:
        # A one-period table can still have several component columns (for
        # example share capital, reserves, retained earnings).  The single
        # year binds to every data column; the component identity is a column
        # dimension, not a competing period.
        for index in range(len(table.columns)):
            assigned.setdefault(index, (unique_years[0], ""))
    elif len(assigned) < len(table.columns) and len(unique_years) == len(table.columns):
        for index, year in enumerate(unique_years):
            assigned.setdefault(index, (year, ""))
    elif len(table.columns) == len(unique_years) + 1 and year_locations:
        # A leading note-reference column often sits left of the amount band.
        # Sequence binding is allowed only when the geometry shows that the
        # extra left column is separated from the period header by more than
        # one column tolerance.
        left_edge = table.columns[0].x_center + tolerance if table.columns[0].x_center is not None else -1
        period_band_xs = [x for x, _, _, _ in year_locations if x > left_edge]
        first_period_x = min(period_band_xs) if period_band_xs else None
        if (
            len(period_band_xs) == len(unique_years)
            and first_period_x is not None
            and left_edge < first_period_x
        ):
            assigned = {}
            for offset, year in enumerate(unique_years):
                assigned[offset + 1] = (year, "")
    header_compact = normalize_text(" ".join(line.text for line in header_lines))
    non_period_header = bool(re.search(
        r"本年|本期|增减|增加|减少|期初|期末|年初|年末|"
        r"到期|期限|年利率|票面|项目|附注|附註|比例|占比",
        header_compact,
        re.IGNORECASE,
    ))
    # A common layout repeats the same year sequence across merged/company
    # blocks.  Only copy when the observed sequence is complete and periodic.
    if assigned and len(assigned) < len(table.columns) and not non_period_header:
        sequence = [assigned[index][0] for index in sorted(assigned)]
        if len(sequence) and len(table.columns) % len(sequence) == 0:
            for index in range(len(table.columns)):
                if index not in assigned:
                    assigned[index] = (sequence[index % len(sequence)],
                                       assigned[sorted(assigned)[0]][1])
    return [(index, year, text) for index, (year, text) in sorted(assigned.items())]


def _assign_scopes(table, title, header_lines, tolerance):
    title_scopes = scope_from_text(title)
    if table.statement_type == "股东权益变动表" and title_scopes:
        for column in table.columns:
            column.scope = title_scopes[0]
        return
    period_columns = [
        column for column in table.columns
        if column.period.get("year")
    ]
    if (
        len(title_scopes) == 2
        and period_columns
        and len(period_columns) % 2 == 0
    ):
        half = len(period_columns) // 2
        for index, column in enumerate(period_columns):
            column.scope = title_scopes[0] if index < half else title_scopes[1]
        return
    header_scopes = []
    if len(title_scopes) == 2 and len(table.columns) == 2:
        header_scopes = title_scopes
    else:
        for line in header_lines:
            for x, raw in _located_word_centers(line, re.compile("|".join(map(re.escape, SCOPE_MAP)))):
                header_scopes.append((x, SCOPE_MAP[raw]))
    if header_scopes:
        for index, column in enumerate(table.columns):
            if column.x_center is None:
                continue
            distance, scope = min((abs(x - column.x_center), value) for x, value in header_scopes)
            if distance <= tolerance:
                column.scope = scope
            elif len({value for _, value in header_scopes}) == 1:
                column.scope = header_scopes[0][1]
    elif title_scopes:
        if len(title_scopes) == 2 and len(table.columns) and len(table.columns) % 2 == 0:
            half = len(table.columns) // 2
            for index, column in enumerate(table.columns):
                column.scope = title_scopes[0] if index < half else title_scopes[1]
        else:
            for column in table.columns:
                column.scope = title_scopes[0]
    elif any(token in normalize_text(header_lines[0].text if header_lines else "") for token in ("合并", "合併")):
        for column in table.columns:
            column.scope = "合并"


def _column_semantic_role(header_text):
    compact = normalize_text(header_text).casefold()
    if re.search(r"本年增加|本期增加|increase|addition", compact):
        return "increase"
    if re.search(r"本年减少|本期减少|decrease|disposal", compact):
        return "decrease"
    if re.search(r"期初|年初|opening|beginning", compact):
        return "opening"
    if re.search(r"期末|年末|closing|ending", compact):
        return "closing"
    return ""


def _is_note_page_header_line(value):
    compact = normalize_text(value)
    return bool(re.search(
        r"(?:财务报表(?:项目)?(?:附注|注释)|财务资料附注|"
        r"財務報表(?:項目)?(?:附註|註釋)|財務資料附註|"
        r"notes?to(?:the)?(?:consolidated)?financialstatements|"
        r"^(?:截至.*)?(?:财务报表|財務報表)$)",
        compact,
        re.IGNORECASE,
    ))


def _is_note_column_header(value):
    raw = str(value or "").strip()
    compact = normalize_text(raw).casefold()
    if not compact:
        return False
    if re.fullmatch(
        r"(?:(?:附注|附註|注|註)(?:号|號|序号|序號)?|"
        r"notes?(?:no\.?|number)?)",
        compact,
    ):
        return True
    return any(
        token.strip(":：()（）").casefold() in {
            "附注", "附註", "注", "註", "附注号", "附註號",
            "notes", "note", "notesno.", "noteno.",
        }
        for token in re.split(r"[\s|]+", raw)
        if token.strip()
    )


def bind_header(table, header_lines, grammar, title="", context_text=""):
    """Bind semantic header facets to geometric data columns.

    This function never guesses that unlabeled numeric columns belong to a
    year.  Missing evidence becomes an explicit column reason.
    """
    grammar = grammar or load_grammar()[0]
    tolerance = max(12.0, float(table.evidence[0].get("column_x_tolerance", 18.0)) if table.evidence else 18.0)
    currency, unit = detect_currency_unit("\n".join([title, *(line.text for line in header_lines), context_text]))
    semantic_lines = [
        line for line in header_lines
        if not _is_note_page_header_line(line.text)
    ]
    header_text = "\n".join(line.text for line in semantic_lines)
    period_kind = infer_period_kind(table.statement_type, header_text)
    restatement = _restatement_from_text(header_text)
    periods = _assign_periods(table, semantic_lines, table.statement_type, tolerance)

    for index, year, source_text in periods:
        if index < len(table.columns):
            table.columns[index].period = {
                "year": year, "kind": period_kind, "restatement": "unknown",
            }
            if source_text and source_text not in table.columns[index].header_texts:
                table.columns[index].header_texts.append(source_text)
    _assign_scopes(table, title, header_lines, tolerance)

    header_paths = {column.index: [] for column in table.columns}
    for line in semantic_lines:
        table.header_rows.append([line.text])
        for token in line.tokens:
            bbox = token.get("bbox")
            text = str(token.get("text") or "").strip()
            compact = normalize_text(text)
            if (
                not bbox
                or not compact
                or len(compact) > 24
                or re.search(
                    r"(?:单位|單位|人民币|人民幣|RMB|CNY|USD|HKD|"
                    r"百万元|百萬元|千万元|千萬元|万元|萬元|千元|元|"
                    r"million|thousand)",
                    compact,
                    re.IGNORECASE,
                )
            ):
                continue
            covered = [
                column for column in table.columns
                if column.x_center is not None
                and float(bbox[0]) <= float(column.x_center) <= float(bbox[2])
            ]
            if len(covered) < 2:
                continue
            parent_index = covered[0].index
            for column in covered[1:]:
                if column.parent_column is None:
                    column.parent_column = parent_index
        for column in table.columns:
            if column.x_center is None:
                continue
            candidates = []
            for token in line.tokens:
                bbox = token.get("bbox")
                if not bbox:
                    continue
                if (float(bbox[0]) <= column.x_center + tolerance
                        and float(bbox[2]) >= column.x_center - tolerance):
                    candidates.append(str(token.get("text") or ""))
            if candidates:
                header_path = " ".join(candidates)
                if header_path not in column.header_texts:
                    column.header_texts.append(header_path)
                if header_path not in header_paths[column.index]:
                    header_paths[column.index].append(header_path)

    for column in table.columns:
        column.header_path = list(header_paths.get(column.index) or column.header_texts)
        header_join = " ".join(column.header_path or column.header_texts)
        column.column_group = column_header_group(header_join)
        header_period = period_from_header_text(header_join, period_kind)
        if header_period:
            column.period = header_period
        elif is_attribution_only_header(header_join):
            column.period = {
                "kind": "attribution",
                "restatement": "unknown",
            }
        column.header_texts = list(dict.fromkeys(column.header_texts))

    for column in table.columns:
        if any(
            _is_note_column_header(text)
            for text in [*column.header_path, *column.header_texts]
        ):
            column.role = "note_reference"
            column.period = {}
            column.scope = "reference"
            column.currency = ""
            column.unit = ""

    title_scopes = scope_from_text(title)
    data_columns = [
        column for column in table.columns
        if column.role != "note_reference"
    ]
    if len(title_scopes) == 2 and len(data_columns) % 2 == 0:
        half = len(data_columns) // 2
        for index, column in enumerate(data_columns):
            column.scope = title_scopes[0] if index < half else title_scopes[1]
    else:
        header_scopes = scope_from_text(header_text)
        if len(header_scopes) == 2 and data_columns:
            if len(data_columns) >= 4 and len(data_columns) % 2 == 0:
                half = len(data_columns) // 2
                for index, column in enumerate(data_columns):
                    column.scope = (
                        header_scopes[0] if index < half else header_scopes[1]
                    )
            elif all(
                column.scope in {"", "unknown"}
                for column in data_columns
            ):
                table.evidence[0]["applicable_scopes"] = list(header_scopes)
                for column in data_columns:
                    column.scope = SHARED_SCOPE
    if (
        data_columns
        and all(not column.period.get("year") for column in data_columns)
    ):
        context_periods = _context_period_sequence(context_text, period_kind)
        max_support = max(
            (int(column.support or 0) for column in data_columns),
            default=0,
        )
        primary_columns = [
            column for column in data_columns
            if max_support <= 0
            or int(column.support or 0) >= max(1, max_support * 0.5)
        ]
        if primary_columns and len(context_periods) == len(primary_columns):
            for column, period in zip(primary_columns, context_periods):
                restatement = str(column.period.get("restatement") or "unknown")
                column.period = {
                    **period,
                    "restatement": (
                        restatement if restatement != "unknown"
                        else period.get("restatement", "unknown")
                    ),
                }

    period_years = sorted({
        int(year)
        for _, year, _ in periods
        if str(year).isdigit()
    })
    latest_period_year = str(period_years[-1]) if period_years else ""

    table.currency = currency
    table.unit = unit
    scopes = [
        column.scope for column in table.columns
        if column.role != "note_reference"
        and column.scope not in {"", "unknown", "reference"}
    ]
    table.scope = Counter(scopes).most_common(1)[0][0] if scopes else "unknown"
    table.evidence[0]["header_signature"] = normalize_text(" | ".join(
        text for line in header_lines for text in [line.text]
    ))

    for column in table.columns:
        fragments = []
        column_restatement = _restatement_from_text(" ".join(
            [title, *column.header_texts]
        ))
        if column_restatement == "restated":
            column.period["restatement"] = "restated"
            column.period.setdefault("kind", period_kind)
        elif column.period.get("year") and not column.period.get("restatement"):
            column.period["restatement"] = restatement
        for text in column.header_texts:
            compact = normalize_text(text)
            if not compact or YEAR_RE.search(compact):
                continue
            if any(token in compact for token in ("股东权益变动表", "资产负债表", "利润表", "现金流量表", "单位:", "附注", "附註")):
                continue
            if len(compact) <= 32:
                fragments.append(compact)
        note_header = column.role == "note_reference" or any(
            _is_note_column_header(text)
            for text in [*column.header_path, *column.header_texts]
        )
        semantic_role = _column_semantic_role(" ".join(column.header_texts))
        if (
            not column.period.get("year")
            and semantic_role in {"increase", "decrease"}
            and latest_period_year
        ):
            column.period = {
                "year": latest_period_year,
                "kind": "flow",
                "restatement": "unknown",
            }
        if note_header:
            parent_reference = ""
            for text in [*column.header_path, *column.header_texts]:
                compact = normalize_text(text)
                if (
                    len(compact) <= 20
                    and re.match(
                        r"^(?:附注|附註|注|註|notes?)\s*"
                        r"[一二三四五六七八九十\d]{1,3}",
                        compact,
                        re.IGNORECASE,
                    )
                ):
                    parent_reference, _ = parse_reference(compact)
                    if parent_reference:
                        break
            if parent_reference and not table.note_reference:
                table.note_reference = parent_reference
            column.role = "note_reference"
            column.period = {}
            column.scope = "reference"
            column.currency = ""
            column.unit = ""
        elif table.statement_type == "股东权益变动表" and fragments:
            column.role = "equity_component:" + fragments[-1]
        elif semantic_role:
            column.role = semantic_role
        elif is_attribution_only_header(" ".join(column.header_path or column.header_texts)):
            column.role = "attribution"
        elif column.period.get("year"):
            column.role = str(column.period.get("kind") or "unknown")
        else:
            column.role = "unknown"
        column.currency = column.currency or currency
        column.unit = column.unit or unit
        reasons = []
        if column.role == "note_reference":
            column.reasons = []
            column.status = "header_bound"
            column.confidence = max(column.confidence, 0.9)
            continue
        if not column.period.get("year"):
            reasons.append("period_unbound")
        if column.scope in ("", "unknown"):
            reasons.append("scope_unbound")
        if not column.currency:
            reasons.append("currency_unbound")
        if not column.unit:
            reasons.append("unit_unbound")
        column.reasons = list(dict.fromkeys(column.reasons + reasons))
        complete = not reasons
        column.status = "header_bound" if complete else "header_pending"
        basis = sum((bool(column.period.get("year")), bool(column.scope != "unknown"),
                     bool(currency), bool(unit)))
        column.confidence = round((0.2 + 0.2 * basis) * max(0.1, table.confidence), 3)

    if not periods:
        table.reasons.append("header_unbound")
    semantic_columns = [column for column in table.columns if column.role != "note_reference"]
    table.status = "structure_recovered" if any(
        column.status == "header_bound" for column in semantic_columns
    ) else "field_pending"
    table.confidence = round(sum(column.confidence for column in semantic_columns) / max(
        1, len(semantic_columns)
    ), 3)
    return table
