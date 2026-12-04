"""TOC-first navigation and targeted OCR for annual reports.

The navigator deliberately separates three decisions that used to be implicit in
the full-document scan: where the table of contents is, how printed page numbers
map to PDF pages, and which pages belong to each primary statement.  Extraction
can then consume a verified candidate range instead of treating every page as an
equally likely statement page.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz

from .amounts import amount_tokens
from .document import _ocr_page, _data_amounts
from .methods import PDF_OCR, TARGET_OCR
from .page_roles import classify_page_role, statement_title_matches, structured_statement_target
from .structure import STATEMENT_ALIASES, compact, statement_title


TARGET_ORDER = (
    "资产负债表",
    "利润表",
    "股东权益变动表",
    "现金流量表",
    "附注",
    "补充资料",
)

PRIMARY_TARGETS = TARGET_ORDER[:4]

TARGET_ALIASES = {
    "资产负债表": ("资产负债表", "财务状况表", "資產負債表", "財務狀況表"),
    "利润表": ("利润表", "损益表", "損益表", "综合损益表", "綜合損益表", "收益表", "收入表", "全面收入表", "綜合收益表"),
    "股东权益变动表": ("股东权益变动表", "股東權益變動表", "权益变动表", "權益變動表"),
    "现金流量表": ("现金流量表", "現金流量表"),
    "附注": ("财务报表附注", "財務報表附註", "财务报表附注及重大会计政策", "財務報表附註及重大會計政策資料"),
    "补充资料": ("财务报表补充资料", "財務報表補充資料", "财务补充资料", "財務補充資料", "补充资料", "補充資料"),
}

TOC_HEADINGS = ("目录", "目錄", "contents", "tableofcontents")
PAGE_HEADINGS = ("页次", "頁次", "页码", "頁碼")
ROMAN = re.compile(r"^(?:[ivxlcdm]+)$", re.IGNORECASE)
PAGE_NUMBER = re.compile(r"^(?:[0-9]{1,4}|[ivxlcdm]+)$", re.IGNORECASE)
LEADING_MARKER = re.compile(
    r"^(?:第[一二三四五六七八九十百\d]+[章节部分编]|"
    r"[（(][一二三四五六七八九十百\d]+[）)]|"
    r"[一二三四五六七八九十百\d]+[、.．]|"
    r"[①-⑳]|"
    r"附录\s*[:：]?|附錄\s*[:：]?)"
)
DOT_LEADER = re.compile(r"(?:\.{3,}|…{2,}|·{3,})")



@dataclass(frozen=True)
class NavigationPolicy:
    """Tunable layout/OCR policy shared by all PDFs."""
    max_front_pages: int = 45
    toc_ocr_budget: int = 4
    target_ocr_budget: int = 16
    page_number_column_ratio: float = 0.52
    footer_page_y_ratio: float = 0.78
    footer_page_x_ratio: float = 0.45
    row_y_tolerance: float = 7.0
    target_search_radius: int = 24
    anchor_search_radius: int = 2
    max_anchor_probes_per_target: int = 5
    min_target_amounts: int = 4
    target_lines_per_amount: int = 8
    min_merge_confidence: float = 0.45


DEFAULT_NAVIGATION_POLICY = NavigationPolicy()


def _norm_title(value):
    text = compact(value)
    text = DOT_LEADER.sub("", text)
    text = LEADING_MARKER.sub("", text)
    text = re.sub(r"(?:第\s*)?[0-9]{1,4}$", "", text)
    text = text.strip(" .．:：-—_")
    return text


def classify_title(value):
    """Return the shared statement/category name represented by a title."""
    title = _norm_title(value)
    if not title:
        return ""
    if any(token in title for token in ("財務報表附註", "财务报表附注")):
        return "附注"
    if any(token in title for token in ("补充资料", "補充資料", "补充材料", "補充材料")):
        return "补充资料"
    if any(token in title for token in ("审计报告", "審計報告")):
        return "审计报告"
    if title.startswith(("财务报告", "財務報告")) or title in ("财务报告", "財務報告"):
        return "财务报告"
    statement = statement_title(title)
    if statement == "附注":
        return "附注"
    if statement:
        return statement
    for target, aliases in TARGET_ALIASES.items():
        for alias in aliases:
            if title == alias or title.endswith(alias):
                return target
    return ""


def _word_center(word):
    box = word.get("bbox")
    if not box:
        return None, None
    return (float(box[0]) + float(box[2])) / 2, (float(box[1]) + float(box[3])) / 2


def _word_rows(words):
    """Group words into visual rows, tolerating small OCR baseline shifts."""
    ordered = []
    for word in words or []:
        if not str(word.get("text") or "").strip() or not word.get("bbox"):
            continue
        _, center = _word_center(word)
        if center is None:
            continue
        ordered.append((center, float(word["bbox"][0]), word))
    ordered.sort(key=lambda item: (item[0], item[1]))
    rows = []
    for center, _, word in ordered:
        row = next((item for item in rows
                    if abs(item["center"] - center) <= max(3.0, min(8.0, (item["height"] + (word["bbox"][3] - word["bbox"][1])) / 4))), None)
        if row is None:
            row = {"center": center, "height": float(word["bbox"][3] - word["bbox"][1]), "words": []}
            rows.append(row)
        row["words"].append(word)
        count = len(row["words"])
        row["center"] = (row["center"] * (count - 1) + center) / count
        row["height"] = max(row["height"], float(word["bbox"][3] - word["bbox"][1]))
    for row in rows:
        row["words"].sort(key=lambda word: float(word["bbox"][0]))
        row["text"] = " ".join(str(word.get("text") or "").strip() for word in row["words"])
        row["bbox"] = [
            min(float(word["bbox"][0]) for word in row["words"]),
            min(float(word["bbox"][1]) for word in row["words"]),
            max(float(word["bbox"][2]) for word in row["words"]),
            max(float(word["bbox"][3]) for word in row["words"]),
        ]
    return sorted(rows, key=lambda item: item["center"])


def _page_lines(page):
    return [line.strip() for line in str(page.get("raw") or page.get("text") or "").splitlines() if line.strip()]


def _numeric_word(value):
    text = str(value or "")
    return _page_code(text) is not None or (
        bool(amount_tokens(text)) and any(character.isdigit() for character in text)
    )


def _page_code(value):
    raw = str(value or "").replace(" ", "").replace(",", "")
    if raw.isdigit() and PAGE_NUMBER.fullmatch(raw):
        number = int(raw)
        return number if number > 0 else None
    if ROMAN.fullmatch(raw):
        return raw.upper()
    return None


def _rightmost_page_code(row, width, policy=DEFAULT_NAVIGATION_POLICY):
    candidates = []
    for word in row["words"]:
        text = str(word.get("text") or "").strip()
        code = _page_code(text)
        if code is None:
            continue
        x0 = float(word["bbox"][0])
        if width and x0 >= width * policy.page_number_column_ratio:
            candidates.append((x0, code, word))
    if candidates:
        return max(candidates, key=lambda item: item[0])[1:]
    return None


def _line_page_code(line, width):
    text = compact(line)
    match = re.search(r"(?:\.{2,}|…{2,}|·{3,}|[ \t]{2,})([0-9]{1,4}|[ivxlcdm]+)$", str(line).strip(), re.IGNORECASE)
    if match:
        return _page_code(match.group(1)), None
    tokens = re.findall(r"[0-9]{1,4}|[ivxlcdm]+", text, re.IGNORECASE)
    if tokens:
        code = _page_code(tokens[-1])
        if code is not None:
            return code, None
    return None


def _ocr_attached(page):
    alternative = page.get("ocr_alternative") or {}
    return alternative.get("words") or [], float(alternative.get("confidence") or 0), alternative.get("method", PDF_OCR)


def _right_column_page_count(page, policy=DEFAULT_NAVIGATION_POLICY):
    width = float(page.get("width") or 0)
    count = 0
    for word in page.get("words") or []:
        bbox = word.get("bbox")
        if not bbox or _page_code(word.get("text")) is None:
            continue
        if not width or float(bbox[0]) >= width * policy.page_number_column_ratio:
            count += 1
    return count


def _page_has_toc_clue(page, policy=DEFAULT_NAVIGATION_POLICY):
    lines = _page_lines(page)
    compacted = [compact(line) for line in lines]
    if any(line.lower() in TOC_HEADINGS for line in compacted[:20]):
        return True
    if any(line in PAGE_HEADINGS or line.startswith(("页次", "頁次", "页码", "頁碼"))
           for line in compacted[:25]):
        return True
    dotted = sum(bool(DOT_LEADER.search(line)) for line in compacted[:100])
    numbered = sum(bool(re.search(r"(?:[0-9]{1,4}|[ivxlcdm]+)$", line, re.IGNORECASE))
                   for line in compacted[:100])
    if dotted >= 3 and numbered >= 3:
        return True
    standalone_targets = sum(
        bool(classify_title(line)) and 2 <= len(compact(line)) <= 45
        for line in compacted[:100]
    )
    if standalone_targets >= 2 and numbered >= 2 and not any(amount_tokens(line) for line in compacted[12:80]):
        return True
    # Some PDFs use custom font mappings that turn the text layer into
    # unreadable glyphs while preserving the right-hand page-number column.
    return _right_column_page_count(page, policy) >= 5


def parse_toc_page(page, policy=DEFAULT_NAVIGATION_POLICY):
    """Pair text-layer titles with text-layer or OCR page numbers by row."""
    width = float(page.get("width") or 0)
    original_rows = _word_rows(page.get("words") or [])
    ocr_words, ocr_confidence, ocr_method = _ocr_attached(page)
    ocr_rows = _word_rows(ocr_words)
    entries = []
    used_ocr_rows = set()

    for row in original_rows:
        center = row["center"]
        near_ocr = [item for item in ocr_rows if abs(item["center"] - center) <= policy.row_y_tolerance]
        numeric_words = []
        for item in near_ocr:
            used_ocr_rows.add(id(item))
            for word in item["words"]:
                if _page_code(word.get("text")) is not None:
                    numeric_words.append(word)
        code = None
        code_word = None
        if numeric_words:
            numeric_words.sort(key=lambda word: float(word["bbox"][0]))
            right = [word for word in numeric_words if not width or float(word["bbox"][0]) >= width * policy.page_number_column_ratio]
            chosen = (right or numeric_words)[-1]
            code = _page_code(chosen.get("text"))
            code_word = chosen
        if code is None:
            fallback = _rightmost_page_code(row, width, policy)
            if fallback:
                code, code_word = fallback
        title = " ".join(str(word.get("text") or "").strip() for word in row["words"])
        if not title:
            continue
        category = classify_title(title)
        if category == "财务报告" and code is None and float(row["bbox"][1]) < float(page.get("height") or 0) * 0.18:
            # A page heading is not a table-of-contents entry.
            continue
        if not category and not 2 <= len(_norm_title(title)) <= 80:
            continue
        if code is None and not category:
            continue
        entries.append({
            "title": _norm_title(title), "raw_title": title, "category": category,
            "printed_page": code, "source_pdf_page": page.get("page"),
            "bbox": list(row["bbox"]), "method": page.get("method", "unknown"),
            "confidence": round(float(page.get("confidence") or 0), 3),
            "number_method": ocr_method if code_word and ocr_words else "text",
        })

    # OCR can retain a title that the PDF text layer omits.  Add only rows
    # without a matching text-layer row, otherwise labels get duplicated.
    for row in ocr_rows:
        if id(row) in used_ocr_rows:
            continue
        code, code_word = _rightmost_page_code(row, width, policy) or (None, None)
        if code is None:
            continue
        title_words = [word for word in row["words"]
                       if word is not code_word and not _page_code(word.get("text"))]
        title = " ".join(str(word.get("text") or "").strip() for word in title_words)
        if not title:
            continue
        category = classify_title(title)
        if not category and not 2 <= len(_norm_title(title)) <= 80:
            continue
        entries.append({
            "title": _norm_title(title), "raw_title": title, "category": category,
            "printed_page": code, "source_pdf_page": page.get("page"),
            "bbox": list(row["bbox"]), "method": PDF_OCR,
            "confidence": round(ocr_confidence, 3), "number_method": PDF_OCR,
        })
    entries.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    return entries


def _footer_page_number(page, policy=DEFAULT_NAVIGATION_POLICY):
    width = float(page.get("width") or 0)
    height = float(page.get("height") or 0)
    candidates = []
    for source in (page.get("words") or [], (page.get("ocr_alternative") or {}).get("words") or []):
        for word in source:
            box = word.get("bbox")
            code = _page_code(word.get("text"))
            if not box or code is None or not height or float(box[1]) < height * policy.footer_page_y_ratio:
                continue
            if width and float(box[0]) < width * policy.footer_page_x_ratio:
                continue
            candidates.append((float(box[1]), float(box[0]), code))
    return max(candidates)[-1] if candidates else None


def _header_page_number(page, policy=DEFAULT_NAVIGATION_POLICY):
    width = float(page.get("width") or 0)
    height = float(page.get("height") or 0)
    candidates = []
    for source in (page.get("words") or [], (page.get("ocr_alternative") or {}).get("words") or []):
        for word in source:
            box = word.get("bbox")
            code = _page_code(word.get("text"))
            if not box or not isinstance(code, int) or code > 500:
                continue
            if not height or float(box[3]) > height * 0.16:
                continue
            if width and float(box[0]) < width * 0.42:
                continue
            candidates.append((float(box[1]), -float(box[0]), code))
    return max(candidates)[-1] if candidates else None


def _printed_page_number(page, policy=DEFAULT_NAVIGATION_POLICY):
    page_number = page.get("page")
    candidates = []
    footer = _footer_page_number(page, policy)
    header = _header_page_number(page, policy)
    if footer is not None:
        candidates.append(("footer", footer))
    if header is not None:
        candidates.append(("header", header))
    if not candidates:
        return None, ""
    source, code = min(
        candidates,
        key=lambda item: abs(int(item[1]) - int(page_number or item[1])),
    )
    return code, source


def _with_ocr(page, path=None, document=None, ocr_page=None):
    if page.get("ocr_alternative") or page.get("toc_ocr"):
        return True
    if ocr_page:
        text, confidence, method, words = ocr_page(page.get("page"))
    elif document is not None and page.get("page"):
        text, confidence, method, words = _ocr_page(document[page["page"] - 1], hint=page.get("raw", ""))
    else:
        return False
    if not text:
        page[("toc_ocr" if path == "toc" else "target_ocr")] = {"method": method, "confidence": confidence, "attempted": True}
        return False
    page["ocr_alternative"] = {"text": text, "confidence": round(confidence, 3), "words": words, "method": method}
    page[("toc_ocr" if path == "toc" else "target_ocr")] = {
        "method": method, "confidence": round(confidence, 3), "attempted": True,
    }
    return True


def _entry_has_number(entries):
    return sum(entry.get("printed_page") is not None for entry in entries)


def _rank_toc_pages(pages, entries_by_page):
    main, financial, detailed = [], [], []
    for page in pages:
        entries = entries_by_page.get(page.get("page"), [])
        if not entries:
            continue
        categories = [entry.get("category") for entry in entries if entry.get("category")]
        statement_targets = {category for category in categories if category in TARGET_ORDER[:4]}
        lines = [compact(line) for line in _page_lines(page)[:30]]
        if any(token in line.lower() for line in lines for token in TOC_HEADINGS):
            main.append(page.get("page"))
        if "财务报告" in categories:
            financial.append(page.get("page"))
        if len(statement_targets) >= 2 or any(token in line for line in lines for token in PAGE_HEADINGS):
            detailed.append(page.get("page"))
    return main, financial, detailed


def _find_financial_entry(entries):
    candidates = [
        entry for entry in entries if entry.get("category") == "财务报告"
    ]
    return next(
        (entry for entry in candidates if isinstance(entry.get("printed_page"), int)),
        candidates[0] if candidates else None,
    )


def _title_on_page(page, target):
    if not page:
        return False
    wanted = TARGET_ALIASES.get(target, (target,))
    role = classify_page_role(page, aliases_by_target=TARGET_ALIASES)["role"]
    if role == "financial_statement_index":
        return False
    if target in TARGET_ORDER[:4] and role in {
        "management_discussion", "notes", "supplement",
    }:
        return False
    if target == "附注" and role != "notes":
        return False
    if target == "补充资料" and role != "supplement":
        return False
    for line in _page_lines(page)[:55]:
        title = compact(line)
        if len(title) > 48:
            continue
        if target in TARGET_ORDER[:4] and structured_statement_target(title, TARGET_ALIASES) == target:
            return True
        if target == "附注" and statement_title(title) == "附注":
            return True
        if target == "补充资料":
            cleaned = title.removeprefix("附录:").removeprefix("附錄:")
            if (
                cleaned in wanted
                or any(cleaned.endswith(compact(alias)) for alias in wanted)
                or (title.startswith(("附录", "附錄")) and any(alias in title for alias in wanted))
            ):
                return True
    return False


def _title_line_on_page(page, target):
    if not page:
        return ""
    wanted = TARGET_ALIASES.get(target, (target,))
    if target in TARGET_ORDER[:4]:
        return statement_title_matches(page, target, TARGET_ALIASES)
    for line in _page_lines(page)[:55]:
        title = compact(line)
        if len(title) > 48:
            continue
        if target in TARGET_ORDER[:4] and statement_title(title) == target:
            return line
        if target == "附注" and statement_title(title) == "附注":
            return line
        if target == "补充资料":
            cleaned = title.removeprefix("附录:").removeprefix("附錄:")
            if (
                cleaned in wanted
                or any(cleaned.endswith(compact(alias)) for alias in wanted)
                or (title.startswith(("附录", "附錄")) and any(alias in title for alias in wanted))
            ):
                return line
    return ""


def _discover_body_target_entries(pages, *, lower_page=None, excluded_pages=()):
    excluded = set(excluded_pages or ())
    entries = []
    for target in TARGET_ORDER:
        candidates = []
        for page in pages:
            number = page.get("page")
            if number is None or number in excluded:
                continue
            if lower_page is not None and number <= lower_page:
                continue
            title = _title_line_on_page(page, target)
            if not title:
                continue
            role = classify_page_role(page, aliases_by_target=TARGET_ALIASES)
            role_name = role["role"]
            if target in TARGET_ORDER[:4] and role_name != "main_statement":
                continue
            if target == "附注" and role_name != "notes":
                continue
            if target == "补充资料" and role_name != "supplement":
                continue
            evidence = role.get("evidence") or {}
            numeric_rows = int(evidence.get("numeric_rows") or 0)
            score = float(role.get("confidence") or 0)
            score += min(0.15, numeric_rows / 200)
            if evidence.get("visual_regions"):
                score += 0.05
            candidates.append({
                "title": target,
                "raw_title": title,
                "category": target,
                "printed_page": None,
                "source_pdf_page": number,
                "bbox": [],
                "method": page.get("method", "unknown"),
                "confidence": round(float(page.get("confidence") or 0), 3),
                "number_method": "body_title_discovery",
                "page_role": role_name,
                "page_role_confidence": round(float(role.get("confidence") or 0), 3),
                "evidence_signals": {
                    **dict(evidence),
                    "title_evidence": "structured_title",
                },
                "candidate_score": round(score, 4),
            })
        if candidates:
            chosen = min(candidates, key=lambda item: (
                int(item["source_pdf_page"]),
                -item["candidate_score"],
            ))
            entries.append(chosen)
    return entries


def _search_target_page(pages, target, expected=None, radius=20, lower=None, upper=None):
    page_by_number = {page.get("page"): page for page in pages if page.get("page") is not None}
    candidates = []
    if expected is not None:
        for distance in range(radius + 1):
            for number in (expected - distance, expected + distance):
                page = page_by_number.get(number)
                if page and _title_on_page(page, target):
                    candidates.append(number)
            if candidates:
                break
    if candidates:
        return candidates[0], "near_toc_mapping"
    for number in sorted(page_by_number):
        if lower is not None and number < lower:
            continue
        if upper is not None and number > upper:
            continue
        if _title_on_page(page_by_number[number], target):
            return number, "global_fallback"
    return None, "not_found"


def _target_ranges(pages, entries, detailed_page, financial_entry, toc_entries, policy=DEFAULT_NAVIGATION_POLICY):
    page_by_number = {page.get("page"): page for page in pages if page.get("page") is not None}
    detailed_entries = entries
    target_entries = {}
    for entry in detailed_entries:
        category = entry.get("category")
        if category in TARGET_ORDER and category not in target_entries:
            target_entries[category] = entry
    printed_page, printed_page_source = _printed_page_number(
        next((page for page in pages if page.get("page") == detailed_page), {}), policy,
    )
    base_offset = detailed_page - printed_page if detailed_page and isinstance(printed_page, int) else None
    expected_mapping = {}
    if base_offset is not None:
        for target, entry in target_entries.items():
            printed = entry.get("printed_page")
            if isinstance(printed, int):
                expected_mapping[target] = printed + base_offset

    search_lower = (detailed_page or 1) + 1
    if (
        financial_entry
        and isinstance(financial_entry.get("printed_page"), int)
        and base_offset is not None
    ):
        search_lower = max(
            search_lower,
            int(financial_entry["printed_page"]) + int(base_offset) - 1,
        )

    starts, methods = {}, {}
    for target, entry in target_entries.items():
        printed = entry.get("printed_page")
        expected = expected_mapping.get(target)
        if expected is None and isinstance(printed, int) and base_offset is not None:
            expected = printed + base_offset
        if (
            entry.get("number_method") == "body_title_discovery"
            and entry.get("source_pdf_page") in page_by_number
        ):
            start, method = int(entry["source_pdf_page"]), "body_title_discovery"
        else:
            start, method = _search_target_page(
                pages, target, expected=expected, radius=policy.target_search_radius,
                lower=search_lower,
            )
        if start is not None:
            starts[target] = start
            methods[target] = method

    # If the footer could not establish a global offset, derive it from at least
    # two title/printed-page pairs found independently in the body.
    if base_offset is None and target_entries and starts:
        offsets = Counter()
        for target, start in starts.items():
            printed = target_entries[target].get("printed_page")
            if isinstance(printed, int):
                offsets[start - printed] += 1
        if offsets:
            base_offset = offsets.most_common(1)[0][0]

    ordered = sorted(starts.items(), key=lambda item: item[1])
    start_counts = Counter(start for _, start in ordered)
    range_issues: list[dict[str, object]] = []
    accepted = [
        (target, start) for target, start in ordered
        if start_counts[start] == 1
    ]
    for target, start in ordered:
        if start_counts[start] > 1:
            range_issues.append({
                "target": target,
                "reason": "duplicate_start_page",
                "start_page": start,
                "shared_targets": [
                    name for name, value in ordered if value == start
                ],
                "source_page": target_entries[target].get("source_pdf_page"),
                "page_role": target_entries[target].get("page_role", ""),
            })
    ranges = []
    anchor_probes = []

    def mapping_fields(target, start=None):
        printed = target_entries[target].get("printed_page")
        estimated = printed + base_offset if isinstance(printed, int) and base_offset is not None else None
        candidates = []
        if start is None and estimated is not None:
            candidates = [
                number for number in range(
                    max(1, int(estimated) - max(0, int(policy.anchor_search_radius))),
                    min(max(page_by_number, default=1), int(estimated) + max(0, int(policy.anchor_search_radius))) + 1,
                )
                if number in page_by_number
                and (detailed_page is None or number > detailed_page)
            ][:max(1, int(policy.max_anchor_probes_per_target))]
        fields = {
            "printed_start_page": printed,
            "estimated_pdf_page": estimated,
            "verified_pdf_page": start,
            "page_offset": start - printed if start is not None and isinstance(printed, int) else base_offset,
            "anchor_candidates": candidates,
            "anchor_confidence": (
                0.95 if start is not None and methods.get(target) == "near_toc_mapping"
                else 0.75 if start is not None
                else 0.55 if candidates else 0.0
            ),
        }
        if candidates:
            anchor_probes.append({
                "target": target,
                "entry_title": target_entries[target].get("raw_title"),
                "printed_page": printed,
                "estimated_pdf_page": estimated,
                "page_offset": base_offset,
                "candidate_pages": candidates,
                "status": "planned",
                "confidence": fields["anchor_confidence"],
                "evidence": {
                    "mapping_method": "toc_offset_estimate",
                    "base_offset": base_offset,
                    "search_radius": max(0, int(policy.anchor_search_radius)),
                },
            })
        return fields

    for index, (target, start) in enumerate(accepted):
        end = accepted[index + 1][1] - 1 if index + 1 < len(accepted) else (
            max(page_by_number) if page_by_number else start
        )
        if target == "附注" and "补充资料" in starts:
            end = starts["补充资料"] - 1
        if end < start:
            range_issues.append({
                "target": target,
                "reason": "end_before_start",
                "start_page": start,
                "end_page": end,
            })
            ranges.append({
                "name": target, **mapping_fields(target, start),
                "pdf_start_page": start, "pdf_end_page": None, "pages": [start],
                "status": "invalid", "range_status": "invalid",
                "invalid_reason": "end_before_start",
                "mapping_method": methods.get(target),
                "entry_title": target_entries[target].get("raw_title"),
                "entry_pdf_page": target_entries[target].get("source_pdf_page"),
                "verified_title_pages": [],
            })
            continue
        ranges.append({
            "name": target, **mapping_fields(target, start),
            "pdf_start_page": start, "pdf_end_page": end,
            "pages": [number for number in range(start, end + 1) if number in page_by_number],
            "status": "verified" if methods.get(target) == "near_toc_mapping" else "fallback",
            "range_status": "valid",
            "mapping_method": methods.get(target),
            "entry_title": target_entries[target].get("raw_title"),
            "entry_pdf_page": target_entries[target].get("source_pdf_page"),
            "verified_title_pages": [number for number in range(start, end + 1)
                                     if number in page_by_number and _title_on_page(page_by_number[number], target)],
        })
    duplicate_targets = {
        str(issue["target"]) for issue in range_issues
        if issue.get("reason") == "duplicate_start_page"
    }
    for target, entry in target_entries.items():
        if target not in duplicate_targets:
            continue
        start = starts[target]
        ranges.append({
            "name": target, **mapping_fields(target, start),
            "pdf_start_page": start, "pdf_end_page": None, "pages": [start],
            "status": "invalid", "range_status": "invalid",
            "invalid_reason": "duplicate_start_page",
            "mapping_method": methods.get(target),
            "entry_title": entry.get("raw_title"),
            "entry_pdf_page": entry.get("source_pdf_page"),
            "verified_title_pages": [],
        })
    for target, entry in target_entries.items():
        if target in starts:
            continue
        ranges.append({
            "name": target, **mapping_fields(target),
            "pdf_start_page": None, "pdf_end_page": None, "pages": [],
            "status": "not_found", "range_status": "not_found",
            "mapping_method": "not_found",
            "entry_title": entry.get("raw_title"), "entry_pdf_page": entry.get("source_pdf_page"),
            "verified_title_pages": [],
        })
    ranges.sort(key=lambda item: (item.get("pdf_start_page") is None,
                                  item.get("pdf_start_page") or 0,
                                  TARGET_ORDER.index(item["name"]) if item["name"] in TARGET_ORDER else 99))
    return ranges, {"base_offset": base_offset, "footer_printed_page": printed_page,
                    "printed_page_source": printed_page_source,
                    "detailed_toc_pdf_page": detailed_page,
                    "financial_entry": financial_entry,
                    "range_issues": range_issues,
                    "anchor_probes": anchor_probes,
                    "anchor_candidates": sorted({
                        number for probe in anchor_probes
                        for number in probe.get("candidate_pages") or []
                    })}


def _target_needs_ocr(page, target, policy=DEFAULT_NAVIGATION_POLICY):
    lines = _page_lines(page)
    if not any(alias in compact(" ".join(lines[:35])) for alias in TARGET_ALIASES.get(target, (target,))):
        return False
    if target in ("附注", "补充资料"):
        return False
    data_tokens = _data_amounts(page.get("raw") or page.get("text") or "")
    return len(data_tokens) < max(policy.min_target_amounts, len(lines) // policy.target_lines_per_amount)


def _merge_ocr_rows(page, ocr_words, policy=DEFAULT_NAVIGATION_POLICY):
    """Keep the clean text-layer labels and add OCR numbers as separate lines."""
    original_rows = _word_rows(page.get("words") or [])
    ocr_rows = _word_rows(ocr_words)
    if not original_rows:
        return "\n".join(row["text"] for row in ocr_rows)
    lines = []
    used = set()
    for row in original_rows:
        numbers = []
        for ocr_row in ocr_rows:
            if abs(ocr_row["center"] - row["center"]) > policy.row_y_tolerance:
                continue
            used.add(id(ocr_row))
            numbers.extend(word for word in ocr_row["words"]
                          if _numeric_word(word.get("text")))
        label_words = [word for word in row["words"]
                       if not amount_tokens(str(word.get("text") or ""))]
        label = " ".join(str(word.get("text") or "").strip() for word in label_words).strip()
        if label:
            lines.append(label)
        if numbers:
            numbers.sort(key=lambda word: float(word["bbox"][0]))
            values = []
            for word in numbers:
                text = str(word.get("text") or "").strip()
                if text and text not in values:
                    values.append(text)
            if values:
                lines.append(" ".join(values))
    for row in ocr_rows:
        if id(row) in used:
            continue
        numeric = [word for word in row["words"] if amount_tokens(str(word.get("text") or ""))]
        if not numeric:
            continue
        label = " ".join(str(word.get("text") or "").strip() for word in row["words"]
                         if word not in numeric).strip()
        if label:
            lines.append(label)
        lines.append(" ".join(str(word.get("text") or "").strip() for word in numeric))
    return "\n".join(line for line in lines if line)


def recover_target_pages(pages, targets, document=None, ocr_page=None, max_attempts=None, policy=DEFAULT_NAVIGATION_POLICY):
    """OCR target pages that still lack amounts, preserving original text."""
    attempts = []
    skipped = []
    max_attempts = policy.target_ocr_budget if max_attempts is None else max_attempts
    budget = max(0, int(max_attempts))
    for target in targets:
        for number in target.get("pages", []):
            if budget <= 0:
                if _target_needs_ocr(next((page for page in pages if page.get("page") == number), {}), target["name"], policy):
                    skipped.append({"page": number, "target": target["name"], "reason": "target_ocr_budget_exhausted"})
                continue
            page = next((item for item in pages if item.get("page") == number), None)
            if not page or not _target_needs_ocr(page, target["name"], policy):
                continue
            before = len(_data_amounts(page.get("raw") or page.get("text") or ""))
            if ocr_page:
                text, confidence, method, words = ocr_page(number)
            elif document is not None:
                text, confidence, method, words = _ocr_page(document[number - 1], hint=page.get("raw", ""))
            else:
                continue
            budget -= 1
            if not text:
                target.setdefault("ocr_issues", []).append({"page": number, "method": method})
                continue
            merged = _merge_ocr_rows(page, words, policy)
            after = len(_data_amounts(merged))
            page["original_text"] = page.get("original_text") or page.get("text", "")
            page["original_raw"] = page.get("original_raw") or page.get("raw", "")
            page["ocr_alternative"] = {"text": text, "confidence": round(confidence, 3), "words": words, "method": method}
            if after > before and confidence >= policy.min_merge_confidence:
                page["raw"] = merged
                page["text"] = merged
                page["words"] = words
                page["method"] = TARGET_OCR
                page["confidence"] = round(max(float(page.get("confidence") or 0), confidence), 3)
                page["ocr_merge"] = {"before_amounts": before, "after_amounts": after,
                                     "confidence": round(confidence, 3), "method": method}
                attempts.append({"page": number, "target": target["name"], "method": method,
                                 "confidence": round(confidence, 3), "before": before, "after": after})
            else:
                target.setdefault("ocr_issues", []).append({"page": number, "method": method,
                                                            "reason": "ocr_did_not_improve_amounts"})
    return {"attempts": attempts, "attempted_pages": [item["page"] for item in attempts],
            "skipped": skipped, "budget": max_attempts}


def locate_report(pages, document=None, ocr_page=None, max_front_pages=None, toc_ocr_budget=None,
                  policy=DEFAULT_NAVIGATION_POLICY, defer_ocr=False):
    """Locate TOC entries, establish page mappings and verify statement ranges."""
    max_front_pages = policy.max_front_pages if max_front_pages is None else max_front_pages
    toc_ocr_budget = policy.toc_ocr_budget if toc_ocr_budget is None else toc_ocr_budget
    front_limit = min(len(pages), max(1, max_front_pages))
    entries_by_page = {}
    toc_candidates = []
    for index, page in enumerate(pages):
        if not _page_has_toc_clue(page, policy):
            continue
        # Front pages are preferred, but a financial-report sub-TOC may occur
        # much later in the document.
        if index >= front_limit and not any(compact(line) in PAGE_HEADINGS
                                           or compact(line).startswith(("页次", "頁次", "页码", "頁碼"))
                                           for line in _page_lines(page)[:25]):
            continue
        entries_by_page[page.get("page")] = parse_toc_page(page, policy)
        toc_candidates.append(page)

    # OCR only candidate TOC pages whose text layer lacks page numbers.  In
    # deferred mode these become graph targets instead of starting processes.
    used_toc_ocr = []
    pending_toc_ocr = []
    for page in toc_candidates:
        entries = entries_by_page.get(page.get("page"), [])
        financial_without_page = any(
            entry.get("category") == "财务报告"
            and not isinstance(entry.get("printed_page"), int)
            for entry in entries
        )
        if (
            _entry_has_number(entries) < 1
            or sum(bool(entry.get("category")) for entry in entries) < 1
            or financial_without_page
        ):
            if defer_ocr:
                if len(pending_toc_ocr) >= toc_ocr_budget:
                    break
                pending_toc_ocr.append(page.get("page"))
                continue
            if len(used_toc_ocr) >= toc_ocr_budget:
                break
            _with_ocr(page, path="toc", document=document, ocr_page=ocr_page)
            used_toc_ocr.append(page.get("page"))
            entries_by_page[page.get("page")] = parse_toc_page(page, policy)

    all_entries = [entry for page in pages for entry in entries_by_page.get(page.get("page"), [])]
    main_pages, financial_pages, detailed_pages = _rank_toc_pages(toc_candidates, entries_by_page)
    main_toc_page = main_pages[0] if main_pages else (financial_pages[0] if financial_pages else None)
    financial_entry = _find_financial_entry(all_entries)
    if financial_entry is None and financial_pages:
        financial_entry = next((entry for entry in entries_by_page.get(financial_pages[0], [])
                                if entry.get("category") == "财务报告"), None)
    detailed_candidates = [number for number in detailed_pages
                           if number != main_toc_page and sum(1 for entry in entries_by_page.get(number, [])
                                                              if entry.get("category") in TARGET_ORDER[:4]) >= 2]
    detailed_page = detailed_candidates[0] if detailed_candidates else (main_toc_page if main_toc_page else (financial_pages[0] if financial_pages else None))
    detailed_entries = entries_by_page.get(detailed_page, [])
    if detailed_page and detailed_page == main_toc_page and not any(entry.get("category") in TARGET_ORDER[:4] for entry in detailed_entries):
        detailed_page = financial_pages[0] if financial_pages else detailed_page
        detailed_entries = entries_by_page.get(detailed_page, [])
    discovery_lower = detailed_page
    if financial_entry and isinstance(financial_entry.get("printed_page"), int):
        source_page = financial_entry.get("source_pdf_page")
        source_page_data = next(
            (page for page in pages if page.get("page") == source_page), {},
        )
        source_printed, _ = _printed_page_number(source_page_data, policy)
        if source_page and isinstance(source_printed, int):
            discovery_lower = (
                int(financial_entry["printed_page"]) + int(source_page) - int(source_printed)
            )
    discovered_entries = _discover_body_target_entries(
        pages, lower_page=discovery_lower,
        excluded_pages=set(main_pages + financial_pages + detailed_pages),
    )
    discovered_categories = {entry.get("category") for entry in discovered_entries}
    detailed_entries = [
        *[
            entry for entry in detailed_entries
            if entry.get("category") not in discovered_categories
            or isinstance(entry.get("printed_page"), int)
        ],
        *discovered_entries,
    ]
    if discovery_lower is not None:
        detailed_entries = [
            entry for entry in detailed_entries
            if not (
                entry.get("category") in TARGET_ORDER[:4]
                and not isinstance(entry.get("printed_page"), int)
                and entry.get("category") not in discovered_categories
            )
        ]
    all_entries.extend(
        entry for entry in discovered_entries
        if entry not in all_entries
    )

    targets, mapping = _target_ranges(pages, detailed_entries, detailed_page, financial_entry, all_entries, policy)
    anchor_probes = list(mapping.get("anchor_probes") or [])
    anchor_candidates = list(mapping.get("anchor_candidates") or [])
    if financial_entry and not any(
        entry.get("category") in TARGET_ORDER[:4] for entry in detailed_entries
    ):
        source_page = financial_entry.get("source_pdf_page")
        printed = financial_entry.get("printed_page")
        source_page_data = next(
            (page for page in pages if page.get("page") == source_page), {},
        )
        source_printed, _ = _printed_page_number(source_page_data, policy)
        expected = (
            int(printed) + int(source_page) - int(source_printed)
            if isinstance(printed, int) and source_page and isinstance(source_printed, int)
            else None
        )
        if expected is not None and expected in {
            page.get("page") for page in pages
        } and expected not in pending_toc_ocr:
            pending_toc_ocr.append(expected)
        if expected is not None:
            probe_pages = [
                number for offset in (0, 1, 2, 3, 5, 8)
                for number in [int(expected) + offset]
                if number in {page.get("page") for page in pages}
            ]
            probe = {
                "target": "财务报告",
                "entry_title": financial_entry.get("raw_title") or "财务报告",
                "printed_page": printed,
                "estimated_pdf_page": expected,
                "page_offset": mapping.get("base_offset"),
                "candidate_pages": probe_pages,
                "status": "planned",
                "confidence": 0.6,
                "evidence": {
                    "mapping_method": "financial_report_range_probe",
                    "base_offset": mapping.get("base_offset"),
                },
            }
            mapping.setdefault("anchor_probes", []).append(probe)
            mapping["anchor_candidates"] = sorted({
                number
                for item in mapping.get("anchor_probes") or []
                for number in item.get("candidate_pages") or []
            })
    anchor_probes = list(mapping.get("anchor_probes") or [])
    anchor_candidates = list(mapping.get("anchor_candidates") or [])
    return {
        "toc_pages": sorted(set(main_pages + financial_pages + detailed_pages)),
        "main_toc_page": main_toc_page,
        "financial_entry": financial_entry,
        "detailed_toc_page": detailed_page,
        "entries": all_entries,
        "entries_by_page": {str(key): value for key, value in entries_by_page.items() if value},
        "mapping": mapping,
        "targets": targets,
        "ocr": {
            "toc_attempted_pages": used_toc_ocr,
            "toc_candidates": pending_toc_ocr,
            "toc_budget": toc_ocr_budget,
            "deferred": bool(defer_ocr),
            "anchor_candidates": anchor_candidates,
            "anchor_probes": anchor_probes,
            "anchor_search_radius": policy.anchor_search_radius,
        },
    }


def navigate(path, pages, *, max_front_pages=None, toc_ocr_budget=None, target_ocr_budget=None, policy=DEFAULT_NAVIGATION_POLICY):
    """Run TOC navigation and target OCR for a PDF file."""
    navigation = {"status": "not_applicable", "reason": "仅 PDF 支持目录页与目标页 OCR"}
    if Path(path).suffix.lower() != ".pdf":
        return navigation
    with fitz.open(path) as document:
        navigation = locate_report(
            pages, document=document, max_front_pages=max_front_pages,
            toc_ocr_budget=toc_ocr_budget, policy=policy,
        )
        target_ocr_budget = policy.target_ocr_budget if target_ocr_budget is None else target_ocr_budget
        recovery = recover_target_pages(pages, navigation.get("targets", []), document=document,
                                        max_attempts=target_ocr_budget, policy=policy)
    navigation["ocr"].update(recovery)
    navigation["status"] = "located" if navigation.get("targets") else "fallback"
    if not navigation.get("targets"):
        navigation["reason"] = "目录未定位到可验证的主表范围，已回退全文扫描"
    return navigation
