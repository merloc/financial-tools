"""Link financial statement note references to note tables and test their totals."""
from __future__ import annotations

import re
import hashlib
import unicodedata
from decimal import Decimal
from difflib import SequenceMatcher
from itertools import groupby
from pathlib import Path

import analysis_engine
import report_adapters
from audit_core.note_resolution import (CONFIRMED, DIAGNOSTICS, VERSION, candidate_record,
                                        compare_amounts, resolve_period, load_rules)
from audit_core.reference_binding import bind_references
from audit_core.extraction.note_tree import build_note_tree
from audit_core.extraction.regions import select_note_pages
from audit_core.presentation_rules import load_presentation_rules, select_presentation_rule
from audit_core.candidate_search import candidate_decisions
from audit_core.extraction.tables import table_from_rows
from audit_core.facts import facts_from_table

UNSIGNED_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
NUMBER = re.compile(rf"(?:[−-]?{UNSIGNED_AMOUNT}|\({UNSIGNED_AMOUNT}\)|[－–—―-])")
NOTE_MARKER = re.compile(r"\d{1,2}(?:\(\d{1,2}\))?(?:[/,、]\d{1,2}(?:\(\d{1,2}\))?)*")
NOT_APPLICABLE = {"不适用", "不適用"}
NOTES_SCOPE = re.compile(
    r"^(?:(\d{1,2}|[一二三四五六七八九十]+)[.、]?)?"
    r"(合并|合併|公司|母公司|本公司)(?:财务报表|財務報表)(?:主要)?(?:项目|項目)(?:附注|附註|注释|註釋)$"
)
PERIOD_HEADER = re.compile(r"(?:于|於|截至)?(20\d{2})(?:年(?:度|\d{1,2}月\d{1,2}[日號])?)?")
DATE_CONTINUATION = re.compile(r"\d{1,2}月\d{1,2}[日號]")
NET_HEADERS = {
    ("账面余额", "减值准备", "净值"),
    ("账面余额", "减值准备", "账面价值"),
    ("賬面餘額", "減值準備", "淨值"),
    ("帳面餘額", "減值準備", "淨值"),
}
CURRENCY_HEADERS = {("原币金额", "汇率", "人民币金额"), ("原幣金額", "匯率", "人民幣金額")}
TOTAL_LABEL = re.compile(r"(?:合计|总计|合計|總計|净值|淨值|账面价值|賬面值)")
TITLE_TEXT = r"[\u3400-\u9fff][^：:。；;]{0,40}"
SUMMARY_LABELS = {"合计", "总计", "合計", "總計"}
NET_LABELS = {"账面价值", "賬面值", "净值", "淨值"}


def compact(text):
    value = unicodedata.normalize("NFKC", text)
    return re.sub(r"[\s\u200b\u1160\uffa0\ufff0]+", "", value).replace("(续)", "").replace("(續)", "")


def amount(token):
    if token in ("－", "–", "—", "―", "-"):
        return Decimal(0)
    token = token.replace("−", "-")
    if token.startswith("(") and token.endswith(")"):
        token = "-" + token[1:-1]
    try:
        return Decimal(token.replace(",", ""))
    except Exception:
        return None


def references(marker):
    refs = []
    for item in re.split(r"[/,、]", marker):
        match = re.fullmatch(r"(\d{1,2})(?:\((\d{1,2})\))?", item)
        if match:
            refs.append((int(match.group(1)), int(match.group(2)) if match.group(2) else None))
    return refs


def _read_numbers(lines, start, width, allow_na=False):
    tokens = []
    for line in lines[start:start + width + 3]:
        token = compact(line)
        if NUMBER.fullmatch(token) or (allow_na and token in NOT_APPLICABLE):
            tokens.append(token)
            if len(tokens) > width:
                return None
        else:
            break
    if len(tokens) != width:
        return None
    values = [amount(token) for token in tokens]
    if not allow_na and any(value is None for value in values):
        return None
    return tokens, values


def _statement_columns(section, profile):
    if section.get("columns"):
        return section["columns"]
    if profile == "新华保险":
        return [{"scope": scope, "period": year} for scope in section["scopes"] for year in section["years"]]
    return section.get("columns", [])


def _main_note_rows(section, columns):
    rows = []
    width = len(columns)
    if width < 2:
        return rows
    for page in section["pages"]:
        lines = [line.strip() for line in (page.get("raw") or page.get("text", "")).splitlines() if line.strip()]
        positions = _line_positions(page, lines)
        skip_until = 0
        for index in range(len(lines)):
            if index < skip_until:
                continue
            for span in (1, 2, 3):
                if index + span >= len(lines):
                    continue
                label_parts = lines[index:index + span]
                if any(NUMBER.fullmatch(compact(part)) or NOTE_MARKER.fullmatch(compact(part)) or
                       compact(part) in NOT_APPLICABLE or re.match(r"^(?:附注|附註|\(已重述|\(重述)", compact(part))
                       for part in label_parts):
                    continue
                label = "".join(label_parts).strip().lstrip("/／")
                label = re.sub(r"^(?:资产|資產|负债|負債|股东权益)[：:]", "", label)
                label = re.sub(r"^(?:20\d{2}年)?\d{1,2}月\d{1,2}日", "", label)
                marker = compact(lines[index + span])
                if not NOTE_MARKER.fullmatch(marker):
                    continue
                parsed = _read_numbers(lines, index + span + 1, width, allow_na=True)
                if not parsed:
                    continue
                tokens, values = parsed
                refs = references(marker)
                if not refs:
                    continue
                evidence = {"page": page["page"], "text": label + "  " + marker + "  " + "  ".join(tokens), "value": " ".join(tokens), "confidence": page["confidence"], "method": page["method"], "table": section["name"], "label": label}
                rows.append({"label": label, "refs": refs, "values": values, "tokens": tokens, "page": page["page"],
                             "confidence": page["confidence"], "evidence": evidence,
                             "bboxes": [positions.get(index + span + 1 + k) for k in range(width)]})
                skip_until = index + span + 1 + len(tokens)
                break
    return rows


def _line_positions(page, lines):
    positioned = []
    for i, spans in groupby(enumerate(page.get("words", ())),
                            key=lambda item: (item[1].get("block"), item[1].get("line", item[0]))):
        spans = [span for _, span in spans if span.get("bbox")]
        label = compact("".join(span["text"] for span in spans))
        if label:
            boxes = [span["bbox"] for span in spans]
            positioned.append((label, (min(b[0] for b in boxes), min(b[1] for b in boxes),
                                       max(b[2] for b in boxes), max(b[3] for b in boxes))))
    if not positioned:
        return {}
    raw_labels = [compact(line) for line in lines]
    labels = [label for label, _ in positioned]
    blocks = SequenceMatcher(None, raw_labels, labels, autojunk=False).get_matching_blocks()
    return {raw + i: positioned[pos + i][1] for raw, pos, size in blocks for i in range(size)}


