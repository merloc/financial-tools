"""Build the bilingual DocumentStructure (outline tree, main tables, note index)."""
from __future__ import annotations

import re
from collections import defaultdict

from audit_v2.adapters.docx_reader import detect_currency_unit
from audit_v2.models.structure import (
    ColumnRole,
    DocumentStructure,
    LogicalTable,
    OutlineNode,
)
from audit_v2.models.udm import DocumentModel, ParagraphBlock, RawTable

from .table_merger import merge_main_tables, merge_note_tables
from .table_parser import parse_raw_table
from .text_utils import (
    canonicalize_note_path,
    chinese_or_arabic_to_int,
    compact,
    detect_scope,
    strip_continuation_suffix,
    to_simplified,
)

_MAIN_STMT_TITLE_RE = re.compile(
    r"资产负债表|财务状况表|利润表|损益表|收入表|全面收益表|全面收入表|综合收益表|综合损益及其他综合收益表|"
    r"股东权益变动表|所有者权益变动表|权益变动表|现金流量表|"
    r"balance\s+sheet|statement\s+of\s+financial\s+position|"
    r"statement\s+of\s+profit\s+or\s+loss|income\s+statement|"
    r"statement\s+of\s+comprehensive\s+income|"
    r"statement\s+of\s+changes\s+in\s+equity|"
    r"statement\s+of\s+cash\s+flows",
    re.IGNORECASE,
)
_NOTE_AREA_HEADER_RE = re.compile(
    r"财务报表附注|备考财务报表附注|notes?\s+to\s+(?:the\s+)?(?:consolidated\s+)?financial\s+statements|"
    r"补充资料|supplementary\s+information",
    re.IGNORECASE,
)
_SUPPLEMENTARY_RE = re.compile(r"补充资料|supplementary\s+information", re.IGNORECASE)
_NOTE_START_RE = re.compile(
    r"^(?:1\s*[.、．]?\s*(?:一般情况|基本情况|本集团|本公司|公司基本|general\s+information)|"
    r"一[、.．]\s*(?:本集团|本公司|公司|集团)?(?:基本情况|一般情况|概况))",
    re.IGNORECASE,
)
_SIGNATURE_RE = re.compile(
    r"董事长|法定代表人|主管会计工作负责人|总会计师|精算负责人|财务负责人|"
    r"签署|authorised\s+for\s+issue|approved\s+and\s+authorised",
    re.IGNORECASE,
)

# Heading patterns for note outline tree.
_CH_CHAPTER_RE = re.compile(r"^([一二三四五六七八九十百]+)[、.．]\s*(.+)$")
_DOT_NUMBER_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,2}){0,3})(?:[.．、]\s*|\s+)(\S.*)$")
_BARE_NUM_CN_RE = re.compile(r"^(\d{1,3})([\u3400-\u9fff].{0,60})$")
_PAREN_CHILD_RE = re.compile(r"^[（(]\s*(\d{1,2}|[a-zA-Z]|[一二三四五六七八九十]{1,3}|[ivxIVX]{1,4})\s*[）)]\s*(.+)$")

# Generic titles that represent note section headers, not leaf note items.
_GENERIC_NOTE_SECTION_RE = re.compile(r"项目附注|项目注释|会计政策|会计估计|财务报表附注|summary\s+of\s+material", re.IGNORECASE)


