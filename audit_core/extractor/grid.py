"""Reconstruct issuer-neutral table grids from visual coordinates or DOCX cells."""
from __future__ import annotations

import copy
import hashlib
import re
from collections import Counter
from dataclasses import dataclass

from audit_core.extraction.amounts import AMOUNT_PATTERN, parse_amount, amount_tokens

from audit_core.contracts.document import (
    GridLine,
    TableGrid,
    TableGridCell,
    TableGridColumn,
    TableGridRow,
    TableRegion,
)

from audit_core.extraction.regions import DeterministicRegionProvider, region_for_bbox, regions_for_page
from audit_core.extraction.coverage import load_extraction_policy

from .grammar import load_grammar
from .headers import bind_header, classify_statement, find_title_line, normalize_text
from .table_context import bind_table_context

YEAR_ONLY = re.compile(r"\s*20\d{2}\s*年?\s*")
FOOTER_OR_TITLE = re.compile(
    r"^(?:.*(?:有限公司|股份有限公司).*(?:年報|年报|年度报告|年度報告)(?:\d+)?|"
    r"(?:for)?the?yearended.*|notes?\$?[’']?000.*|.*(?:页|頁|page)\d+)$"
)
REPORT_RUNNING_FOOTER = re.compile(
    r"^(?:(?:19|20)\d{2}年|[一二三四五六七八九十〇零]{1,8}年)"
    r"(?:年报|年報|年度报告|年度報告)"
    r"(?:\|(?:财务报告|財務報告))?\d{0,4}$"
)


@dataclass
class GridBuildDiagnostics:
    pages_seen: int = 0
    table_candidates: int = 0
    tables_recovered: int = 0
    multi_table_pages: list[int] = None
    rejected_pages: list[dict] = None
    rejected_regions: list[dict] = None
    regions_detected: list[dict] = None
    geometry_cache_hits: int = 0
    geometry_cache_misses: int = 0
    table_context_counts: dict = None

    def __post_init__(self):
        if self.multi_table_pages is None:
            self.multi_table_pages = []
        if self.rejected_pages is None:
            self.rejected_pages = []
        if self.rejected_regions is None:
            self.rejected_regions = []
        if self.regions_detected is None:
            self.regions_detected = []
        if self.table_context_counts is None:
            self.table_context_counts = {}

    def to_dict(self):
        return {
            "pages_seen": self.pages_seen,
            "table_candidates": self.table_candidates,
            "tables_recovered": self.tables_recovered,
            "multi_table_pages": self.multi_table_pages,
            "rejected_pages": self.rejected_pages,
            "rejected_regions": self.rejected_regions,
            "regions_detected": self.regions_detected,
            "geometry_cache_hits": self.geometry_cache_hits,
            "geometry_cache_misses": self.geometry_cache_misses,
            "table_context_counts": self.table_context_counts,
        }