def _note_heads(pages, fallback_scope="未知"):
    heads = []
    scope = fallback_scope or "未知"
    scope_basis = "inferred:single_statement_scope" if fallback_scope else "unbound"
    company_boundary = next((page["page"] for page in pages
                             if any(NOTES_SCOPE.fullmatch(compact(line)) and
                                    NOTES_SCOPE.fullmatch(compact(line)).group(2) in ("公司", "母公司", "本公司")
                                    for line in (page.get("raw") or page.get("text", "")).splitlines())), None)
    consolidated_cover = next((page["page"] for page in pages
                               if any(re.fullmatch(r"(?:合并|合併)(?:财务报表|財務報表)(?:附注|附註)(?:及.*)?",
                                                   compact(line))
                                      for line in (page.get("raw") or page.get("text", "")).splitlines()[:18])), None)
    parent_id = None
    namespace = ""
    for page in pages:
        if scope == "未知" and (consolidated_cover is not None and page["page"] >= consolidated_cover or
                                 company_boundary is not None and page["page"] < company_boundary):
            scope = "合并"
            scope_basis = (f"heading:page:{consolidated_cover}" if consolidated_cover is not None
                           and page["page"] >= consolidated_cover else f"inferred:company_section:page:{company_boundary}")
        raw = (page.get("raw") or page.get("text", "")).splitlines()
        offsets = [i for i, line in enumerate(raw) if line.strip()]
        lines = [raw[i].strip() for i in offsets]
        positions = _line_positions(page, lines)
        page_heads = []
        for index, line in enumerate(lines):
            text = compact(line)
            continuation = bool(re.search(r"[（(][续續][）)]\s*$", line))
            scope_heading = NOTES_SCOPE.fullmatch(re.sub(r"^([一二三四五六七八九十]+)、", r"\1", text))
            if scope_heading:
                previous = compact(lines[index - 1]) if index else ""
                marker = scope_heading.group(1) or previous
                scope = "合并" if scope_heading.group(2) in ("合并", "合併") else "公司"
                scope_basis = f"heading:page:{page['page']}:line:{index + 1}"
                namespace = "items"
                parent_id = int(marker) if scope == "公司" and re.fullmatch(r"\d{1,2}", marker) else None
                if page_heads:
                    page_heads[-1]["end"] = index - (marker == previous and previous.isdecimal())
                continue
            if re.match(r"^[一二三四五六七八九十]+、(?:重要会计政策|重大会计政策|财务报表的编制|公司基本情况|税项|分部信息|关联方|风险管理)", text):
                namespace = "other"
                parent_id = None
                if page_heads:
                    page_heads[-1]["end"] = index
                continue
            if namespace == "other":
                continue

            note_id = None
            title = None
            end = index + 1
            combined = _numbered_heading(line)
            child = re.fullmatch(r"\((\d{1,2})\)(.*)", text)
            if child and not child.group(2) or re.fullmatch(r"\d{1,2}", text):
                if index + 1 >= len(lines) or NUMBER.fullmatch(compact(lines[index + 1])):
                    continue
                marker_box, title_box = positions.get(index), positions.get(index + 1)
                if marker_box and title_box:
                    marker_y = (marker_box[1] + marker_box[3]) / 2
                    title_y = (title_box[1] + title_box[3]) / 2
                    if title_box[0] <= marker_box[0] or abs(marker_y - title_y) > 4:
                        continue
                elif index and offsets[index] == offsets[index - 1] + 1 and NUMBER.fullmatch(compact(lines[index - 1])):
                    continue
            if child and page_heads:
                page_heads[-1]["end"] = min(page_heads[-1]["end"], index)
            if combined:
                note_id, title = int(combined.group(1)), compact(combined.group(2))
            elif child and parent_id is not None:
                note_id, title = int(child.group(1)), child.group(2)
                if not title and end < len(lines):
                    title = compact(lines[end])
                    end += 1
            elif re.fullmatch(r"\d{1,2}", text) and end < len(lines):
                note_id, title = int(text), compact(lines[end])
                continuation = bool(re.search(r"[（(][续續][）)]\s*$", lines[end]))
                end += 1
            if not note_id or not title or len(title) < 2 or not re.fullmatch(TITLE_TEXT, title):
                continue
            if any(term in title for term in ("年报", "年度", "第十二节", "财务报表项目附注", "財務報表項目附註")):
                continue
            ref = (parent_id, note_id) if parent_id is not None and child else (note_id, None)
            if not child:
                parent_id = note_id
            if page_heads:
                page_heads[-1]["end"] = min(page_heads[-1]["end"], index)
            page_heads.append({"ref": ref, "scope": scope, "scope_basis": scope_basis,
                               "namespace": namespace or "unclassified", "title": title, "continuation": continuation,
                               "page": page, "page_number": page["page"], "start": end,
                               "end": len(lines), "lines": lines, "positions": positions,
                               "heading_bbox": positions.get(index)})
        heads.extend(page_heads)
    return heads


def _label(label):
    label = re.sub(r"^[/／]*(?:[一二三四五六七八九十]+、)?", "", compact(label))
    label = re.sub(r"^(?:(?:其中|加|减|減|金融投资|金融投資|资产|資產|负债|負債|股东权益):)+", "", label)
    label = re.sub(r"^(?:(?:不适用|不適用)|(?:人民币|人民幣)[\d.]+元)+", "", label)
    return re.sub(r"\((?:注[0-9]*|\d{1,2})\)$", "", label)


def _same_label(left, right):
    return len(_label(left)) >= 2 and _label(left) == _label(right)


def _numbered_heading(line):
    return re.fullmatch(r"(?:附[注註]\s*)?(\d{1,2})(?:[.．、][\s\uffa0]*|[\s\uffa0]+)(.+)",
                        unicodedata.normalize("NFKC", line).replace("\u1160", " "))


def _total_label(label):
    return bool(TOTAL_LABEL.fullmatch(re.sub(r"\(\d{1,2}\)$", "", compact(label))))


def _period_at(lines, index):
    match = PERIOD_HEADER.fullmatch(lines[index])
    if not match:
        return None
    end = index + 1
    if end < len(lines) and DATE_CONTINUATION.fullmatch(lines[end]):
        end += 1
    annual = "年度" in lines[index] or (end < len(lines) and lines[end] == "止年度")
    if end < len(lines) and lines[end] == "止年度":
        end += 1
    header = "".join(lines[index:end])
    if re.search(r"1月1[日號]", header):
        return None
    return match.group(1), end, "flow" if annual else "balance" if "12月31" in header else None


def _period_pairs(lines):
    for index in range(len(lines)):
        first = _period_at(lines, index)
        if first and first[1] < len(lines):
            second = _period_at(lines, first[1])
            if second and first[0] != second[0]:
                yield index, second[1], [first[0], second[0]], [first[2], second[2]]