def _classify_main_statement_type(raw: RawTable) -> str:
    """Classify main statement type using BOTH table body features (authoritative) and headers.

    Checking body features first avoids mislabeling caused by author copy-paste errors in
    section headers (e.g. a balance sheet whose Word section header still says '利润表').
    """
    all_text = to_simplified(
        " ".join(c.text for row in raw.grid for c in row if c.text.strip())
    )
    first_col_text = to_simplified(
        " ".join(row[0].text for row in raw.grid if row and row[0].text.strip())
    )
    header_rows_text = to_simplified(
        " ".join(c.text for row in raw.grid[:3] for c in row if c.text.strip())
    )
    lower_all = all_text.lower()
    lower_hdr = header_rows_text.lower()

    hint = to_simplified(f"{raw.preceding_heading} {raw.active_header}").lower()

    # 1. Statement of changes in equity (explicit title or wide horizontal equity component headers).
    if re.search(r"股东权益变动表|所有者权益变动表|权益变动表|changes\s+in\s+equity", hint) or (
        re.search(r"股本|share\s+capital", header_rows_text, re.IGNORECASE)
        and re.search(
            r"资本公积|盈余公积|未分配利润|reserves|retained\s+earnings|total\s+equity",
            header_rows_text,
            re.IGNORECASE,
        )
    ):
        return "股东权益变动表"

    # 2. Cash flow statement (distinctive operating/investing/financing markers).
    if re.search(
        r"经营活动产生的现金流量|投资活动产生的现金流量|筹资活动(?:产生|使用)的现金流量|"
        r"来自经营活动的现金流量|来自投资活动的现金流量|来自融资活动的现金流量|"
        r"经营活动提供的现金净额|投资活动使用的现金净额|融资活动使用的现金净额|"
        r"现金及现金等价物净增加|收到原保险合同保费取得的现金|"
        r"cash\s+flows?\s+from\s+operating|net\s+cash\s+(?:generated\s+from|used\s+in|from)|"
        r"cash\s+and\s+cash\s+equivalents\s+at\s+(?:the\s+)?end",
        lower_all,
    ) or (
        re.search(r"现金流量表|cash\s+flows", hint)
        and re.search(
            r"operating\s+activities|investing\s+activities|financing\s+activities|"
            r"经营活动|投资活动|融资活动|筹资活动|经营业务|投资业务|融资业务",
            lower_all,
        )
    ):
        return "现金流量表"

    # 3. Balance sheet (assets / liabilities / equity totals).
    has_cf_marker = bool(re.search(r"来自经营活动|operating\s+activities", lower_all))
    if (
        re.search(
            r"资产总计|资产合计|负债合计|负债及股东权益总计|负债和股东权益总计|"
            r"负债及权益总计|负债和权益合计|权益合计|"
            r"total\s+assets|total\s+liabilities|equity\s+and\s+liabilities|total\s+equity\s+and\s+liabilities",
            lower_all,
        )
        or (
            not has_cf_marker
            and re.search(r"总资产|总负债|总权益|净资产|\bnet\s+assets\b", lower_all)
        )
        or (
            re.search(r"^(?:资产|assets)\b", first_col_text, re.IGNORECASE)
            and re.search(r"货币资金|cash\s+and", lower_all)
        )
    ):
        return "资产负债表"

    # 4. Separate statement of comprehensive income (HKFRS style).
    if (
        re.search(
            r"other\s+comprehensive\s+income\s+for\s+the\s+year|total\s+comprehensive\s+income\s+for\s+the\s+year|"
            r"其他全面收入|年度全面收入总额|全面收入总额",
            lower_all,
        )
        or re.search(r"综合收益表|全面收益表|全面收入表|综合损益及其他综合收益表", hint)
    ) and not re.search(
        r"insurance\s+revenue|profit\s+before\s+income\s+tax|营业收入|营业利润|保险服务收入|保险收益|税前利润|利润总额|除税前溢利|税前溢利",
        lower_all,
    ):
        return "全面收益表"

    # 5. Income statement.
    if re.search(
        r"营业收入|营业支出|营业利润|利润总额|净利润|基本每股收益|"
        r"保险服务收入|保险服务业绩|保险收益|保险服务开支|税前利润|除税前溢利|税前溢利|年度溢利|纯利|"
        r"insurance\s+revenue|insurance\s+service\s+expenses|profit\s+before\s+(?:income\s+)?tax(?:ation)?|"
        r"profit\s+after\s+taxation|net\s+profit\s+for\s+the\s+year|earnings\s+per\s+share",
        lower_all,
    ):
        return "利润表"

    # Fallback to active header / preceding heading.
    if re.search(r"股东权益变动表|所有者权益变动表|权益变动表|changes\s+in\s+equity", hint):
        return "股东权益变动表"
    if re.search(r"现金流量表|cash\s+flows", hint):
        return "现金流量表"
    if re.search(r"资产负债表|财务状况表|balance\s+sheet|financial\s+position", hint):
        return "资产负债表"
    if re.search(r"全面收益表|全面收入表|综合收益表|comprehensive\s+income", hint):
        return "全面收益表"
    if re.search(r"利润表|损益表|收入表|profit\s+or\s+loss|income\s+statement", hint):
        return "利润表"
    return "主表"