def _confidence(value, fallback=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _amount_matches(text, bbox, base_offset=0, confidence=0.0, source="native"):
    if not bbox:
        return []
    x0, y0, x1, y1 = map(float, bbox[:4])
    width = max(1.0, x1 - x0)
    length = max(1, len(text))
    results = []
    for match in AMOUNT_PATTERN.finditer(text):
        raw = match.group(0)
        kind = "period" if YEAR_ONLY.fullmatch(raw) else "amount"
        start = base_offset + match.start()
        end = base_offset + match.end()
        token_x0 = x0 + width * (match.start() / length)
        token_x1 = x0 + width * (match.end() / length)
        results.append({
            "raw": raw, "text": text, "kind": kind,
            "bbox": [token_x0, y0, token_x1, y1],
            "x_center": (token_x0 + token_x1) / 2,
            "y_center": (y0 + y1) / 2,
            "confidence": confidence,
            "source": source,
            "start": start, "end": end,
        })
    return results


def _word_line_tokens(words):
    tokens = []
    for word in words:
        bbox = word.get("bbox")
        text = str(word.get("text") or "").strip()
        if not bbox or not text:
            continue
        tokens.append({
            "text": text, "bbox": [float(item) for item in bbox[:4]],
            "confidence": _confidence(word.get("confidence"), 0.0),
            "source": str(word.get("source") or "native"),
            "method": str(word.get("method") or ""),
            "block": word.get("block"), "line": word.get("line"),
        })
    tokens.sort(key=lambda item: item["bbox"][0])
    return tokens


def _join_tokens(tokens):
    result = ""
    for token in tokens:
        part = str(token.get("text") or "")
        if not part:
            continue
        if result and result[-1].isascii() and result[-1].isalnum() and part[0].isascii() and part[0].isalnum():
            result += " "
        result += part
    return result


def visual_lines(page, grammar):
    """Group word boxes into visual rows and attach amount/date tokens."""
    words = list(page.words or [])
    width = float(page.width or 0)
    height = float(page.height or 0)
    if words:
        tolerance = max(
            2.5,
            min(6.0, height * float(grammar["geometry"]["line_y_tolerance_ratio"])),
        )
        groups = []
        for word in sorted(words, key=lambda item: ((item.get("bbox") or [0, 0, 0, 0])[1], (item.get("bbox") or [0, 0, 0, 0])[0])):
            bbox = word.get("bbox")
            if not bbox:
                continue
            center = (float(bbox[1]) + float(bbox[3])) / 2
            selected = None
            for group in reversed(groups[-3:]):
                group_center = sum((float(item["bbox"][1]) + float(item["bbox"][3])) / 2 for item in group) / len(group)
                if abs(center - group_center) <= tolerance:
                    selected = group
                    break
            if selected is None:
                groups.append([word])
            else:
                selected.append(word)
        result = []
        for index, group in enumerate(groups):
            tokens = _word_line_tokens(group)
            if not tokens:
                continue
            bbox = [min(item["bbox"][0] for item in tokens), min(item["bbox"][1] for item in tokens),
                    max(item["bbox"][2] for item in tokens), max(item["bbox"][3] for item in tokens)]
            numeric_tokens = []
            for token in tokens:
                numeric_tokens.extend(_amount_matches(
                    token["text"], token["bbox"],
                    confidence=token.get("confidence") or page.confidence,
                    source=token.get("source") or "native",
                ))
            result.append(GridLine(index=len(result), text=_join_tokens(tokens), bbox=bbox,
                                   tokens=tokens, numeric_tokens=numeric_tokens,
                                   confidence=page.confidence))
        return result

    raw_lines = [line.strip() for line in (page.raw or page.text or "").splitlines() if line.strip()]
    result = []
    estimated_width = max(300.0, width or 600.0)
    for source_index, text in enumerate(raw_lines):
        # Text-only fallback still preserves token order, but geometry is only
        # estimated and will be marked as such in the table evidence.
        token_bbox = [0.0, float(source_index * 12), estimated_width, float(source_index * 12 + 11)]
        line_tokens = [{"text": text, "bbox": token_bbox, "confidence": page.confidence,
                        "source": "native", "estimated": True}]
        numeric_tokens = _amount_matches(text, token_bbox, confidence=page.confidence, source="native")
        result.append(GridLine(index=len(result), text=text, bbox=token_bbox,
                               tokens=line_tokens, numeric_tokens=numeric_tokens,
                               confidence=page.confidence))
    return result


def _line_amount_tokens(line):
    return [token for token in line.numeric_tokens if token.get("kind") == "amount"]


def _label_from_line(line, amount_token):
    """Use visual tokens before the first amount as the row label.

    Token offsets are local to each word/cell.  Concatenating the prefix tokens
    avoids treating a character offset from a later column as an offset into
    the whole visual line.
    """
    parts = []
    parent_bbox = amount_token.get("bbox") or []
    parent_text = str(amount_token.get("text") or "")
    start = int(amount_token.get("start") or 0)
    for token in line.tokens:
        token_bbox = token.get("bbox") or []
        if parent_bbox and token_bbox and [float(x) for x in token_bbox[:4]] == [float(x) for x in parent_bbox[:4]]:
            parts.append(parent_text[:start])
            break
        if parent_bbox and token_bbox and float(token_bbox[0]) < float(parent_bbox[0]) - 0.5:
            parts.append(str(token.get("text") or ""))
    label = "".join(parts)
    label = re.sub(r"(?:附注|附註|注|註)\s*[：:]?\s*\d+(?:\s*/\s*\d+)?(?:\s*\(\d+\))?", "", label)
    label = re.sub(r"^(?:[一二三四五六七八九十百\d]+[、．.]|[（(][一二三四五六七八九十百\d]+[）)])", "", label.strip())
    label = re.sub(r"\s+", "", label)
    return label.strip(" |:：-—_")


def _row_signal(line):
    compact = normalize_text(line.text)
    return bool(re.search(r"[\u3400-\u9fffA-Za-z]", re.sub(r"[^\u3400-\u9fffA-Za-z]", "", compact)))


def _is_date_header_line(line, amounts):
    compact = normalize_text(line.text)
    if "20" not in compact or not any(marker in compact for marker in ("年", "月", "日", "年度")):
        return False
    if not any(marker in compact for marker in ("月", "日")):
        return False
    numeric = []
    for token in amounts:
        try:
            numeric.append(abs(float(str(token.get("raw") or "0").replace(",", ""))))
        except ValueError:
            return False
    return bool(numeric) and max(numeric) <= 31


def _is_split_date_header(line, amounts):
    compact = normalize_text(line.text)
    if not amounts or not re.search(r"月|日|號|号", compact):
        return False
    if any(char for char in compact if "\u3400" <= char <= "\u9fff" and char not in "年月日號号"):
        return False
    values = []
    for token in amounts:
        try:
            values.append(abs(float(str(token.get("raw") or "0").replace(",", ""))))
        except ValueError:
            return False
    return bool(values) and max(values) <= 31


def _is_note_header_line(line, amounts):
    compact = normalize_text(line.text)
    if not amounts or not any(marker in compact for marker in ("附注", "附註", "注释", "註釋")):
        return False
    values = []
    for token in amounts:
        try:
            values.append(abs(float(str(token.get("raw") or "0").replace(",", ""))))
        except ValueError:
            return False
    return bool(values) and max(values) <= 99 and any(
        marker in compact for marker in ("资产", "資產", "负债", "負債", "权益", "權益", "项目", "項目")
    )


def _is_composite_note_reference_text(value):
    compact = normalize_text(value)
    if not compact or not re.search(r"\d", compact):
        return False
    return bool(
        "/" in compact
        or re.search(r"[（(][A-Za-z0-9一二三四五六七八九十]{1,4}[）)]", compact)
        or re.match(r"^(?:附注|附註|注|註|notes?)", compact, re.IGNORECASE)
    )


def _materialize_composite_note_cells(table, amount_rows, page_number, page_method):
    """Keep composite note refs such as ``8/56(1)`` as one parseable cell."""

    note_columns = [
        column for column in table.columns
        if column.role == "note_reference" and column.x_center is not None
    ]
    if not note_columns:
        return
    tolerance = float(
        (table.evidence[0] if table.evidence else {}).get(
            "column_x_tolerance", 18.0,
        ) or 18.0
    )
    for row, (line, _label) in zip(table.rows, amount_rows):
        replacements = []
        for token in line.tokens:
            text = str(token.get("text") or "").strip()
            bbox = token.get("bbox")
            if not bbox or not _is_composite_note_reference_text(text):
                continue
            center = (float(bbox[0]) + float(bbox[2])) / 2
            if not any(
                abs(center - float(column.x_center))
                <= max(tolerance * 3, 20.0)
                for column in note_columns
            ):
                continue
            column = min(
                note_columns,
                key=lambda item: abs(center - float(item.x_center)),
            )
            token_bbox = [float(item) for item in bbox[:4]]
            row.cells = [
                cell for cell in row.cells
                if not (
                    cell.bbox
                    and len(cell.bbox) >= 4
                    and float(cell.bbox[0]) >= token_bbox[0] - 1.0
                    and float(cell.bbox[2]) <= token_bbox[2] + 1.0
                )
            ]
            replacements.append(TableGridCell(
                row=row.index,
                column=column.index,
                raw_text=text,
                bbox=token_bbox,
                page=page_number,
                method=page_method,
                confidence=float(token.get("confidence") or 0),
                normalized_value=None,
                amount_kind="note_reference",
                status="structure_recovered",
                label_source="note_reference_cell",
                amount_source="note_reference_cell",
                region_id=str(
                    (table.evidence[0] if table.evidence else {}).get(
                        "region_id", "",
                    )
                ),
            ))
        if replacements:
            row.cells.extend(replacements)
            row.cells.sort(key=lambda cell: (
                float(cell.bbox[0]) if cell.bbox else float("inf"),
                cell.column,
            ))


def _is_table_metadata_line(line):
    compact = normalize_text(line.text)
    return bool(
        not compact
        or FOOTER_OR_TITLE.fullmatch(compact)
        or REPORT_RUNNING_FOOTER.fullmatch(compact)
        or compact in {"项目", "項目", "附注", "附註", "单位", "單位"}
        or compact.startswith(("单位:", "單位:"))
    )


def _line_has_independent_label(line, amounts):
    for amount in amounts:
        candidate = _label_from_line(line, amount)
        compact = normalize_text(candidate)
        if candidate and (
            re.search(r"[A-Za-z]", compact)
            or any(char not in "年月日號号" for char in compact if "\u3400" <= char <= "\u9fff")
        ):
            return True
    return False


def _is_date_like_label(label):
    compact = normalize_text(label)
    return bool(compact) and not (
        re.search(r"[A-Za-z]", compact)
        or any(char not in "年月日號号" for char in compact if "\u3400" <= char <= "\u9fff")
    )


_DATE_TEXT_RE = re.compile(
    r"(?:19|20)\d{2}年(?:\d{1,2}月(?:\d{1,2}日)?)?(?:度)?"
)


def _date_texts(value):
    return _DATE_TEXT_RE.findall(normalize_text(value))


def _non_date_amounts(amounts):
    selected = []
    for amount in amounts:
        text = str(amount.get("text") or "")
        spans = [(match.start(), match.end()) for match in _DATE_TEXT_RE.finditer(text)]
        start = amount.get("start")
        end = amount.get("end")
        if spans and start is not None and end is not None:
            if any(left <= int(start) < right or left < int(end) <= right for left, right in spans):
                continue
        selected.append(amount)
    return selected


def _line_has_data_beyond_dates(line, amounts):
    compact = normalize_text(line.text)
    dates = _date_texts(compact)
    if not dates:
        return False
    remainder = _DATE_TEXT_RE.sub("", compact)
    remainder = re.sub(r"[(),，]", "", remainder)
    if re.search(r"\d", remainder):
        return True
    if len(dates) == 1 and re.search(r"[-–—－―]", remainder):
        return True
    return bool(_non_date_amounts(amounts) and any(
        any(marker in str(token.get("raw") or "") for marker in (",", "%", "."))
        for token in _non_date_amounts(amounts)
    ))


def _data_groups(lines, grammar=None):
    groups = []
    previous_label_line = None
    for line in lines:
        amounts = _line_amount_tokens(line)
        data_beyond_dates = bool(
            amounts and _line_has_data_beyond_dates(line, amounts)
        )
        date_header = bool(
            amounts and not data_beyond_dates and (
                _is_date_header_line(line, amounts)
                or _is_split_date_header(line, amounts)
            )
        )
        note_header = bool(amounts and _is_note_header_line(line, amounts))
        if date_header or note_header or _is_table_metadata_line(line):
            previous_label_line = None
            continue
        if not amounts:
            if (
                not _is_table_metadata_line(line)
                and re.search(r"[\u3400-\u9fffA-Za-z]", line.text)
                and len(normalize_text(line.text)) <= 80
            ):
                previous_label_line = line
            else:
                previous_label_line = None
            continue

        date_texts = _date_texts(line.text)
        non_date_amounts = _non_date_amounts(amounts)
        first_data_amount = (
            non_date_amounts[0] if non_date_amounts
            else (amounts[0] if amounts else None)
        )
        date_label = (
            _label_from_line(line, first_data_amount)
            if first_data_amount is not None else ""
        )
        date_like_row = bool(
            date_texts
            and data_beyond_dates
            and date_label
            and _is_date_like_label(date_label)
        )
        if date_like_row:
            section_label = ""
            if (
                previous_label_line is not None
                and not _is_table_metadata_line(previous_label_line)
            ):
                prior_text = normalize_text(previous_label_line.text)
                if prior_text and len(prior_text) <= 30:
                    section_label = re.sub(
                        r"\s+", "", previous_label_line.text
                    ).strip(" |:：-—_")
            label = section_label or date_label
            data_amounts = non_date_amounts or amounts
            group = GridLine(
                index=line.index,
                text=(
                    previous_label_line.text + " " + line.text
                    if section_label and previous_label_line is not None
                    else line.text
                ),
                bbox=(
                    _union_bbox(previous_label_line.bbox, line.bbox)
                    if section_label and previous_label_line is not None
                    else line.bbox
                ),
                tokens=(
                    previous_label_line.tokens + line.tokens
                    if section_label and previous_label_line is not None
                    else line.tokens
                ),
                numeric_tokens=data_amounts,
                confidence=(
                    min(previous_label_line.confidence, line.confidence)
                    if section_label and previous_label_line is not None
                    else line.confidence
                ),
                period_text=date_texts[0] if len(date_texts) == 1 else "",
            )
            if _row_signal(group):
                groups.append((group, label))
            if not section_label:
                previous_label_line = None
            continue

        current_has_label = bool(amounts and _line_has_independent_label(line, amounts))
        reusable_label = False
        reusable_amounts = []
        if previous_label_line is not None and amounts and not current_has_label:
            prior_text = normalize_text(previous_label_line.text)
            terminal_label = prior_text in {
                "净额", "账面价值", "账面净值", "公允价值", "期末余额", "年末余额",
            }
            row_role = _row_role(previous_label_line.text, grammar) if grammar else "item"
            reusable_amounts = [
                amount for amount in amounts
                if not re.search(
                    r"[\u3400-\u9fff]",
                    normalize_text(str(amount.get("text") or "")),
                )
            ]
            reusable_label = bool(reusable_amounts) and (
                bool(re.search(r"[\u3400-\u9fff]", prior_text))
                and len(prior_text) <= 30
                and not re.match(r"^\d+[.．、]", prior_text)
                and (terminal_label or row_role in {"total", "subtotal"})
            )
        amount_start = 0
        label = ""
        if reusable_label and previous_label_line is not None:
            label = re.sub(
                r"\s+", "", previous_label_line.text
            ).strip(" |:：-—_")
            data_amounts = reusable_amounts
            group = GridLine(
                index=line.index,
                text=previous_label_line.text + " " + line.text,
                bbox=_union_bbox(previous_label_line.bbox, line.bbox),
                tokens=previous_label_line.tokens + line.tokens,
                numeric_tokens=data_amounts,
                confidence=min(previous_label_line.confidence, line.confidence),
            )
        else:
            for index in range(len(amounts)):
                parent_text = normalize_text(str(amounts[index].get("text") or ""))
                if re.search(r"[\u3400-\u9fff]", parent_text):
                    continue
                candidate_label = _label_from_line(line, amounts[index])
                if candidate_label and _row_signal(line):
                    amount_start = index
                    label = candidate_label
                    break
            data_amounts = amounts[amount_start:] if label else amounts
            group = line
        if not label and previous_label_line is not None and not current_has_label:
            label = re.sub(r"\s+", "", previous_label_line.text).strip(" |:：-—_")
            group = GridLine(index=line.index, text=previous_label_line.text + " " + line.text,
                             bbox=_union_bbox(previous_label_line.bbox, line.bbox),
                             tokens=previous_label_line.tokens + line.tokens,
                             numeric_tokens=data_amounts, confidence=min(previous_label_line.confidence, line.confidence))
        elif amount_start:
            group = GridLine(
                index=line.index,
                text=line.text,
                bbox=line.bbox,
                tokens=line.tokens,
                numeric_tokens=data_amounts,
                confidence=line.confidence,
            )
        if not label or not _row_signal(group):
            previous_label_line = None
            continue
        if _is_date_like_label(label) and not reusable_label:
            previous_label_line = None
            continue
        if any(token in normalize_text(label) for token in ("单位:", "項目", "项目")):
            previous_label_line = None
            continue
        groups.append((group, label))
        previous_label_line = None
    return groups


def _union_bbox(left, right):
    if not left:
        return right
    if not right:
        return left
    return [min(left[0], right[0]), min(left[1], right[1]), max(left[2], right[2]), max(left[3], right[3])]


def _cluster_columns(tokens_by_line, width, grammar):
    tolerance = max(8.0, width * float(grammar["geometry"]["column_x_tolerance_ratio"]))
    centers = []
    for line_index, tokens in tokens_by_line:
        for token in tokens:
            if token.get("x_center") is not None:
                centers.append((float(token["x_center"]), line_index, token))
    centers.sort(key=lambda item: item[0])
    clusters = []
    for x, line_index, token in centers:
        if not clusters or abs(x - clusters[-1]["x_center"]) > tolerance:
            clusters.append({"x_center": x, "points": [(x, line_index, token)]})
            continue
        cluster = clusters[-1]
        cluster["points"].append((x, line_index, token))
        cluster["x_center"] = sum(item[0] for item in cluster["points"]) / len(cluster["points"])
    min_support = int(grammar["table_signals"]["min_row_support"])
    result = []
    for cluster in clusters:
        support = len({line_index for _, line_index, _ in cluster["points"]})
        if support < min_support:
            continue
        result.append({
            "x_center": cluster["x_center"], "support": support,
            "tokens": [token for _, _, token in cluster["points"]],
        })
    result.sort(key=lambda item: item["x_center"])
    if result:
        max_support = max(item["support"] for item in result)
        support_floor = max(min_support, int(max_support * 0.2))
        result = [item for item in result if item["support"] >= support_floor]
    # Extremely fragmented layouts are usually prose or a page number column,
    # not a financial table.  Evidence is retained in diagnostics instead of
    # silently binding every cluster.
    return result[:12], tolerance


def _title_for_lines(lines, grammar):
    title_index, statement, title = find_title_line(lines, grammar)
    if title_index is None:
        return 0, "未知表格", "", lines[0].text if lines else ""
    return title_index, statement, title, title


def _table_segments(lines, grammar):
    """Split a page only at explicit statement-title lines.

    No geometric proximity is used to invent a table boundary.  A page with a
    single explicit title remains one segment even if it contains prose rows.
    """
    titles = []
    for index, line in enumerate(lines):
        compact = normalize_text(line.text)
        if len(compact) > 96:
            continue
        statement = classify_statement(line.text, grammar)
        if statement != "未知表格":
            titles.append(index)
    if len(titles) <= 1:
        return [lines]
    segments = []
    for offset, start in enumerate(titles):
        end = titles[offset + 1] if offset + 1 < len(titles) else len(lines)
        segment = lines[start:end]
        if any(_line_amount_tokens(line) for line in segment):
            segments.append(segment)
    return segments or [lines]


def _label_x(line):
    amounts = _line_amount_tokens(line)
    if not amounts:
        return None
    amount_left = float((amounts[0].get("bbox") or [0.0])[0])
    candidates = []
    for token in line.tokens:
        bbox = token.get("bbox")
        if not bbox:
            continue
        if float(bbox[2]) <= amount_left + 0.5:
            candidates.append(float(bbox[0]))
    return min(candidates) if candidates else None


def _infer_row_hierarchy(rows):
    """Infer only explicit child groups; never attach siblings by raw x alone."""
    xs = [row.label_x for row in rows if row.label_x is not None]
    if not xs:
        return
    baseline = min(xs)
    current_parent: int | None = None
    child_block = False
    child_x: float | None = None
    for position, row in enumerate(rows):
        compact = normalize_text(row.label)
        if row.role in {"total", "subtotal"}:
            row.level = 0
            row.parent_row = None
            current_parent = None
            child_block = False
            child_x = None
            continue
        is_subset = bool(re.match(
            r"^(?:其中|包括|ofwhich|including)",
            compact,
            re.IGNORECASE,
        ))
        if is_subset:
            parent = next(
                (
                    prior.index for prior in reversed(rows[:position])
                    if prior.level == 0
                    and prior.role not in {"total", "subtotal"}
                ),
                rows[position - 1].index if position else None,
            )
            row.level = 1
            row.parent_row = parent
            current_parent = parent
            child_block = True
            child_x = row.label_x
            continue
        if (
            child_block
            and current_parent is not None
            and row.label_x is not None
            and row.label_x > baseline + 8
            and (child_x is None or row.label_x <= child_x + 45)
        ):
            row.level = 1
            row.parent_row = current_parent
            continue
        row.level = 0
        row.parent_row = None
        current_parent = None
        child_block = False
        child_x = None


def _make_grid(lines, page_number, page_method, grammar, supplied_title=None,
              supplied_statement=None, context_text="", width=0):
    if not lines:
        return None, "no_lines"
    if supplied_title or supplied_statement:
        title_index = 0
        _, inferred_statement, inferred_title, _ = _title_for_lines(lines, grammar)
        statement_type = supplied_statement or inferred_statement
        title = supplied_title or inferred_title
    else:
        title_index, statement_type, title, _ = _title_for_lines(lines, grammar)
    if supplied_statement:
        statement_type = supplied_statement
    if supplied_title:
        title = supplied_title
    start = title_index
    data_groups = _data_groups(lines[start:], grammar)
    amount_rows = [(line, label) for line, label in data_groups]
    if not amount_rows:
        reason = (
            "too_few_numeric_rows"
            if any(_line_amount_tokens(line) for line in lines[start:])
            else "no_numeric_rows"
        )
        return None, reason
    first_data_index = next((i for i, line in enumerate(lines[start:]) if line.index == amount_rows[0][0].index), 0)
    header_lines = []
    for line in reversed(lines[start:start + first_data_index]):
        compact = normalize_text(line.text)
        if not compact:
            continue
        if re.search(r"[。！？；;]", compact):
            break
        if len(compact) > 60 and re.search(r"[，,]", compact):
            break
        header_lines.append(line)
        if len(header_lines) >= 6:
            break
    header_lines.reverse()
    tokens_by_line = [(line.index, _line_amount_tokens(line)) for line, _ in amount_rows]
    columns, tolerance = _cluster_columns(tokens_by_line, width, grammar)
    signals = grammar["table_signals"]
    if not columns:
        return None, "no_aligned_columns"
    if len(columns) < int(signals["min_data_columns"]):
        return None, "too_few_data_columns"
    if len(amount_rows) < int(signals["min_rows"]):
        return None, "too_few_numeric_rows"
    numeric_ratio = len(amount_rows) / max(1, len(lines[start:]))
    if numeric_ratio < float(signals["min_numeric_ratio"]):
        return None, "low_numeric_ratio"

    identity = f"{page_number}:{page_method}:{title}:{lines[start].bbox if start < len(lines) else ''}"
    table_id = "GT-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:14]
    bbox = _union_bbox(lines[start].bbox, lines[-1].bbox)
    table = TableGrid(
        id=table_id, page=page_number, title=title, statement_type=statement_type,
        bbox=bbox, source_method=page_method,
        confidence=round(0.55 + 0.1 * min(4, len(columns)) + 0.05 * min(4, len(amount_rows)), 3),
        evidence=[{
            "page": page_number, "title": title, "statement_type": statement_type,
            "column_x_tolerance": tolerance, "numeric_rows": len(amount_rows),
            "numeric_ratio": round(numeric_ratio, 3),
            "text_geometry_estimated": any(
                token.get("estimated") for line in lines for token in line.tokens
            ),
            "method": page_method,
        }],
    )
    fallback_region_id = "NRG-" + hashlib.sha256(
        f"{table_id}:{bbox}".encode("utf-8")
    ).hexdigest()[:12]
    table.evidence[0].update({
        "region_id": fallback_region_id,
        "region_method": "table_bbox",
        "page_method": page_method,
    })
    table.columns = [
        TableGridColumn(index=index, x_center=item["x_center"], support=item["support"],
                        currency="", unit="")
        for index, item in enumerate(columns)
    ]
    for row_index, (line, label) in enumerate(amount_rows):
        cells = []
        for token in _line_amount_tokens(line):
            index = _nearest(columns, float(token.get("x_center") or 0), tolerance)
            value, amount_kind = parse_amount(token["raw"])
            reasons = [] if index is not None else ["coordinate_unbound"]
            cells.append(TableGridCell(
                row=row_index, column=index if index is not None else -1,
                raw_text=token["raw"], bbox=token.get("bbox"), page=page_number,
                method=str(token.get("method") or page_method),
                confidence=float(token.get("confidence") or 0),
                normalized_value=value, amount_kind=amount_kind,
                status="structure_recovered" if index is not None else "field_pending",
                reasons=reasons,
                label_source=next((str(item.get("source") or "") for item in line.tokens), page_method),
                amount_source=str(token.get("source") or page_method),
                region_id=str(table.evidence[0].get("region_id") or fallback_region_id),
            ))
        table.rows.append(TableGridRow(
            index=row_index, label=label, cells=cells, bbox=line.bbox,
            page=page_number, role=_row_role(label, grammar), label_x=_label_x(line),
            status="structure_recovered" if all(cell.column >= 0 for cell in cells) else "field_pending",
            reasons=[] if all(cell.column >= 0 for cell in cells) else ["coordinate_unbound"],
            period_text=str(getattr(line, "period_text", "") or ""),
        ))
    _infer_row_hierarchy(table.rows)
    table.evidence[0]["label_source"] = next(
        (cell.label_source for row in table.rows for cell in row.cells if cell.label_source),
        page_method,
    )
    table.evidence[0]["amount_source"] = next(
        (cell.amount_source for row in table.rows for cell in row.cells if cell.amount_source),
        page_method,
    )
    if not title:
        table.reasons.append("statement_title_unbound")
    bind_header(table, header_lines, grammar, title=title, context_text=context_text)
    _materialize_composite_note_cells(
        table, amount_rows, page_number, page_method,
    )
    if table.statement_type == "未知表格":
        table.reasons.append("statement_title_unbound")
        table.status = "field_pending"
    return table, ""


def _nearest(columns, x, tolerance):
    if not columns:
        return None
    distances = [(abs(float(item["x_center"]) - x), index) for index, item in enumerate(columns)]
    distance, index = min(distances)
    return index if distance <= tolerance else None


def _row_role(label, grammar):
    compact = normalize_text(label)
    for role in ("total", "subtotal", "note", "negative", "continuation"):
        for raw_marker in grammar["row_markers"].get(role, []):
            marker = normalize_text(raw_marker)
            if not marker:
                continue
            if role == "total" and marker in {
                "合计", "总计", "总额", "total",
            }:
                if compact == marker or compact.endswith(marker):
                    return role
                continue
            if role == "subtotal" and marker.casefold() in {
                "小计", "subtotal", "sub-total",
            }:
                if compact == marker or compact.endswith(marker):
                    return role
                continue
            if marker not in compact:
                continue
            if (
                role == "total"
                and marker in {"净增加额", "净增加額"}
                and compact.startswith("保单质押贷款")
            ):
                continue
            return role
    return "item"


def grid_from_region(page, region: TableRegion | dict, grammar):
    """Recover a grid from one explicit table region while preserving page APIs."""
    region = region if isinstance(region, TableRegion) else TableRegion.from_dict(region)
    lines = visual_lines(page, grammar)
    if not region.bbox:
        return None, "region_bbox_missing"
    rx0, ry0, rx1, ry1 = region.bbox
    selected = []
    for line in lines:
        box = line.bbox
        if not box:
            continue
        overlap_x = max(0.0, min(float(box[2]), rx1) - max(float(box[0]), rx0))
        overlap_y = max(0.0, min(float(box[3]), ry1) - max(float(box[1]), ry0))
        if overlap_x > 0 and overlap_y > 0:
            selected.append(line)
    if not selected:
        return None, "region_empty"
    region_policy = load_extraction_policy().get("regions") or {}
    relaxed = copy.deepcopy(grammar)
    relaxed["table_signals"].update({
        "min_rows": int(region_policy.get("min_table_rows", 2)),
        "min_data_columns": int(region_policy.get("min_table_columns", 2)),
        "min_row_support": int(region_policy.get("min_row_support", 2)),
    })
    table, reason = _make_grid(
        selected, page.page_number, page.method, relaxed,
        context_text=page.raw or page.text, width=page.width,
    )
    if table is None:
        return None, reason
    table.evidence[0]["region_id"] = region.id
    table.evidence[0]["region_method"] = region.method
    table.evidence[0]["region_confidence"] = region.confidence
    for row in table.rows:
        for cell in row.cells:
            cell.region_id = region.id
    return table, ""


def grids_from_page(page, grammar):
    """Return every explicit table segment recovered from one page."""
    lines = visual_lines(page, grammar)
    if not lines:
        return [], ["empty_page"]
    tables, reasons = [], []
    for segment_index, segment in enumerate(_table_segments(lines, grammar)):
        table, reason = _make_grid(
            segment, page.page_number, page.method, grammar,
            context_text=page.raw or page.text, width=page.width,
        )
        if table is None:
            reasons.append(reason)
            continue
        table.evidence[0]["visual_grid_evidence"] = len(page.visual_table_evidence)
        table.evidence[0]["page_segment_index"] = segment_index
        tables.append(table)
    return tables, reasons


def grid_from_page(page, grammar):
    """Backward-compatible single-table projection used by focused callers."""
    tables, reasons = grids_from_page(page, grammar)
    if tables:
        return tables[0], ""
    return None, reasons[0] if reasons else "no_table_recovered"


def _docx_lines(rows, width=1000):
    lines = []
    for row_index, cells in enumerate(rows):
        tokens, numbers = [], []
        for cell_index, value in enumerate(cells):
            text = str(value or "").strip()
            if not text:
                continue
            bbox = [float(cell_index * 180), float(row_index * 24),
                    float(cell_index * 180 + 170), float(row_index * 24 + 20)]
            token = {"text": text, "bbox": bbox, "confidence": 0.8, "source": "docx"}
            tokens.append(token)
            numbers.extend(_amount_matches(text, bbox, confidence=0.8, source="docx"))
        if tokens:
            lines.append(GridLine(index=len(lines), text=" | ".join(str(cell or "").strip() for cell in cells),
                                  bbox=[min(item["bbox"][0] for item in tokens), min(item["bbox"][1] for item in tokens),
                                        max(item["bbox"][2] for item in tokens), max(item["bbox"][3] for item in tokens)],
                                  tokens=tokens, numeric_tokens=numbers, confidence=0.8))
    return lines


def docx_table_grids(pages, grammar):
    from .docx_grid import build_docx_table_grids

    tables, _diagnostics = build_docx_table_grids(pages, grammar)
    return tables


def build_pdf_table_grids(pages, grammar=None, structure=None):
    grammar = grammar or load_grammar()[0]
    diagnostics = GridBuildDiagnostics(pages_seen=len(pages))
    region_provider = DeterministicRegionProvider()
    tables = []
    for page in pages:
        if "table_regions" in (page.geometry or {}):
            regions = regions_for_page(page)
            diagnostics.geometry_cache_hits += 1
        else:
            regions = region_provider.detect(page)
            diagnostics.geometry_cache_misses += 1
        diagnostics.regions_detected.extend(region.to_dict() for region in regions)
        page_tables, reasons = grids_from_page(page, grammar)
        if not page_tables:
            if reasons or page.visual_table_evidence or amount_tokens(page.raw or page.text):
                reason = reasons[0] if reasons else "no_table_recovered"
                diagnostics.rejected_pages.append({"page": page.page_number, "reason": reason})
                diagnostics.rejected_regions.append({
                    "page": page.page_number, "reasons": reasons,
                })
            continue
        diagnostics.table_candidates += len(page_tables)
        if len(page_tables) > 1:
            diagnostics.multi_table_pages.append(page.page_number)
        for table in page_tables:
            region = region_for_bbox(regions, table.bbox)
            if region is not None:
                table.evidence[0]["region_id"] = region.id
                table.evidence[0]["region_method"] = region.method
                for row in table.rows:
                    for cell in row.cells:
                        cell.region_id = region.id
        tables.extend(page_tables)
    diagnostics.tables_recovered = len(tables)
    _link_continuations(tables)
    if structure is not None:
        for table in tables:
            bind_table_context(table, structure)
        diagnostics.table_context_counts = dict(Counter(
            table.context_kind for table in tables
        ))
    return tables, diagnostics.to_dict()


def _pages_are_docx(pages) -> bool:
    return any(
        str(getattr(page, "node_type", "") or "") == "table_row"
        or str(getattr(page, "source_version", "") or "") == "python-docx"
        or str(getattr(page, "method", "") or "") == "docx"
        for page in pages
    )


def build_table_grids(pages, grammar=None, structure=None):
    if _pages_are_docx(pages):
        from .docx_grid import build_docx_table_grids

        return build_docx_table_grids(pages, grammar, structure)
    return build_pdf_table_grids(pages, grammar, structure)


def _inherit_continuation_headers(table, parent):
    """Copy header semantics only when the parent provides explicit evidence."""
    inherited = []
    if table.currency and not parent.currency:
        parent.currency = table.currency
    if table.unit and not parent.unit:
        parent.unit = table.unit
    if len(table.columns) == len(parent.columns):
        pairs = list(zip(table.columns, parent.columns))
    else:
        table_data = [
            column for column in table.columns
            if column.role != "note_reference"
        ]
        parent_data = [
            column for column in parent.columns
            if column.role != "note_reference"
        ]
        pairs = (
            list(zip(table_data, parent_data))
            if len(table_data) == len(parent_data)
            and len(table.columns) != len(parent.columns)
            else []
        )
    if pairs:
        for column, source in pairs:
            index = column.index
            changes = {}
            for key in ("period", "scope", "currency", "unit", "role"):
                value = getattr(column, key)
                parent_value = getattr(source, key)
                if (not value or value in ("unknown", "header_unbound")) and parent_value not in ("", "unknown", "header_unbound"):
                    setattr(column, key, dict(parent_value) if key == "period" else parent_value)
                    if key == "period":
                        changes["period"] = parent_value
                    else:
                        changes[key] = parent_value
            if changes:
                column.header_texts.append("续表继承:" + " | ".join(source.header_texts))
                inherited.append({"column": index, **changes})
            column.reasons = [
                reason for reason in column.reasons
                if not (reason == "period_unbound" and column.period.get("year"))
                and not (reason == "scope_unbound" and column.scope != "unknown")
                and not (reason == "currency_unbound" and column.currency)
                and not (reason == "unit_unbound" and column.unit)
            ]
            column.status = "header_bound" if not column.reasons else "header_pending"
    else:
        inherited.append({"reason": "column_count_mismatch"})
    table.currency = table.currency or parent.currency
    table.unit = table.unit or parent.unit
    if not table.header_rows:
        table.header_rows = list(parent.header_rows)
    table.evidence[0]["header_inherited_from"] = parent.id
    table.evidence[0]["header_inheritance"] = inherited
    table.status = "structure_recovered" if any(
        column.status == "header_bound" for column in table.columns
    ) else "field_pending"
    table.confidence = round(max(table.confidence, parent.confidence * 0.9), 3)


def _link_continuations(tables):
    previous = None
    for table in tables:
        table.reasons = list(dict.fromkeys(table.reasons))
        if previous is None:
            previous = table
            continue
        consecutive = (previous.page is not None and table.page is not None
                       and table.page == previous.page + 1)
        same_statement = table.statement_type == previous.statement_type and table.statement_type != "未知表格"
        continuation_title = any(marker in normalize_text(table.title) for marker in ("续", "續", "续表", "續表"))
        if consecutive and same_statement and (continuation_title or not table.title or table.title == previous.title):
            table.continuation_of = previous.id
            table.evidence[0]["continuation_link"] = {
                "parent_table_id": previous.id,
                "title_signature": normalize_text(table.title),
                "header_signature": normalize_text(" ".join(
                    text for column in table.columns for text in column.header_texts
                )),
            }
        previous = table
    by_id = {table.id: table for table in tables}
    for table in tables:
        parent = by_id.get(table.continuation_of or "")
        if parent is not None:
            _inherit_continuation_headers(table, parent)