def _row(head, index, label, years, parsed, picks, role="", generic=False, *,
         header=(), number_start=None, period_types=(), restated=(), boxes=None):
    tokens, values = parsed
    positions = head.get("positions", {})
    number_start = index + 1 if number_start is None else number_start
    if re.search(r"^(?:年末|期末|年初|期初).*(?:余额|现金及现金|現金及現金)", label):
        period_types = ["opening" if re.match(r"年初|期初", label) else "balance"] * len(years)
    return {"label": label, "tokens": [tokens[i] for i in picks],
            "values": [values[i] for i in picks], "years": years,
            "columns": list(picks), "header": list(header), "role": role or "报告金额",
            "period_types": list(period_types), "restated": list(restated),
            "bboxes": list(boxes) if boxes is not None else [positions.get(number_start + i) for i in picks],
            "text": f"{label}  " + "  ".join(tokens) + (f"（{role}）" if role else ""),
            "generic_total": generic, "line_index": index,
            "page": head["page_number"], "confidence": head["page"]["confidence"],
            "method": head["page"]["method"]}


def _table_rows(head):
    lines = [compact(line) for line in head["lines"][:head["end"]]]
    start = head["start"]
    pairs = list(_period_pairs(lines[start:]))
    if not pairs:
        anchors = [(index, date) for index in range(start, len(lines))
                   if (date := _period_at(lines, index)) and date[2]]
        for j, (index, (year, data_start, kind)) in enumerate(anchors):
            end = anchors[j + 1][0] if j + 1 < len(anchors) else len(lines)
            if not any(token in {"(已重述)", "(重述)", "(經重列)"} for token in lines[data_start:data_start + 2]):
                continue
            for pos in range(data_start, end):
                if lines[pos] in SUMMARY_LABELS | NET_LABELS and (parsed := _read_numbers(lines[:end], pos + 1, 1)):
                    yield _row(head, pos, lines[pos], [year], parsed, (0,), generic=True,
                               header=lines[index:data_start + 1], period_types=(kind,), restated=(True,))
    for j, (period_start, period_end, years, period_types) in enumerate(pairs):
        end = start + (pairs[j + 1][0] if j + 1 < len(pairs) else len(lines) - start)
        data_start = start + period_end
        headers = tuple(lines[data_start:data_start + 6])
        roles = headers[:3] if len(headers) == 6 and headers[:3] == headers[3:] else ()
        widths = {2: ((0, 1), "")}
        if roles in NET_HEADERS:
            widths = {6: ((2, 5), f"每年取{roles[-1]}列")}
        elif roles in CURRENCY_HEADERS:
            widths[6] = ((2, 5), "每年取人民币金额列")
        elif roles:
            continue
        if roles:
            data_start += 6

        preamble = lines[start:start + period_start]
        competing_disclosure = any(len(line) > 28 and re.search(r"\d+(?:\.\d+)?(?:百萬|百万|億|亿|萬|万)(?:元|美元|港元)", line)
                                   for line in preamble)
        generic = j == 0 and not (head["continuation"] or competing_disclosure)
        for index in range(data_start, end):
            if not re.match(r"[\u3400-\u9fff]", lines[index]):
                continue
            for width, (picks, role) in widths.items():
                parsed = _read_numbers(lines[:end], index + 1, width)
                if parsed is None:
                    continue
                # Keep both the single-line label and possible wrapped labels.
                header = lines[start + period_start:data_start]
                flags = [None, True if any(x in {"(已重述)", "(重述)", "(經重列)"} for x in lines[data_start:data_start + 3]) else None]
                kwargs = {"header": header, "period_types": period_types, "restated": flags}
                yield _row(head, index, lines[index], years, parsed, picks, role, generic, **kwargs)
                for first in range(index - 1, max(data_start - 1, index - 3), -1):
                    part = lines[first]
                    if not re.match(r"[\u3400-\u9fff]", part) or part.endswith((":", "。")):
                        break
                    yield _row(head, index, "".join(lines[first:index + 1]), years, parsed, picks, role, **kwargs)


def _visual_rows(head, inherited=None):
    """Bind a two-period table by page coordinates, including explicitly marked continuations."""
    lines = [compact(line) for line in head["lines"][:head["end"]]]
    positions = head.get("positions", {})
    start = head["start"]
    anchors = []
    for index, end, years, kinds in _period_pairs(lines[start:]):
        date_cells = [(i, positions[i]) for i in range(start + index, start + end)
                      if i in positions and PERIOD_HEADER.fullmatch(lines[i])]
        if len(date_cells) != 2 or any(kind is None for kind in kinds):
            continue
        left, right = date_cells
        if left[1][2] + 12 >= right[1][0] or abs(left[1][1] - right[1][1]) > 6:
            continue
        stop = start + end
        flags = []
        for _, box in date_cells:
            flags.append(any(lines[i] in {"(已重述)", "(重述)", "(經重列)"}
                             and abs(positions[i][2] - box[2]) < 28
                             for i in range(stop, min(stop + 4, len(lines))) if i in positions))
        anchors.append((stop, [cell[1][2] for cell in date_cells], years, kinds,
                        lines[start + index:stop], flags, head["page_number"]))
    repeated_roles = {role for group in NET_HEADERS | CURRENCY_HEADERS for role in group}
    if not anchors and inherited and head["continuation"] and not any(
        PERIOD_HEADER.fullmatch(line) or line in repeated_roles for line in lines[start:]
    ):
        anchors.append((start, *inherited[1:]))
    for j, anchor in enumerate(anchors):
        data_start, column_ends, years, kinds, headers, flags, header_page = anchor
        end = anchors[j + 1][0] if j + 1 < len(anchors) else len(lines)
        numeric = [(i, positions[i]) for i in range(data_start, end)
                   if i in positions and NUMBER.fullmatch(lines[i])]
        for i in range(data_start, end):
            if i not in positions or not re.match(r"^[\u3400-\u9fff]", lines[i]) or len(lines[i]) > 60:
                continue
            box = positions[i]
            same_line = [(k, cell) for k, cell in numeric
                         if cell[0] >= box[2] and abs(cell[3] - box[3]) <= 4]
            if len(same_line) != 2:
                continue
            same_line.sort(key=lambda item: item[1][2])
            if any(abs(cell[2] - x) > 21 for (_, cell), x in zip(same_line, column_ends)):
                continue
            tokens = [lines[k] for k, _ in same_line]
            row = _row(head, i, lines[i], years, (tokens, [amount(token) for token in tokens]), (0, 1),
                       header=headers, boxes=[cell for _, cell in same_line],
                       period_types=kinds, restated=[True if flag else None for flag in flags])
            yield {**row, "header_page": header_page}, anchor


def _note_tables(head, previous):
    rows = [*_table_rows(head), *_balance_rows(head), *_movement_rows(head), *_contract_rows(head)]
    bound_rows = {(row["line_index"], tuple(row["years"])) for row in rows}
    latest = None
    for row, anchor in _visual_rows(head, previous):
        latest = anchor
        if (row["line_index"], tuple(row["years"])) not in bound_rows:
            rows.append(row)
    return rows, latest