def _is_signature_table(raw: RawTable) -> bool:
    if raw.rows <= 3:
        joined = " ".join(c.text for row in raw.grid for c in row if c.text.strip())
        if _SIGNATURE_RE.search(to_simplified(joined)):
            return True
    # Key audit matters / narrative 2-column prose table from the auditor's report.
    if raw.cols == 2 and re.search(r"关键审计事项|在审计中如何应对|key\s+audit\s+matters", to_simplified(raw.preceding_heading), re.IGNORECASE):
        return True
    return False


_BILINGUAL_EN_FIRST_RE = re.compile(
    r"^(\d{1,3})\s+([A-Za-z][A-Za-z0-9\s,&'’/\-()]+?)\s+\1\s+([\u3400-\u9fff].+)$"
)
_BILINGUAL_ZH_FIRST_RE = re.compile(
    r"^(\d{1,3})\s+([\u3400-\u9fff][^A-Za-z]*?)\s+\1\s+([A-Za-z][A-Za-z0-9\s,&'’/\-()]+)$"
)
_CJK_CHAR_RE = re.compile(r"[\u3400-\u9fff]")


def _parse_note_heading(p: ParagraphBlock) -> tuple[int, str, str, str] | None:
    """Return (level, raw_number, clean_title, canonical_segment) if paragraph is a note heading."""
    txt = " ".join(p.text.split()).strip()
    if not txt or len(txt) > 130:
        return None
    # Skip prose sentences ending with Chinese/English sentence terminators.
    if txt.endswith(("。", "；", ";")) or "如下" in txt and txt.endswith(("：", ":")):
        return None
    if re.search(r"百万元|百万美元|百万港元|万元|千元|亿元|亿美元|亿港元|人民币\d|美元\d|港元\d|\d{1,3},\d{3}", txt):
        return None

    # Use resolved Word numbering label if paragraph text doesn't already start with a number.
    combined = txt
    if p.num_label and not re.match(r"^(?:\d+|[一二三四五六七八九十]+[、.．]|[（(])", txt):
        combined = f"{p.num_label} {txt}"

    simp = to_simplified(combined)

    # Bilingual inline same-number note heading ("4 INSURANCE REVENUE 4 保险服务收入").
    mb = _BILINGUAL_EN_FIRST_RE.fullmatch(simp)
    if mb:
        num_str = mb.group(1)
        en_clean = strip_continuation_suffix(mb.group(2)).strip(" ：:")
        zh_clean = strip_continuation_suffix(mb.group(3)).strip(" ：:")
        if num_str != "0" and not (len(num_str) > 1 and num_str.startswith("0")) and en_clean and zh_clean:
            return 2, num_str, f"{zh_clean} ({en_clean})", num_str
    mb_zh = _BILINGUAL_ZH_FIRST_RE.fullmatch(simp)
    if mb_zh:
        num_str = mb_zh.group(1)
        zh_clean = strip_continuation_suffix(mb_zh.group(2)).strip(" ：:")
        en_clean = strip_continuation_suffix(mb_zh.group(3)).strip(" ：:")
        if num_str != "0" and not (len(num_str) > 1 and num_str.startswith("0")) and en_clean and zh_clean:
            return 2, num_str, f"{zh_clean} ({en_clean})", num_str

    if len(txt) > 95:
        return None

    stripped = strip_continuation_suffix(simp)
    if not stripped:
        return None

    # Level 1: Chinese chapter heading ("六、合并财务报表项目附注")
    m = _CH_CHAPTER_RE.fullmatch(stripped)
    if m and (p.outline_lvl == 0 or p.bold or "附注" in m.group(2) or "事项" in m.group(2) or "调节表" in m.group(2) or "基本情况" in m.group(2) or "会计政策" in m.group(2) or "编制基础" in m.group(2) or "关联方" in m.group(2) or "承诺" in m.group(2) or "或有" in m.group(2)):
        num_str = m.group(1)
        num_val = chinese_or_arabic_to_int(num_str)
        title = m.group(2).strip(" ：:")
        if num_val is not None and title and len(title) <= 50:
            return 1, num_str, title, str(num_val)

    # Level 2+: Arabic dotted number ("1. GENERAL INFORMATION", "2.2 Principles", "17. 其他资产")
    m = _DOT_NUMBER_RE.fullmatch(stripped)
    if m:
        num_str = m.group(1)
        title = m.group(2).strip(" ：:")
        segs = num_str.split(".")
        # Reject dates ("2025年...", "31 December..."), zero/leading-zero fragments, decimals/percentages/amounts.
        if re.match(r"^(?:19|20)\d{2}", num_str):
            return None
        if any(s == "0" or (len(s) > 1 and s.startswith("0")) for s in segs):
            return None
        if re.match(r"^\d+\.\d+(?:[%亿万千百美元港元人民币]|$)", stripped):
            return None
        if re.match(r"^\d+(?:%|亿美元|亿港元|亿元|百万|万元|千元|美元|港元|元|个基点)", title):
            return None
        if re.fullmatch(r"[\d\W_]+", title):
            return None
        if re.match(r"^(?:january|february|march|april|may|june|july|august|september|october|november|december)\b", title, re.IGNORECASE):
            return None
        if title and not re.match(r"^(?:年|月|日|%|元)", title) and (
            p.outline_lvl is not None
            or p.bold
            or p.style_name.lower().startswith(("head", "标题"))
            or len(title) <= 50
            and not title.endswith(".")
        ):
            lvl = 1 + len(segs) if len(segs) > 1 else 2
            return lvl, num_str, title, num_str

    # Level 2: Bare number + Chinese title ("8 货币资金" or "8货币资金")
    m = _BARE_NUM_CN_RE.fullmatch(compact(stripped))
    if m:
        num_str = m.group(1)
        title = strip_continuation_suffix(m.group(2)).strip(" ：:")
        if (
            num_str != "0"
            and not (len(num_str) > 1 and num_str.startswith("0"))
            and title
            and len(title) <= 60
            and not re.match(r"^(?:年|月|日|%|个|项|名|家|天|倍|次|页|亿|万|千|百|元|美元|港元)", title)
        ):
            if p.outline_lvl is not None or p.bold or p.style_name.lower().startswith(("head", "标题")):
                return 2, num_str, title, num_str

    # Level 3/4: Parenthesized sub-heading ("(1) 在子公司中的权益", "(a) 其他应收款", "(一) ...")
    m = _PAREN_CHILD_RE.fullmatch(stripped)
    if m:
        inner = m.group(1)
        title = m.group(2).strip(" ：:")
        if (
            title
            and len(title) <= 60
            and not re.fullmatch(r"(?:[（(]\s*\d{1,2}\s*[）)]\s*)+", title)
            and not re.match(r"^\d+(?:\.\d+)?\s*(?:亿|万|百万|美元|港元|元|%)", title)
            and not re.match(r"^(?:指|见|上述|本集团|本公司|于\d|20\d{2}年)", title)
        ):
            if inner.isdigit() or (not inner.isascii() and chinese_or_arabic_to_int(inner) is not None):
                num_val = chinese_or_arabic_to_int(inner)
                canon = f"({num_val})" if num_val is not None else f"({inner.lower()})"
                return 3, f"({inner})", title, canon
            return 4, f"({inner.lower()})", title, f"({inner.lower()})"

    return None