def _balance_rows(head):
    """Extract year-end figures from explicitly labelled balance movements."""
    lines = [compact(line) for line in head["lines"][:head["end"]]]
    start, end = head["start"], len(lines)
    annual = re.compile(r"(20\d{2})年度")
    december = re.compile(r"(20\d{2})年(?:12月31日)?")
    for index in range(start, end):
        year = annual.fullmatch(lines[index])
        if year:
            first = next((i for i in range(index + 1, end) if NUMBER.fullmatch(lines[i])), end)
            if first == end:
                continue
            header = lines[index + 1:first - 1]
            year_end = year.group(1)
            if header[:4] == ["年初余额", "本年增加", "本年减少", "年末余额"]:
                totals = [(pos, parsed) for pos in range(first, end)
                          if lines[pos] in SUMMARY_LABELS and (parsed := _read_numbers(lines, pos + 1, 4))]
                if totals:
                    pos, parsed = totals[-1]
                    if len(totals) == 1 or "辞退福利" in lines[totals[-2][0]:pos]:
                        yield {**_row(head, pos, lines[pos], [year_end], parsed, (3,), "取总计行年末余额列",
                                      period_types=("balance",)),
                               "match_label": head["title"]}
            if header and header[-1] in {"原值", "原价", "成本"}:
                for pos in range(first, end - 1):
                    if lines[pos] not in NET_LABELS or lines[pos + 1] not in {"年末", "年末余额"}:
                        continue
                    width = _number_count(lines, pos + 2)
                    if width != 1 and header[-2] not in SUMMARY_LABELS:
                        continue
                    parsed = _read_numbers(lines, pos + 2, width) if width else None
                    if parsed:
                        label = f'{head["title"]} {lines[pos]} {lines[pos + 1]}'
                        row = _row(head, pos, label, [year_end], parsed, (width - 1,), "取年末账面价值",
                                   number_start=pos + 2, header=header, period_types=("balance",))
                        yield {**row, "match_label": head["title"]}
        date = december.fullmatch(lines[index])
        if not date or ("12月31日" not in lines[index] and lines[index + 1:index + 2] != ["12月31日"]):
            continue
        after_date = index + (2 if lines[index + 1:index + 2] == ["12月31日"] else 1)
        if lines[after_date:after_date + 4] == ["存放银行", "存放形式", "存期", "金额"]:
            stop = next((i for i in range(after_date, end) if december.fullmatch(lines[i])), end)
            for pos in range(after_date + 4, stop):
                if lines[pos] in SUMMARY_LABELS and (parsed := _read_numbers(lines, pos + 1, 1)):
                    yield {**_row(head, pos, lines[pos], [date.group(1)], parsed, (0,), "取金额列",
                                  period_types=("balance",)),
                           "match_label": head["title"]}


def _number_count(lines, start):
    end = start
    while end < len(lines) and NUMBER.fullmatch(lines[end]):
        end += 1
    return end - start


def _movement_rows(head):
    """Parse tables with dates on either side of movement columns."""
    lines = [compact(line) for line in head["lines"][:head["end"]]]
    dates = []
    date_pattern = re.compile(r"(20\d{2})年(1月1日|12月31日)")
    for i in range(head["start"], len(lines)):
        match = date_pattern.fullmatch(lines[i])
        end = i + 1
        if not match and end < len(lines):
            match = date_pattern.fullmatch(lines[i] + lines[end])
            end += 1
        if match:
            dates.append((i, end, *match.groups()))
    for opening, closing in zip(dates, dates[1:]):
        if closing[3] != "12月31日":
            continue
        header = "".join(lines[opening[1]:closing[0]])
        oci_component = "其他综合收益本期结转至留存收益"
        if opening[3] == "1月1日" and opening[2] == closing[2] and header.replace(oci_component, "") == (
                "当期所得税前发生额其他综合收益本年转出所得税影响合计税后归属于母公司股东税后归属于少数股东"):
            extra = int(oci_component in header)
            targets = {"合计": (8 + extra, ((head["title"], 7 + extra, "期末累计余额"),
                                      ("其他综合收益的税后净额", 4 + extra, "当期税后合计")))}
        elif ((opening[3] == "12月31日" and int(closing[2]) == int(opening[2]) + 1) or
              (opening[3] == "1月1日" and opening[2] == closing[2])):
            if header == "本年新增本年计入其他收益本年计入在建工程":
                targets = {"与资产相关的政府补助": (5, ((head["title"], 4, "期末余额"),))}
            elif header == "本年增减变动" and [s.replace("╱", "/") for s in lines[closing[1]:closing[1] + 4]] == ["发行新股", "送股/转股", "其他", "小计"]:
                targets = {"合计": (6, ((head["title"], 5, "期末余额"),))}
            else:
                continue
        else:
            continue
        stop = next((i for i, *_ in dates if i >= closing[1]), len(lines))
        for pos in range(closing[1], stop):
            if lines[pos] not in targets:
                continue
            width, selections = targets[lines[pos]]
            if parsed := _read_numbers(lines[:stop], pos + 1, width):
                for label, pick, role in selections:
                    row = _row(head, pos, lines[pos], [closing[2]], parsed, (pick,), role,
                               header=lines[opening[0]:closing[1]],
                               period_types=("flow" if "当期" in role else "balance",))
                    if "当期" in role and oci_component in header:
                        transfers = [i for i in range(closing[1], pos) if lines[i] == "其他综合收益转入留存收益"]
                        transfer = _read_numbers(lines[:pos], transfers[0] + 1, width) if len(transfers) == 1 else None
                        if transfer is None:
                            continue
                        row["values"] = [parsed[1][pick] - transfer[1][pick]]
                        row["tokens"] = [f"{parsed[0][pick]} − {transfer[0][pick]}"]
                        row["text"] += f"；扣除其他综合收益转入留存收益 {transfer[0][pick]}"
                        row["role"] = "当期税后合计扣除直接转入留存收益"
                        row["component_bboxes"] = [head.get("positions", {}).get(transfers[0] + 1 + pick)]
                    yield {**row, "match_label": label}


def _contract_rows(head):
    account = head["title"]
    if account not in {"保险合同负债", "分出再保险合同资产"}:
        return
    lines = [compact(line) for line in head["lines"][:head["end"]]]
    start = head["start"]
    groups = ["未采用保费分配法计量的合同", "采用保费分配法计量的合同"]
    for i in range(start, len(lines) - 1):
        if lines[i:i + 2] != groups:
            continue
        first = next((j for j in range(i + 2, len(lines)) if lines[j] == "年初的" + account), len(lines))
        header = lines[i + 2:first]
        years = [line[:4] for line in header if re.fullmatch(r"20\d{2}年度", line)]
        if len(years) != 1 or header.count("合计") != 2:
            continue
        # Two adjacent groups partition the entire population. Verify the
        # disclosed subtotals against their constituent columns before using them.
        for pos in range(first, len(lines)):
            if lines[pos] != "年末的" + account:
                continue
            parsed = _read_numbers(lines, pos + 1, 9)
            if not parsed:
                continue
            tokens, values = parsed
            if abs(sum(values[:3]) - values[3]) > 1 or abs(sum(values[4:8]) - values[8]) > 1:
                continue
            row = _row(head, pos, lines[pos], years, parsed, (3, 8), "未采用和采用保费分配法的两列合计相加",
                       header=header, period_types=("balance",))
            row["values"] = [values[3] + values[8]]
            row["tokens"] = [f"{tokens[3]} + {tokens[8]}"]
            yield {**row, "match_label": account}


def _supplementary_rows(pages, equity_pages, heads):
    """Find named comparable disclosures outside the cited note."""
    segment_pages = {head["page_number"] for head in heads
                     if head["scope"] == "合并" and head["title"] == "分部信息"}
    rows = {}
    def column_index(positions, header_range, label, number_start, width):
        headers = [positions[i][2] for i in header_range if i in positions and label in lines[i]]
        values = [(i, positions.get(number_start + i)) for i in range(width)]
        if len(headers) != 1 or any(box is None for _, box in values):
            return None
        matches = [i for i, box in values if abs(box[2] - headers[0]) <= 22]
        return matches[0] if len(matches) == 1 else None
    equity_numbers = {page["page"] for page in equity_pages}
    for page in pages:
        number = page["page"]
        if number not in segment_pages and number not in equity_numbers:
            continue
        lines = [compact(line) for line in (page.get("raw") or page.get("text", "")).splitlines() if compact(line)]
        head = {"scope": "合并", "page": page, "page_number": number, "lines": lines}
        head["positions"] = _line_positions(page, lines)
        for index, label in enumerate(lines):
            year = re.fullmatch(r"(20\d{2})年度", label)
            if number in segment_pages and year:
                header_end = next((i for i in range(index + 1, min(index + 12, len(lines)))
                                   if lines[i] == "合计"), None)
                header_start = next((i for i in range(index + 1, header_end or index + 1)
                                     if lines[i] == "项目"), None)
                if header_start is None or header_end is None or "抵销" not in lines[header_start:header_end]:
                    continue
                width = header_end - header_start
                for pos in range(header_end + 1, len(lines)):
                    account = _label(lines[pos])
                    if account not in {"承保财务损失", "分出再保险财务收益"}:
                        continue
                    parsed = _read_numbers(lines, pos + 1, width)
                    pick = column_index(head["positions"], range(header_start, header_end + 1), "合计", pos + 1, width)
                    if parsed and pick is not None and pick == width - 1 and abs(sum(parsed[1][:pick]) - parsed[1][pick]) <= 1:
                        current = {**head, "title": "分部信息"}
                        row = _row(current, pos, lines[pos], [year.group(1)], parsed, (pick,), "取含抵销的合计列",
                                   header=lines[header_start:header_end + 1], period_types=("flow",))
                        rows.setdefault(account, []).append((current, [], row))
            if number not in equity_numbers:
                continue
            year = re.fullmatch(r"(20\d{2})年12月31日止年度", label)
            if not year:
                continue
            first = next((pos for pos in range(index + 1, len(lines))
                          if lines[pos] == year.group(1) + "年1月1日"), None)
            if first is None or "归属于母公司股东的股东权益" not in lines[index + 1:first]:
                continue
            for pos in range(first + 1, len(lines)):
                if lines[pos] != year.group(1) + "年12月31日":
                    continue
                width = _number_count(lines, pos + 1)
                if width < 3:
                    continue
                if parsed := _read_numbers(lines, pos + 1, width):
                    current = {**head, "title": "合并股东权益变动表"}
                    for account, header_part in (("盈余公积", "盈余公积"), ("未分配利润", "利润")):
                        pick = column_index(head["positions"], range(index + 1, first), header_part, pos + 1, width)
                        if pick is None:
                            continue
                        row = _row(current, pos, f"{lines[pos]} {account}", [year.group(1)], parsed,
                                   (pick,), f"取{account}期末余额列",
                                   header=lines[index:first], period_types=("balance",))
                        rows.setdefault(account, []).append((current, [], row))
    return rows


def _internal_components(head, rows, total):
    if len(total["years"]) != 2 or not total.get("generic_total"):
        return []
    rows = [row for row in rows if row.get("generic_total") and
            (_total_label(row["label"]) or row["label"] in ("小计", "小計"))]
    if total not in rows:
        return []
    before = rows[:rows.index(total)]
    if not before or any(compact(row["label"]) not in ("小计", "小計") for row in before):
        return []
    if len(before) < 2:
        return []
    between = head["lines"][before[0]["line_index"] + 1:total["line_index"]]
    if any(compact(line).startswith(("减:", "減:", "加:")) for line in between):
        return []
    return before


def _evidence(row, note_name):
    return {"page": row["page"], "text": row["text"], "value": " ".join(row["tokens"]), "confidence": row["confidence"], "method": row["method"], "table": note_name, "label": row["label"]}


def _label_key(label):
    return hashlib.sha1(compact(label).encode("utf-8")).hexdigest()[:8]


def _pending_link(source, section, main_row, reference, scope, columns, candidate_heads,
                  periods=None, *, code, candidates=()):
    reason, action = DIAGNOSTICS[code]
    periods = periods or list(dict.fromkeys(str(column.get("period", "")) for column in columns if column.get("scope") == scope))
    note_ref = f"{reference[0]}{f'({reference[1]})' if reference[1] else ''}"
    candidate_pages = sorted({head["page_number"] for head in candidate_heads})
    candidate_note = f"候选附注页码：{', '.join(map(str, candidate_pages[:12]))}" if candidate_pages else "未识别到对应附注标题页"
    result_id = f"NOTE-PENDING-{reference[0]}-{reference[1] or 0}-{scope}-{main_row['page']}-{_label_key(main_row['label'])}-{','.join(periods)}"
    return {
        "id": result_id,
        "category": "附注待确认",
        "scope": f"{scope} {'/'.join(periods)}".strip(),
        "description": f"主表{main_row['label']}引用附注{note_ref} · {reason}",
        "formula": f"主表金额 ↔ 附注{note_ref}对应科目金额",
        "template_calculated": "", "template_disclosed": "", "template_status": "",
        "template_note": f"{reason}。{candidate_note}。{action}。",
        "severity": "—", "calculated": None, "arithmetic_difference": None,
        "status": "待人工复核", "source_id": source["id"], "source_name": source["name"],
        "evidence": [main_row["evidence"]], "evidence_count": 1,
        "confidence": main_row["confidence"], "review": None,
        "disclosed": " / ".join(str(value) for column, value in zip(columns, main_row["values"])
                                     if value is not None and column.get("scope") == scope
                                     and str(column.get("period", "")) in periods),
        "engine": "附注配对待确认",
        "resolution_status": "UNRESOLVED", "reason_code": code, "suggested_action": action,
        "reconciliation_status": "NOT_RUN", "candidates": list(candidates),
        "candidate_pages": candidate_pages, "note_reference": note_ref,
        "periods": periods,
        "requested_source": "CITED_NOTE", "actual_source": None,
        "note_headings": [{"page": h["page_number"], "scope": h["scope"], "title": h["title"],
                           "bbox": h.get("heading_bbox")} for h in candidate_heads],
    }