def _combine_note_path(parent_path: str, level: int, seg: str) -> str:
    if not parent_path:
        return seg
    if seg.startswith("("):
        return f"{parent_path}{seg}"
    if "." in seg:
        return seg
    return f"{parent_path}.{seg}"


def _is_generic_subtitle(text: str) -> bool:
    t = strip_continuation_suffix(to_simplified(text or "")).strip()
    if not t or len(t) > 55:
        return True
    if t.endswith(("。", "；", ";")):
        return True
    if _MAIN_STMT_TITLE_RE.search(t) or _NOTE_AREA_HEADER_RE.search(t):
        return True
    return False


def _infer_single_entity_document(main_tables: list[LogicalTable]) -> bool:
    if not main_tables:
        return False
    for tbl in main_tables:
        title = re.sub(r"股份有限公司|有限责任公司|有限公司|co\.,?\s*ltd\.?", "", to_simplified(tbl.title), flags=re.IGNORECASE)
        if detect_scope(title) != "unknown":
            return False
        for c in tbl.amount_columns:
            if c.scope in {"合并", "母公司"}:
                return False
    return True


def build_structure(doc: DocumentModel) -> DocumentStructure:
    """Build complete DocumentStructure from a UDM DocumentModel."""
    nodes: dict[str, OutlineNode] = {}
    root_ids: list[str] = []
    note_index: dict[str, list[OutlineNode]] = defaultdict(list)
    main_raw_parsed: list[LogicalTable] = []
    note_raw_parsed: list[LogicalTable] = []
    all_parsed: list[LogicalTable] = []

    area = "audit"
    seen_main_table = False
    last_main_heading = ""
    current_scope = "unknown"
    current_currency = ""
    current_unit = ""
    for sec in doc.sections:
        if sec.currency and not current_currency:
            current_currency = sec.currency
        if sec.unit and not current_unit:
            current_unit = sec.unit

    # Active outline stack: list of OutlineNode ordered by level ascending.
    stack: list[OutlineNode] = []
    node_by_canonical: dict[str, OutlineNode] = {}
    node_seq = 0
    prev_main_note_cols: dict[int, str] = {}
    prev_main_col_count = 0
    prev_main_tbl_no = -99
    pending_subtitle = ""
    last_sec_idx = -1

    def get_or_create_node(
        region: str,
        level: int,
        raw_number: str,
        canonical_path: str,
        title: str,
        scope: str,
        currency: str,
        unit: str,
        parent: OutlineNode | None,
    ) -> OutlineNode:
        nonlocal node_seq
        # Reuse existing node when a continuation heading or bilingual pair repeats the same canonical path.
        if canonical_path and canonical_path in node_by_canonical:
            existing = node_by_canonical[canonical_path]
            ex_has_zh = bool(_CJK_CHAR_RE.search(existing.title))
            new_has_zh = bool(_CJK_CHAR_RE.search(title))
            if not ex_has_zh and new_has_zh and title:
                existing.title = f"{title} ({existing.title})" if existing.title else title
            elif ex_has_zh and not new_has_zh and title and title.lower() not in existing.title.lower():
                existing.title = f"{existing.title} ({title})"
            return existing
        node_seq += 1
        nid = f"N{node_seq:04d}"
        node = OutlineNode(
            node_id=nid,
            region=region,
            level=level,
            raw_number=raw_number,
            canonical_path=canonical_path,
            title=title,
            scope=scope,
            currency=currency,
            unit=unit,
            parent_id=parent.node_id if parent else None,
        )
        nodes[nid] = node
        if parent is not None:
            parent.children.append(nid)
        else:
            root_ids.append(nid)
        if canonical_path:
            node_by_canonical[canonical_path] = node
            note_index[canonical_path].append(node)
        return node

    # Monotonicity guard per chapter (e.g. under "十、", seeing "1. 保险合同负债" right after "23. 保险合同"
    # means it's a nested child 10.23.1, NOT a reset back to 10.1!).
    last_lvl2_by_chapter: dict[str, int] = {}
    last_lvl1_chapter_num = 0

    for block in doc.blocks:
        if block.section_idx != last_sec_idx:
            last_sec_idx = block.section_idx
            sec = doc.sections[block.section_idx]
            sec_hdr_simp = to_simplified(sec.active_header)
            if sec.currency:
                current_currency = sec.currency
            if sec.unit:
                current_unit = sec.unit
            if sec_hdr_simp and _NOTE_AREA_HEADER_RE.search(sec_hdr_simp) and seen_main_table:
                area = "supplementary" if _SUPPLEMENTARY_RE.search(sec_hdr_simp) else "note"
            elif sec_hdr_simp and _MAIN_STMT_TITLE_RE.search(sec_hdr_simp) and area == "audit":
                area = "main"
                last_main_heading = sec.active_header

        if isinstance(block, ParagraphBlock):
            flat = " ".join(block.text.split()).strip()
            if not flat:
                continue
            simp = to_simplified(flat)
            if seen_main_table and area == "main" and _NOTE_START_RE.search(simp):
                area = "note"
            elif area == "audit" and _MAIN_STMT_TITLE_RE.search(simp) and len(flat) <= 65 and not flat.endswith(("。", "；", ";")) and not re.search(r"以及|相关财务报表附注|、.*(?:利润表|资产负债表|现金流量表|权益变动表)|我们审计了", simp):
                area = "main"
                last_main_heading = flat
            elif area == "main" and _MAIN_STMT_TITLE_RE.search(simp) and len(flat) <= 65 and not flat.endswith(("。", "；", ";")) and not re.search(r"以及|相关财务报表附注|、.*(?:利润表|资产负债表|现金流量表|权益变动表)|我们审计了", simp):
                last_main_heading = flat
                sc = detect_scope(flat)
                if sc != "unknown":
                    current_scope = sc

            if area in {"note", "supplementary"}:
                if area == "note" and _SUPPLEMENTARY_RE.search(simp) and len(flat) <= 25:
                    area = "supplementary"
                    last_lvl1_chapter_num = 0
                parsed_h = _parse_note_heading(block)
                if parsed_h is not None:
                    lvl, raw_num, title, seg = parsed_h
                    # Monotonicity guard for Level-1 Chinese chapters inside notes (e.g. under "6.27 股本",
                    # seeing "一、有限售条件股份" / "二、无限售条件股份" is a nested child, NOT chapter 1/2!).
                    if area == "note" and lvl == 1 and seg.isdigit():
                        chap_val = int(seg)
                        demote_lvl1 = False
                        if last_lvl1_chapter_num >= 2 and chap_val < last_lvl1_chapter_num:
                            demote_lvl1 = True
                        elif (
                            chap_val == last_lvl1_chapter_num
                            and seg in node_by_canonical
                            and any(n.level >= 2 for n in stack)
                        ):
                            existing_title = compact(node_by_canonical[seg].title)
                            cur_title_c = compact(title)
                            overlap = len(set(existing_title) & set(cur_title_c))
                            if overlap < max(2, min(len(existing_title), len(cur_title_c)) // 2):
                                demote_lvl1 = True
                        if demote_lvl1:
                            lvl = 3
                            seg = f"({chap_val})"
                        else:
                            last_lvl1_chapter_num = chap_val
                    # If lvl == 2 is a bare integer that restarts at 1..5 inside a chapter already at >= 8,
                    # demote it to lvl == 3 (child of the current lvl-2 note item).
                    if lvl == 2 and seg.isdigit():
                        chap_node = next((n for n in reversed(stack) if n.level == 1), None)
                        if chap_node is not None:
                            n_val = int(seg)
                            prev_n = last_lvl2_by_chapter.get(chap_node.node_id, 0)
                            if prev_n >= 8 and n_val <= 5 and n_val < prev_n:
                                lvl = 3
                            else:
                                last_lvl2_by_chapter[chap_node.node_id] = max(prev_n, n_val)
                    # Pop stack to find parent strictly shallower than lvl.
                    while stack and stack[-1].level >= lvl:
                        stack.pop()
                    parent = stack[-1] if stack else None
                    # Compute canonical path.
                    if lvl == 1:
                        canon_path = seg
                    elif lvl == 2 and parent and parent.level == 1 and _GENERIC_NOTE_SECTION_RE.search(parent.title):
                        canon_path = f"{parent.canonical_path}.{seg}"
                    elif lvl == 2 and parent and parent.level == 1:
                        # Only prefix chapter number when chapter is a note-items container (e.g. "六、合并财务报表项目附注").
                        canon_path = f"{parent.canonical_path}.{seg}"
                    elif lvl == 2:
                        canon_path = seg
                    else:
                        canon_path = _combine_note_path(parent.canonical_path if parent else "", lvl, seg)

                    h_scope = detect_scope(title)
                    eff_scope = h_scope if h_scope != "unknown" else (parent.scope if parent else "unknown")
                    h_curr, h_unit = detect_currency_unit(title)
                    eff_curr = h_curr or (parent.currency if parent and parent.currency else current_currency)
                    eff_unit = h_unit or (parent.unit if parent and parent.unit else current_unit)

                    node = get_or_create_node(
                        region=area,
                        level=lvl,
                        raw_number=raw_num,
                        canonical_path=canon_path,
                        title=title,
                        scope=eff_scope,
                        currency=eff_curr,
                        unit=eff_unit,
                        parent=parent,
                    )
                    # Register bare-number alias for sub-levels inside chapterless documents only.
                    if lvl == 2 and parent is not None and not _GENERIC_NOTE_SECTION_RE.search(parent.title):
                        pass
                    stack.append(node)
                    pending_subtitle = ""
                else:
                    if stack:
                        stack[-1].paragraphs.append(block)
                        # Track potential sub-table caption just before a table (e.g. "按市场分类", "将净利润调节为经营活动的现金流量").
                        if not _is_generic_subtitle(flat) and not re.search(r"^[（(][a-z0-9]+[）)]", simp):
                            pending_subtitle = strip_continuation_suffix(flat).strip(" ：:")
            continue

        # RawTable handling.
        raw_tbl: RawTable = block
        if area == "audit" or (area == "main" and _is_signature_table(raw_tbl)):
            lt = parse_raw_table(
                raw_tbl,
                table_id=f"T{raw_tbl.table_no:03d}",
                region="audit",
                statement_type="说明表",
                title=raw_tbl.preceding_heading or "审计报告表",
                default_currency=current_currency,
                default_unit=current_unit,
            )
            all_parsed.append(lt)
            continue

        if area == "main" and raw_tbl.rows >= 5:
            seen_main_table = True
            stmt_type = _classify_main_statement_type(raw_tbl)
            title_hint = last_main_heading or raw_tbl.preceding_heading or raw_tbl.active_header or stmt_type
            # Detect table scope: prefer explicit body heading in this section, then active section header, then preceding heading.
            tbl_scope = detect_scope(raw_tbl.active_header)
            if tbl_scope == "unknown":
                tbl_scope = detect_scope(raw_tbl.preceding_heading)
            if tbl_scope == "unknown" and last_main_heading:
                tbl_scope = detect_scope(last_main_heading)
            # If the table's body heading clearly names a single entity scope (e.g. Xinhua "公司股东权益变动表"), prefer it over a generic section header.
            if raw_tbl.preceding_heading and _MAIN_STMT_TITLE_RE.search(to_simplified(raw_tbl.preceding_heading)):
                ps = detect_scope(raw_tbl.preceding_heading)
                if ps != "unknown":
                    tbl_scope = ps
            # When the table header has both 合并 and 公司 side-by-side (e.g. "合并及公司资产负债表"), keep table scope unknown so columns carry their own scope.
            if last_main_heading and _MAIN_STMT_TITLE_RE.search(to_simplified(last_main_heading)):
                ls_simp = to_simplified(last_main_heading)
                if re.search(r"合并.*公司|consolidated.*company", ls_simp, re.IGNORECASE) and not re.search(r"股东权益变动表|changes\s+in\s+equity", ls_simp, re.IGNORECASE):
                    tbl_scope = "unknown"
            # For ZhongAn-style split tables where a section header was mislabelled but the table has 资产/负债/权益, keep scope from active header if non-empty.
            if stmt_type == "股东权益变动表" and raw_tbl.preceding_heading:
                ps = detect_scope(raw_tbl.preceding_heading)
                if ps != "unknown":
                    tbl_scope = ps
            # Inherit note column if this table is immediately after a main table with identical col count and no header.
            inherited: dict[int, str] | None = None
            if (
                prev_main_note_cols
                and raw_tbl.table_no == prev_main_tbl_no + 1
                and raw_tbl.cols == prev_main_col_count
            ):
                inherited = prev_main_note_cols

            lt = parse_raw_table(
                raw_tbl,
                table_id=f"M{raw_tbl.table_no:03d}",
                region="main",
                statement_type=stmt_type,
                title=strip_continuation_suffix(title_hint),
                default_scope=tbl_scope,
                default_currency=current_currency,
                default_unit=current_unit,
                inherited_note_cols=inherited,
            )
            if lt.note_ref_columns:
                prev_main_note_cols = {c.col_idx: c.note_chapter_prefix for c in lt.note_ref_columns}
            else:
                prev_main_note_cols = {}
            prev_main_col_count = raw_tbl.cols
            prev_main_tbl_no = raw_tbl.table_no
            main_raw_parsed.append(lt)
            all_parsed.append(lt)
            continue

        # Note / supplementary table.
        # Check for embedded note heading rows in pure heading layout tables (e.g. ['3.', '交易性金融资产'])
        # or top rows of a note table (e.g. ['七、...', '23. 其他综合收益']).
        # Strictly require an explicit numbered note marker followed by a real title (never a date/year/unit).
        _EMB_HEADING_RE = re.compile(r"^\d{1,3}\.\s*[\u3400-\u9fffA-Za-z]")
        _EMB_BAD_RE = re.compile(r"january|february|march|april|may|june|july|august|september|october|november|december|rmb|hkd|usd|notes?\b|20\d{2}|total|subtotal|合计|小计", re.IGNORECASE)
        scan_limit = raw_tbl.rows if raw_tbl.rows <= 2 else min(4, raw_tbl.rows)
        for r_i in range(scan_limit):
            seen_txt = []
            for c in raw_tbl.grid[r_i]:
                t = " ".join(c.text.split()).strip()
                if t and (not seen_txt or seen_txt[-1] != t):
                    seen_txt.append(t)
            if not seen_txt:
                continue
            joined_r = " ".join(seen_txt)
            if len(joined_r) > 55 or not _EMB_HEADING_RE.match(joined_r) or _EMB_BAD_RE.search(joined_r):
                continue
            if any(re.search(r"\d{1,3},\d{3}", c.text) for row_g in raw_tbl.grid[: scan_limit] for c in row_g):
                continue
            emb_h = _parse_note_heading(ParagraphBlock(block_idx=-1, section_idx=raw_tbl.section_idx, text=joined_r, raw_text=joined_r, bold=True))
            if emb_h is not None and emb_h[0] == 2:
                lvl, raw_num, h_title, seg = emb_h
                while stack and stack[-1].level >= lvl:
                    stack.pop()
                parent = stack[-1] if stack else None
                canon_path = f"{parent.canonical_path}.{seg}" if (parent and parent.level == 1) else seg
                h_scope = detect_scope(h_title)
                eff_scope = h_scope if h_scope != "unknown" else (parent.scope if parent else "unknown")
                h_curr, h_unit = detect_currency_unit(h_title)
                eff_curr = h_curr or (parent.currency if parent and parent.currency else current_currency)
                eff_unit = h_unit or (parent.unit if parent and parent.unit else current_unit)
                node = get_or_create_node(
                    region=area, level=lvl, raw_number=raw_num, canonical_path=canon_path,
                    title=h_title, scope=eff_scope, currency=eff_curr, unit=eff_unit, parent=parent,
                )
                stack.append(node)
                pending_subtitle = ""
                break
        if raw_tbl.rows == 1 and stack and not any(re.search(r"\d{1,3},\d{3}", c.text) for c in raw_tbl.grid[0]):
            t_join = " ".join(c.text.strip() for c in raw_tbl.grid[0] if c.text.strip())
            if _EMB_HEADING_RE.match(t_join) and not _EMB_BAD_RE.search(t_join):
                continue

        cur_node = stack[-1] if stack else None
        note_path = cur_node.canonical_path if cur_node else ""
        note_title = cur_node.title if cur_node else (raw_tbl.preceding_heading or "附注表")
        note_scope = cur_node.scope if cur_node else "unknown"
        note_curr = (cur_node.currency if cur_node and cur_node.currency else "") or current_currency
        note_unit = (cur_node.unit if cur_node and cur_node.unit else "") or current_unit
        lt = parse_raw_table(
            raw_tbl,
            table_id=f"NT{raw_tbl.table_no:03d}",
            region=area,
            statement_type="附注",
            title=note_title,
            subtitle=pending_subtitle,
            note_path=note_path,
            default_scope=note_scope,
            default_currency=note_curr,
            default_unit=note_unit,
        )
        pending_subtitle = ""
        if cur_node is not None:
            cur_node.tables.append(lt)
        note_raw_parsed.append(lt)
        all_parsed.append(lt)

    # Merge split physical tables logically while keeping full provenance (phys_table_nos).
    merged_main = merge_main_tables(main_raw_parsed)
    merged_note = merge_note_tables(note_raw_parsed)

    # Also update OutlineNode.tables with merged note tables so L2 queries see logical tables.
    merged_by_node: dict[str, list[LogicalTable]] = defaultdict(list)
    for nt in merged_note:
        merged_by_node[nt.note_path].append(nt)
    for node in nodes.values():
        if node.canonical_path in merged_by_node:
            node.tables = list(merged_by_node[node.canonical_path])

    # Single-entity inference (e.g. HKFRS Consolidated-only or single-company report).
    is_single = _infer_single_entity_document(merged_main)
    if is_single:
        for tbl in merged_main:
            tbl.scope = "单主体"
            for c in tbl.amount_columns:
                c.scope = "单主体"

    # Backfill default currency/unit from parsed main tables when section banners omitted them.
    if not current_currency:
        mc = [t.currency for t in merged_main if t.currency]
        if mc:
            current_currency = max(set(mc), key=mc.count)
    if not current_unit:
        mu = [t.unit for t in merged_main if t.unit]
        if mu:
            current_unit = max(set(mu), key=mu.count)

    return DocumentStructure(
        document=doc,
        nodes=nodes,
        root_ids=root_ids,
        main_tables=merged_main,
        note_tables=merged_note,
        note_index=dict(note_index),
        all_tables=all_parsed,
        is_single_entity=is_single,
        default_currency=current_currency,
        default_unit=current_unit,
    )