def _document_diagnostic(source, code):
    reason, action = DIAGNOSTICS[code]
    return dict(id=f"NOTE-COVERAGE-{code}", source_id=source["id"], source_name=source["name"],
                status="待人工复核", category="附注分析覆盖", engine="附注配对待确认",
                description=reason, scope="", formula="", calculated=None, disclosed=None,
                arithmetic_difference=None, evidence=[], evidence_count=0, confidence=0,
                severity="—", review=None, template_note=action, suggested_action=action,
                resolution_status="UNRESOLVED", reconciliation_status="NOT_RUN", reason_code=code,
                candidates=[], template_calculated="", template_disclosed="", template_status="")


def _measurement(page, default, lines=()):
    # Local table declarations take precedence over page or report declarations.
    for text in ("\n".join(lines), (page.get("raw") or page.get("text") or "")[:500]):
        match = re.search(r"(?:金额单位(?:为|[:：])\s*|^\s*(?=百[万萬]美元|港币百万元|人民币百万元))"
                          r"(人民币|人民幣|美元|港币|港幣)?\s*(百万|百萬|千|万|萬)?(美元|港元|元)?",
                          text, re.M)
        if match and any(match.groups()):
            prefix, scale, suffix = match.groups()
            currency = {"人民幣": "人民币", "港幣": "港币", "港元": "港币"}.get(prefix or suffix, prefix)
            currency = currency or ("美元" if suffix == "美元" else "港币" if suffix == "港元" else default[0])
            scale = (scale or "").replace("萬", "万")
            return currency, scale + {"美元": "美元", "港币": "港元"}.get(currency, "元")
    return default


def _matching_rows(head, rows, main_label, reference, equivalent, named_rows, context_rows, vocabulary, section):
    same_title = _same_label(head["title"], main_label)
    mapped_row = named_rows.get(head["title"], {}).get(main_label)
    context_rule = context_rows.get(head["title"], {}).get(main_label)
    explicit_row = any(_label(row.get("match_label", row["label"])) == main_label for row in rows)
    main_terms = {t["id"] for t in vocabulary.match(main_label, statement=section)} if vocabulary else set()
    for row in rows:
        row_label = _label(row.get("match_label", row["label"]))
        exact = equivalent.get(row_label, row_label) == equivalent.get(main_label, main_label)
        net_tax = (main_label in {"递延所得税资产", "递延所得税负债"} and
                   row_label == main_label + "列示净额")
        generic = same_title and row.get("generic_total") and _total_label(row["label"])
        alias = mapped_row and row_label == mapped_row
        row_terms = {t["id"] for t in vocabulary.match(row_label, statement=section)} if vocabulary and main_terms else set()
        vocabulary_match = len(main_terms) == 1 and main_terms == row_terms
        rejection = None
        if generic and explicit_row and not exact:
            rejection = "附注另有明确命名的科目行"
        if generic and compact(row["label"]) in SUMMARY_LABELS:
            net_rows = [other for other in rows if other["line_index"] > row["line_index"]
                        and other["years"] == row["years"] and other["header"] == row["header"]
                        and compact(other["label"]) in NET_LABELS]
            if net_rows and any(
                re.match(r"(?:减|減):?(?:减值|減值)", compact(line))
                for line in head["lines"][row["line_index"]:net_rows[0]["line_index"]]
            ):
                rejection = "表内另列扣除减值准备后的净值"
            earlier_total = any(r["line_index"] < row["line_index"] and compact(r["label"]) in SUMMARY_LABELS for r in rows)
            if earlier_total and re.match(r"(?:非|未)上市", compact(head["lines"][row["line_index"] - len(row["columns"]) - 1])):
                rejection = "上市和非上市的分类汇总"
        if (main_label in {"递延所得税资产", "递延所得税负债"} and
                "互抵金额和列示净额" in head["title"] and not net_tax):
            rejection = "需要列示净额"
        if head["ref"] != reference and not (net_tax or "match_label" in row or exact or alias or vocabulary_match):
            rejection = "子附注行没有独立对应主表科目"
        basis = ("原文科目" if row_label == main_label else "等价标签" if exact else
                 "指定附注行" if alias else "列示净额" if net_tax else
                 "同名科目合计" if row_label == main_label + "合计" else
                 "同名附注汇总行" if generic else "JSON 术语" if vocabulary_match else None)
        if context_rule:
            prefix = [compact(line) for line in head["lines"][head["start"]:row["line_index"]]]
            if row_label in {_label(context_rule["row"]), main_label} and compact(context_rule["after"]) in prefix:
                # The nearest named subsection determines the scope of the disclosure.
                context = max(i for i, line in enumerate(prefix) if line == compact(context_rule["after"]))
                intervening = prefix[context + 1:]
                if not any(line.endswith(":") or line == row_label for line in intervening):
                    basis, rejection = "指定附注小节和行", None
                else:
                    rejection = "属于其他小节"
            else:
                rejection = "不属于指定附注小节和行"
        if not basis and main_terms.intersection(row_terms):
            rejection = "术语冲突"
        yield row, basis, rejection


def analyze(pages, source, meta, terminology=None, rule_snapshot=None, presentation_snapshot=None):
    if pages and all(page.get("method") == "unreadable" for page in pages):
        return [], [_document_diagnostic(source, "EXTRACTION_ERROR")]
    company = meta.get("company", "")
    if "新华保险" in company:
        profile = "新华保险"
        sections = analysis_engine.discover(pages)
    elif "中国人寿" in company:
        profile = "中国人寿"
        sections = report_adapters.discover(pages, profile)
    elif "友邦" in company:
        profile = "友邦保险"
        sections = report_adapters.discover(pages, profile)
    else:
        return [], [_document_diagnostic(source, "NOT_SUPPORTED_PROFILE")]

    note_pages, note_regions = select_note_pages(pages, sections)
    section_scopes = list(dict.fromkeys(scope for section in sections for scope in section.get("scopes", []) if scope))
    fallback_scope = section_scopes[0] if len(section_scopes) == 1 else "未知"
    heads = _note_heads(note_pages, fallback_scope)
    source["note_regions"] = note_regions
    source["note_tree"] = [node.to_dict() for node in build_note_tree(heads)]
    aliases, rules_meta = rule_snapshot or load_rules(Path(__file__).resolve().parent / "config")
    presentation, presentation_meta = presentation_snapshot or load_presentation_rules(
        Path(__file__).resolve().parent / "config" / "presentation_rules.json")
    source["presentation_rules"] = presentation_meta
    equivalent = {_label(label): _label(group[0]) for group in aliases["equivalent_labels"] for label in group}
    named_rows = {**(aliases.get("xinhua_rows_by_note_title", {}) if profile == "新华保险" else {}),
                  **aliases.get("rows_by_note_title", {})}
    default_money = ("美元", "百万美元") if profile == "友邦保险" else ("人民币", "百万元")
    supporting = {}
    if profile == "新华保险":
        equity_pages = [page for section in sections if section["name"] == "合并股东权益变动表"
                        for page in section["pages"]]
        supporting = _supplementary_rows(pages, equity_pages, heads)
    indexed = {}
    parsed = {}
    preceding_headers = {}
    source["note_tables"] = []
    note_table_objects = []
    for head in heads:
        key = (head["scope"], head["ref"], head["title"])
        indexed.setdefault(key[:2], []).append(head)
        previous = preceding_headers.get(key)
        rows, header = _note_tables(head, previous[1] if previous and previous[0] + 1 == head["page_number"] else None)
        if rows:
            table = table_from_rows(head, rows)
            source["note_tables"].append(table.to_dict())
            note_table_objects.append(table)
        parsed[(head["page_number"], head["start"])] = rows
        if header:
            preceding_headers[key] = (head["page_number"], header)
    results, catalog = [], []
    for section in sections:
        if section["name"] not in ("资产负债表", "利润表", "现金流量表", "收入表", "全面收入表"):
            continue
        columns = _statement_columns(section, profile)
        for main_row in _main_note_rows(section, columns):
            scope_bindings = bind_references(main_row["refs"], columns, indexed, main_row["label"])
            for reference in main_row["refs"]:
                target_scope = scope_bindings[reference]
                if target_scope is None:
                    results.append(_pending_link(source, section, main_row, reference, "未知口径", columns, [],
                                                 code="SCOPE_UNBOUND"))
                    continue
                active_columns = [c for c, value in zip(columns, main_row["values"])
                                  if c["scope"] == target_scope and value is not None]
                if not active_columns:
                    continue
                reference_heads = list(indexed.get((target_scope, reference), []))
                if reference[1] is None:
                    reference_heads += [head for (scope, ref), group in indexed.items()
                                        if scope == target_scope and ref[0] == reference[0] and ref[1] is not None
                                        for head in group]
                matches, observed = {}, {}
                main_label = _label(main_row["label"])
                main_money = _measurement(section["pages"][0], default_money)
                for candidate in reference_heads:
                    cache_key = (candidate["page_number"], candidate["start"])
                    rows = parsed[cache_key]
                    note_money = _measurement(candidate["page"], default_money, rows[0]["header"] if rows else ())
                    for row, basis, rejection in _matching_rows(candidate, rows, main_label, reference, equivalent,
                                                               named_rows, aliases.get("context_rows", {}), terminology,
                                                               section["name"]):
                        for index, _ in enumerate(row["years"]):
                            entry = candidate_record(candidate, row, index, basis,
                                                     "NOTE_CHILD_TABLE" if candidate["ref"] != reference else "CITED_NOTE",
                                                     note_money, rejection or (None if basis else "行与主表科目尚未建立对应"))
                            if entry["id"] not in observed or entry["score"]["行匹配"] > observed[entry["id"]]["score"]["行匹配"]:
                                observed[entry["id"]] = entry
                            if basis and not rejection:
                                matches.setdefault(entry["id"], (entry, candidate, rows, row, index))
                supplementary = False
                fallback_titles = aliases.get("related_sources", {})
                if (not matches and target_scope == "合并" and main_label in supporting and
                        any(head["title"] == fallback_titles[main_label] for head in reference_heads)):
                    supplementary = True
                    for candidate, rows, row in supporting[main_label]:
                        for index, _ in enumerate(row["years"]):
                            source_type = "SEGMENT_DISCLOSURE" if candidate["title"] == "分部信息" else "RELATED_STATEMENT"
                            entry = candidate_record(candidate, row, index, "配置允许的相关报表", source_type,
                                                     _measurement(candidate["page"], default_money))
                            matches[entry["id"]] = (entry, candidate, rows, row, index)
                            observed[entry["id"]] = entry
                if not matches:
                    opposite = [head for (scope, ref), group in indexed.items()
                                if scope != target_scope and ref == reference for head in group]
                    if not reference_heads:
                        code = "SCOPE_CONFLICT" if opposite else "NOT_FOUND_NOTE"
                    elif any(h["title"] == fallback_titles.get(main_label) for h in reference_heads):
                        code = "DISCLOSURE_NOT_SEPARATE"
                    elif any(c["rejection"] == "术语冲突" for c in observed.values()):
                        code = "CONCEPT_AMBIGUOUS"
                    elif observed:
                        code = "COLUMN_NOT_BOUND" if any(c["rejection"] == "需要列示净额" for c in observed.values()) else "CONCEPT_NOT_MATCHED"
                    elif any(h["continuation"] for h in reference_heads):
                        code = "CONTINUATION_UNBOUND"
                    else:
                        code = "TABLE_NOT_RECOGNIZED"
                    results.append(_pending_link(source, section, main_row, reference, target_scope or "未知口径",
                                                 columns, reference_heads or opposite,
                                                 [str(c["period"]) for c in active_columns], code=code,
                                                 candidates=observed.values()))
                    results[-1]["candidate_decisions"] = candidate_decisions(
                        observed.values(), scope=target_scope, period=active_columns[0]["period"],
                        period_type="balance" if section["name"] == "资产负债表" else "flow",
                        currency=main_money[0], unit=main_money[1])
                    continue

                note_prefix = f"附注{reference[0]}{f'({reference[1]})' if reference[1] else ''}"
                selected_rows = {}
                pending_periods = {}
                period_type = ("balance" if section["name"] == "资产负债表" or
                               re.search(r"(?:年末|期末|年初|期初).*余额|(?:年末|期末)现金", main_label) else "flow")
                for column_index, column in enumerate(columns):
                    if column.get("scope") != target_scope or main_row["values"][column_index] is None:
                        continue
                    period = str(column.get("period", ""))
                    code, entry = (resolve_period([item[0] for item in matches.values()], period, period_type, main_money,
                                                  column.get("restated")) if main_row["confidence"] >= 0.8
                                   else ("OCR_LOW_CONFIDENCE", None))
                    if code != CONFIRMED:
                        pending_periods.setdefault(code, []).append(period)
                        continue
                    _, period_note, note_rows, period_row, value_index = matches[entry["id"]]
                    year = entry["period"]
                    selected_rows[year] = (period_note, note_rows, period_row)
                    main_value = main_row["values"][column_index]
                    note_value = period_row["values"][value_index]
                    confidence = min(main_row["confidence"], period_row["confidence"])
                    presentation_rule = select_presentation_rule(
                        presentation, section["name"], main_row["label"], period_note["title"])
                    reconciliation, status, difference, comparison_trace = compare_amounts(
                        main_value, note_value, confidence, main_unit=main_money[1], note_unit=entry["unit"],
                        main_raw=main_row["tokens"][column_index], note_raw=entry["raw_amount"],
                        presentation_rule=presentation_rule)
                    explanations = {
                        "SIGN_CONVENTION_DIFFERENCE": "金额大小一致。主表与附注列示方向相反，请核对符号约定。",
                        "SIGN_AND_VALUE_DIFFERENCE": "主表与附注的符号及绝对金额均不同，请复核列示和差额。",
                        "MATCHED_AFTER_PRESENTATION_MAPPING": "按有依据的列示方向规则转换后相符，原始金额和规则已保留。",
                    }
                    explanation = explanations.get(reconciliation, "按主表附注编号、科目、口径和期间配对")
                    if presentation_rule:
                        explanation += f" 规则 {presentation_rule['id']}：{presentation_rule['evidence']}"
                    if supplementary:
                        explanation = f"改用同口径的{period_note['title']}核对。{explanation}"
                    result_id = f"NOTE-LINK-{reference[0]}-{reference[1] or 0}-{target_scope}-{year}-{main_row['page']}-{_label_key(main_row['label'])}"
                    period_name = period_note["title"] if supplementary else f"{note_prefix} {period_note['title']}"
                    results.append({
                        "id": result_id, "category": "附注主表核对", "scope": f"{target_scope} {year}",
                        "description": f"主表{main_row['label']} ↔ {period_name}", "formula": "主表披露值 - 附注取数",
                        "template_calculated": "", "template_disclosed": "", "template_status": "", "template_note": explanation,
                        "severity": "中" if status == "不一致" else "—",
                        "calculated": comparison_trace["normalized_note"],
                        "arithmetic_difference": str(difference) if difference is not None else None, "status": status,
                        "source_id": source["id"], "source_name": source["name"],
                        "evidence": [{**main_row["evidence"], "value": main_row["tokens"][column_index], "period": period,
                                      "bbox": main_row["bboxes"][column_index], "scope": target_scope},
                                     {**entry, "table": period_name, "value": entry["raw_amount"]}],
                        "evidence_count": 2, "confidence": confidence, "review": None, "disclosed": str(main_value),
                        "engine": "附注主表核对", "currency": main_money[0], "unit": main_money[1],
                        "source_unit": entry["unit"],
                        "note_reference": note_prefix, "source_type": entry["source_type"],
                        "requested_source": "CITED_NOTE", "actual_source": entry["source_type"],
                        "scope_basis": period_note.get("scope_basis", "legacy_default"),
                        "resolution_status": "RELATED_SOURCE_USED" if supplementary else CONFIRMED,
                        "reconciliation_status": reconciliation, "selected_candidate": entry["id"], "candidates": [entry],
                        "comparison_trace": comparison_trace,
                        "candidate_decisions": candidate_decisions(
                            observed.values(), scope=target_scope, period=period,
                            period_type=period_type, currency=main_money[0], unit=main_money[1]),
                    })
                    if not supplementary:
                        catalog.append({"name": period_name, "pages": [entry["page"]], "years": [year],
                                        "scopes": [target_scope], "auto": True})
                for code, periods in pending_periods.items():
                    results.append(_pending_link(source, section, main_row, reference, target_scope, columns,
                                                 reference_heads, periods, code=code, candidates=observed.values()))
                    results[-1]["candidate_decisions"] = candidate_decisions(
                        observed.values(), scope=target_scope, period=periods[0], period_type=period_type,
                        currency=main_money[0], unit=main_money[1])
                if not selected_rows:
                    continue
                note, note_rows, note_total = next(iter(selected_rows.values()))
                note_name = note["title"] if supplementary else f"{note_prefix} {note['title']}"
                components = _internal_components(note, note_rows, note_total)
                if components:
                    for value_index, period in enumerate(note_total["years"]):
                        if (value_index >= len(note_total["values"]) or period not in selected_rows
                                or selected_rows[period][2] is not note_total):
                            continue
                        component_values = [row["values"][value_index] for row in components if value_index < len(row["values"])]
                        if len(component_values) != len(components):
                            continue
                        calculated = sum(component_values, Decimal(0))
                        difference = calculated - note_total["values"][value_index]
                        confidence = min([note_total["confidence"], *(row["confidence"] for row in components)])
                        status = "待人工复核" if confidence < 0.8 else "一致" if abs(difference) <= Decimal(1) else "不一致"
                        results.append({"id": f"NOTE-SUM-{reference[0]}-{reference[1] or 0}-{note['scope']}-{period}", "category": "附注内部勾稽", "scope": f"{note['scope']} {period}", "description": f"{note_name}明细合计 = 附注汇总值", "formula": " + ".join(row["label"] for row in components), "template_calculated": "", "template_disclosed": "", "template_status": "", "template_note": "依据附注表格中明确列示的分项/小计核对", "severity": "中" if status == "不一致" else "—", "calculated": str(calculated), "arithmetic_difference": str(difference), "status": status, "source_id": source["id"], "source_name": source["name"], "evidence": [*(_evidence(row, note_name) for row in components), _evidence(note_total, note_name)], "evidence_count": len(components) + 1, "confidence": confidence, "review": None, "disclosed": str(note_total["values"][value_index]), "engine": "附注内部勾稽"})

    if not results:
        results.append(_document_diagnostic(source, "MAIN_TABLE_NOT_RECOGNIZED"))
    entity = str(meta.get("company") or "unknown")
    document_sha256 = str(source.get("sha256") or source.get("diagnostics", {}).get("input", {}).get("sha256") or "")
    source["amount_facts"] = [
        fact.to_dict() for table in note_table_objects
        for fact in facts_from_table(table, entity=entity, document_sha256=document_sha256)
    ]
    source["candidate_decisions"] = [
        decision for result in results for decision in result.get("candidate_decisions", [])
    ]
    for result in results:
        result["note_pipeline_version"] = VERSION
        result["note_rules"] = rules_meta
        result["document_sha256"] = source.get("diagnostics", {}).get("input", {}).get("sha256")
        result["terminology_sha256"] = terminology.digest if terminology else None
    unique_catalog = {}
    for item in catalog:
        key = (item["name"], item["pages"][0], tuple(item["scopes"]))
        prior = unique_catalog.setdefault(key, item)
        prior["years"] = list(dict.fromkeys(prior["years"] + item["years"]))
    unique_results = {item["id"]: item for item in results}
    return list(unique_catalog.values()), list(unique_results.values())
