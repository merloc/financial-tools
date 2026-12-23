"""Generic bilingual text, numeral, date/period, amount, and note-path utilities."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

from audit_v2.models.structure import PeriodInfo

# Common Traditional -> Simplified characters appearing in HKFRS / PRC financial reports.
_TRAD_TO_SIMP = str.maketrans({
    "資": "资", "產": "产", "負": "负", "債": "债", "權": "权", "益": "益",
    "股": "股", "東": "东", "利": "利", "潤": "润", "損": "损", "收": "收",
    "入": "入", "支": "支", "出": "出", "費": "费", "稅": "税", "淨": "净",
    "總": "总", "合": "合", "計": "计", "額": "额", "餘": "余", "金": "金",
    "現": "现", "流": "流", "量": "量", "動": "动", "變": "变", "表": "表",
    "財": "财", "務": "务", "報": "报", "附": "附", "註": "注", "釋": "释",
    "並": "并", "併": "并", "團": "团", "司": "司", "營": "营", "業": "业",
    "投": "投", "融": "融", "幣": "币", "萬": "万", "億": "亿", "元": "元",
    "續": "续", "補": "补", "充": "充", "料": "料", "應": "应", "款": "款",
    "預": "预", "付": "付", "長": "长", "期": "期", "無": "无", "形": "形",
    "價": "价", "值": "值", "折": "折", "舊": "旧", "攤": "摊", "銷": "销",
    "減": "减", "準": "准", "備": "备", "賬": "账", "帳": "账", "餘": "余",
    "歸": "归", "屬": "属", "於": "于", "綜": "综", "劃": "划", "分": "分",
    "險": "险", "同": "同", "組": "组", "織": "织", "項": "项", "目": "目",
    "調": "调", "節": "节", "說": "说", "明": "明", "數": "数", "據": "据",
    "單": "单", "位": "位", "類": "类", "別": "别", "對": "对", "與": "与",
    "關": "关", "聯": "联", "其": "其", "他": "他", "經": "经", "籌": "筹",
    "開": "开", "發": "发", "實": "实", "際": "际", "虧": "亏", "盈": "盈",
    "轉": "转", "讓": "让", "處": "处", "置": "置", "購": "购", "買": "买",
    "賣": "卖", "還": "还", "貸": "贷", "借": "借", "存": "存", "取": "取",
    "銀": "银", "行": "行", "證": "证", "券": "券", "匯": "汇", "率": "率",
    "兌": "兑", "換": "换", "遞": "递", "延": "延", "所": "所", "得": "得",
    "間": "间", "認": "认", "終": "终", "止": "止", "持": "持", "有": "有",
    "獨": "独", "師": "师", "審": "审", "狀": "状", "況": "况", "儲": "储",
    "傭": "佣", "墊": "垫", "錄": "录", "當": "当", "約": "约", "結": "结",
    "進": "进", "沖": "冲", "積": "积", "風": "风", "庫": "库", "專": "专",
    "優": "优", "僅": "仅", "將": "将", "須": "须", "給": "给", "賠": "赔",
    "償": "偿", "滿": "满", "簽": "签", "質": "质", "擔": "担", "離": "离",
    "職": "职", "辭": "辞", "獎": "奖", "勵": "励", "養": "养", "醫": "医",
    "療": "疗", "傷": "伤", "賃": "赁", "廠": "厂", "機": "机", "設": "设",
    "車": "车", "輛": "辆", "裝": "装", "譽": "誉", "係": "系", "為": "为",
    "從": "从", "內": "内", "後": "后", "來": "来", "時": "时", "體": "体",
    "個": "个", "條": "条", "國": "国", "際": "际", "構": "构", "軟": "软",
    "築": "筑", "運": "运", "輸": "输", "電": "电", "腦": "脑", "辦": "办",
    "戶": "户", "號": "号", "編": "编", "標": "标", "題": "题", "頁": "页",
    "檔": "档", "託": "托", "監": "监", "評": "评", "測": "测", "試": "试",
    "確": "确", "詳": "详", "見": "见", "載": "载", "這": "这", "該": "该",
    "過": "过", "達": "达", "納": "纳", "繳": "缴", "會": "会", "廣": "广",
    "異": "异", "純": "纯", "獲": "获", "適": "适", "無": "无", "與": "与",
    "核": "核", "幣": "币", "買": "买", "賣": "卖", "萬": "万", "億": "亿",
    "績": "绩", "響": "响", "責": "责", "貨": "货", "賺": "赚", "貼": "贴",
    "贖": "赎", "災": "灾", "佔": "占", "佈": "布", "兩": "两", "則": "则",
    "複": "复", "復": "复", "稱": "称", "礎": "础", "統": "统", "繼": "继",
    "細": "细", "級": "级", "採": "采", "撥": "拨", "訂": "订", "記": "记",
    "規": "规", "製": "制", "視": "视", "觀": "观", "識": "识", "議": "议",
    "論": "论", "護": "护", "諾": "诺", "訊": "讯", "較": "较", "連": "连",
    "違": "违", "選": "选", "邊": "边", "隨": "随", "雙": "双", "顯": "显",
    "點": "点", "壽": "寿", "參": "参", "員": "员", "協": "协", "創": "创",
    "勞": "劳", "場": "场", "執": "执", "導": "导", "層": "层", "強": "强",
    "態": "态", "慮": "虑", "掛": "挂", "擁": "拥", "擇": "择", "斷": "断",
    "歷": "历", "曆": "历", "殘": "残", "決": "决", "沒": "没", "濟": "济",
    "眾": "众", "種": "种", "範": "范", "紅": "红", "維": "维", "網": "网",
    "線": "线", "義": "义", "臨": "临", "週": "周", "郵": "邮", "釐": "厘",
    "針": "针", "錯": "错", "鍵": "键", "門": "门", "閱": "阅", "闡": "阐",
    "階": "阶", "頒": "颁", "麼": "么", "傳": "传", "僱": "雇", "問": "问",
    "嚴": "严", "圍": "围", "堅": "坚", "學": "学", "張": "张", "徹": "彻",
    "戰": "战", "擬": "拟", "書": "书", "樓": "楼", "樣": "样", "檢": "检",
    "溝": "沟", "潔": "洁", "牽": "牵", "獻": "献", "環": "环", "畢": "毕",
    "疇": "畴", "穩": "稳", "紀": "纪", "絡": "络", "緊": "紧", "緩": "缓",
    "繞": "绕", "繫": "系", "罰": "罚", "羅": "罗", "聞": "闻", "聲": "声",
    "聽": "听", "興": "兴", "舉": "举", "華": "华", "蓋": "盖", "虛": "虚",
    "討": "讨", "訓": "训", "詢": "询", "話": "话", "誠": "诚", "諮": "咨",
    "講": "讲", "讀": "读", "貢": "贡", "貫": "贯", "蹤": "踪", "輪": "轮",
    "遲": "迟", "錢": "钱", "鑑": "鉴", "陽": "阳", "隊": "队", "鞏": "巩",
    "順": "顺", "領": "领", "頭": "头", "願": "愿", "馬": "马", "驅": "驱",
    "驗": "验", "亞": "亚", "們": "们", "塊": "块", "壓": "压", "帶": "带",
    "桿": "杆", "極": "极", "槓": "杠", "漸": "渐", "疊": "叠", "筆": "笔",
    "謹": "谨", "邁": "迈", "鎖": "锁", "靈": "灵", "顧": "顾", "夠": "够",
    "捨": "舍", "簡": "简", "紹": "绍", "脹": "胀", "冊": "册", "區": "区",
    "剛": "刚", "勢": "势", "喪": "丧", "圖": "图", "幫": "帮", "廢": "废",
    "揮": "挥", "擾": "扰", "暢": "畅", "滲": "渗", "貪": "贪", "勁": "劲",
    "賴": "赖", "詮": "诠", "艷": "艳", "薦": "荐", "萊": "莱", "騷": "骚",
    "馮": "冯", "劉": "刘",
    "術": "术", "躍": "跃", "暫": "暂", "遠": "远", "潛": "潜", "課": "课",
    "許": "许", "彌": "弥", "農": "农", "跡": "迹", "難": "难", "盧": "卢",
    "趨": "趋", "訴": "诉", "賓": "宾", "訟": "讼", "氣": "气", "爾": "尔",
    "蘭": "兰", "韓": "韩", "慣": "惯", "幾": "几", "盤": "盘", "儘": "尽",
    "盡": "尽", "絕": "绝", "鑒": "鉴", "啟": "启", "頻": "频", "歐": "欧",
    "賦": "赋", "屆": "届", "蝕": "蚀", "銖": "铢", "偉": "伟", "擴": "扩",
    "倉": "仓", "蘇": "苏", "傑": "杰", "灣": "湾", "樂": "乐", "榮": "荣",
    "雜": "杂", "轄": "辖", "猶": "犹", "隱": "隐", "貴": "贵", "鈎": "钩",
    "惡": "恶", "貿": "贸", "澤": "泽", "曉": "晓", "尋": "寻", "傢": "家",
    "龍": "龙", "寧": "宁", "島": "岛", "櫃": "柜", "雖": "虽", "緬": "缅",
    "憑": "凭", "謝": "谢", "崗": "岗", "孫": "孙", "陸": "陆", "薩": "萨",
    "奧": "奥", "側": "侧", "輕": "轻", "驟": "骤", "毀": "毁", "滾": "滚",
    "衝": "冲", "棄": "弃", "鎊": "镑", "駐": "驻", "恆": "恒", "爭": "争",
    "陣": "阵", "請": "请", "滯": "滞", "寬": "宽", "豐": "丰", "貶": "贬",
    "楊": "杨", "鳳": "凤", "溫": "温", "罷": "罢", "颱": "台", "攬": "揽",
    "愛": "爱", "絀": "绌", "滅": "灭", "鑽": "钻", "飛": "飞", "隻": "只",
    "篩": "筛", "糾": "纠", "談": "谈", "諸": "诸",
})

_CHINESE_NUM_MAP = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}

_DASH_VALUES = {"-", "－", "–", "—", "―", "−", "‐"}
_NA_VALUES = {"", "/", "//", "N/A", "n/a", "不适用", "不適用", "无", "無", "NIL", "nil"}

_PURE_NUMERIC_RE = re.compile(
    r"^[（(]?\s*[-−+]?\s*\d{1,3}(?:[,，\s]\d{3})*(?:\.\d+)?\s*[)）]?\s*%?$"
    r"|^[（(]?\s*[-−+]?\s*\d+(?:\.\d+)?\s*[)）]?\s*%?$"
)

_MONTHS = {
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

_YEAR_ONLY_RE = re.compile(r"^(?:19|20)\d{2}$")
_CN_FULL_DATE_RE = re.compile(r"((?:19|20)\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_CN_YEAR_RE = re.compile(r"((?:19|20)\d{2})\s*年(?:度|\s*12\s*月\s*31\s*日止年度)?")
_ISO_DATE_RE = re.compile(r"((?:19|20)\d{2})[-/](\d{1,2})[-/](\d{1,2})")
_EN_DMY_RE = re.compile(
    r"(\d{1,2})\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+((?:19|20)\d{2})",
    re.IGNORECASE,
)
_EN_MDY_RE = re.compile(
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2}),?\s+((?:19|20)\d{2})",
    re.IGNORECASE,
)
_EN_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_PERIOD_HINT_RE = re.compile(
    r"年度|止年度|本期|上期|本年|上年|当期|去年|year\s+ended|for\s+the\s+year|during\s+the\s+year",
    re.IGNORECASE,
)
_POINT_HINT_RE = re.compile(
    r"as\s+at|balance\s+as\s+at|at\s+\d{1,2}\s+[a-z]+|\d{1,2}月\d{1,2}日|财政年初|财政年末|年初|年末|期初|期末|opening|closing",
    re.IGNORECASE,
)
_CONTINUATION_SUFFIX_RE = re.compile(
    r"[\s\-—–]*(?:[（(]\s*(?:续|續|continued|cont\.?|cont'd)\s*[）)]|[-—–]\s*(?:续|續)|(?<!\w)续|(?<!\w)continued)\s*$",
    re.IGNORECASE,
)


def to_simplified_chars(text: str) -> str:
    """Translate Traditional Chinese characters to Simplified without altering ASCII/punctuation."""
    return (text or "").translate(_TRAD_TO_SIMP)


def to_simplified(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").translate(_TRAD_TO_SIMP)


def compact(text: str) -> str:
    return re.sub(r"[\s\u00a0\u200b\ufeff\u3000]+", "", to_simplified(text))


def strip_continuation_suffix(text: str) -> str:
    cur = (text or "").strip()
    while True:
        nxt = _CONTINUATION_SUFFIX_RE.sub("", cur).strip(" -—–")
        if nxt == cur:
            return cur
        cur = nxt


def chinese_or_arabic_to_int(token: str) -> int | None:
    t = compact(token)
    if not t:
        return None
    if t.isdigit():
        return int(t)
    if "百" in t:
        left, _, right = t.partition("百")
        hundreds = _CHINESE_NUM_MAP.get(left, 1) if left else 1
        rest = chinese_or_arabic_to_int(right) if right else 0
        return hundreds * 100 + (rest or 0)
    if "十" in t:
        left, _, right = t.partition("十")
        tens = _CHINESE_NUM_MAP.get(left, 1) if left else 1
        ones = _CHINESE_NUM_MAP.get(right, 0) if right else 0
        return tens * 10 + ones
    if t in _CHINESE_NUM_MAP:
        return _CHINESE_NUM_MAP[t]
    return None


def canonicalize_note_path(raw: str) -> str:
    """Normalize a note reference path into canonical dot/paren form.

    Examples:
        '六.17(a)'   -> '6.17(a)'
        '附注十一.1'  -> '11.1'
        '56(6)'      -> '56(6)'
        '39 (a)'     -> '39(a)'
        '2.2.1'      -> '2.2.1'
        '六'         -> '6'
    """
    s = compact(raw)
    s = re.sub(r"^(?:附注|注|notes?(?:no\.?|number|ref\.?)?)", "", s, flags=re.IGNORECASE)
    s = s.strip(".、．:-")
    if not s:
        return ""
    # Split off trailing parenthesized sub-note markers: (1), (a), (i), (一)
    paren_parts: list[str] = []
    paren_re = re.compile(r"\(([A-Za-z0-9一二三四五六七八九十]+)\)")
    base = s
    matches = list(paren_re.finditer(s))
    if matches:
        base = s[: matches[0].start()]
        for m in matches:
            inner = m.group(1)
            num = chinese_or_arabic_to_int(inner)
            if num is not None and not inner.isascii():
                paren_parts.append(f"({num})")
            else:
                paren_parts.append(f"({inner.lower()})")
    segments = [seg for seg in re.split(r"[.、．]+", base) if seg]
    norm_segs: list[str] = []
    for seg in segments:
        num = chinese_or_arabic_to_int(seg)
        if num is not None:
            norm_segs.append(str(num))
        else:
            norm_segs.append(seg.lower())
    return ".".join(norm_segs) + "".join(paren_parts)


def parse_cell_value(text: str) -> tuple[Decimal | None, str]:
    """Parse a financial cell into (Decimal | None, kind).

    kind in {"amount", "dash_zero", "percent", "empty", "text"}.
    Dashes ('-', '—', '–', '－') ALWAYS map to Decimal('0'), never gaps/breaks.
    """
    raw = unicodedata.normalize("NFKC", text or "").strip()
    if not raw:
        return None, "empty"
    if raw in _DASH_VALUES:
        return Decimal("0"), "dash_zero"
    if raw in _NA_VALUES:
        return None, "empty"
    if _YEAR_ONLY_RE.fullmatch(raw) and len(raw) == 4:
        # Bare 4-digit year might be a header, not an amount; table_parser handles context.
        pass
    # Reject cells containing date/Chinese words other than unit symbols.
    if re.search(r"[年月日度]|[a-zA-Z\u3400-\u9fff]{1,}", raw):
        return None, "text"
    cleaned = raw.replace(" ", "").replace("\u00a0", "").replace("，", "").replace(",", "")
    if cleaned in _DASH_VALUES:
        return Decimal("0"), "dash_zero"
    is_pct = cleaned.endswith("%")
    if is_pct:
        cleaned = cleaned[:-1]
    neg = False
    if (cleaned.startswith("(") and cleaned.endswith(")")) or (
        cleaned.startswith("（") and cleaned.endswith("）")
    ):
        neg = True
        cleaned = cleaned[1:-1]
    cleaned = cleaned.replace("−", "-").strip()
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", cleaned):
        return None, "text"
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        return None, "text"
    if neg:
        val = -abs(val)
    return val, ("percent" if is_pct else "amount")


_UNIT_SUFFIX_RE = re.compile(
    r"(?:(?:HK|US|RMB|CNY)\s*\$?\s*['’]000(?:,000)?|\$\s*['’]000(?:,000)?|"
    r"(?:百万|十万|万|千)?(?:美元|港元|港币|人民币|元)|"
    r"(?:in\s+)?(?:millions?|thousands?)|\b(?:HKD|USD|RMB|CNY)\b)",
    re.IGNORECASE,
)


def _strip_currency_unit_suffix(text: str) -> str:
    return _UNIT_SUFFIX_RE.sub(" ", text or "")


def is_date_or_period_header(text: str) -> bool:
    raw = unicodedata.normalize("NFKC", text or "").strip()
    if not raw:
        return False
    if _CN_FULL_DATE_RE.search(raw) or _ISO_DATE_RE.search(raw) or _EN_DMY_RE.search(raw) or _EN_MDY_RE.search(raw):
        return True
    if _CN_YEAR_RE.search(raw):
        return True
    if _YEAR_ONLY_RE.fullmatch(compact(raw)):
        return True
    stripped_unit = compact(_strip_currency_unit_suffix(to_simplified(raw)))
    if _YEAR_ONLY_RE.fullmatch(stripped_unit):
        return True
    if re.fullmatch(r"(?:于?(?:财政)?(?:年初|年末|期初|期末))(?:余额|餘額|结余|結餘)?", compact(raw)):
        return True
    if _EN_YEAR_RE.search(raw) and _PERIOD_HINT_RE.search(raw):
        return True
    return False


def parse_period_info(text: str, *, fallback_year: int | None = None, statement_type: str = "") -> PeriodInfo:
    """Extract PeriodInfo from a header or row label."""
    raw = unicodedata.normalize("NFKC", text or "").strip()
    norm = to_simplified(raw)
    if not norm:
        return PeriodInfo()

    balance_edge = ""
    if re.search(r"财政年初|年初|期初|opening|at\s+1\s+january|1\s+january|1月1日", norm, re.IGNORECASE):
        balance_edge = "opening"
    elif re.search(r"财政年末|年末|期末|closing|at\s+31\s+december|31\s+december|12月31日", norm, re.IGNORECASE):
        balance_edge = "closing"

    is_duration_stmt = statement_type in {"利润表", "全面收益表", "现金流量表"}
    has_duration_hint = bool(_PERIOD_HINT_RE.search(norm)) and not bool(
        re.search(r"^\s*(?:at|as\s+at)\b", norm, re.IGNORECASE)
    )

    m = _CN_FULL_DATE_RE.search(norm)
    if m and not re.search(r"止年度", norm):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        edge = balance_edge or ("opening" if (mo, d) == (1, 1) else ("closing" if (mo, d) == (12, 31) else ""))
        return PeriodInfo(kind="point", label=f"{y:04d}-{mo:02d}-{d:02d}", year=y, end_date=f"{y:04d}-{mo:02d}-{d:02d}", balance_edge=edge)
    if m and re.search(r"止年度", norm):
        y = int(m.group(1))
        return PeriodInfo(kind="duration", label=f"{y:04d}年度", year=y, start_date=f"{y:04d}-01-01", end_date=f"{y:04d}-12-31")

    m = _ISO_DATE_RE.search(norm)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        edge = balance_edge or ("opening" if (mo, d) == (1, 1) else ("closing" if (mo, d) == (12, 31) else ""))
        return PeriodInfo(kind="point", label=f"{y:04d}-{mo:02d}-{d:02d}", year=y, end_date=f"{y:04d}-{mo:02d}-{d:02d}", balance_edge=edge)

    m = _EN_DMY_RE.search(norm)
    if m:
        d, m_name, y = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        mo = _MONTHS[m_name]
        if has_duration_hint:
            return PeriodInfo(kind="duration", label=f"{y:04d}年度", year=y, start_date=f"{y:04d}-01-01", end_date=f"{y:04d}-{mo:02d}-{d:02d}")
        edge = balance_edge or ("opening" if (mo, d) == (1, 1) else ("closing" if (mo, d) == (12, 31) else ""))
        return PeriodInfo(kind="point", label=f"{y:04d}-{mo:02d}-{d:02d}", year=y, end_date=f"{y:04d}-{mo:02d}-{d:02d}", balance_edge=edge)

    m = _EN_MDY_RE.search(norm)
    if m:
        m_name, d, y = m.group(1).lower(), int(m.group(2)), int(m.group(3))
        mo = _MONTHS[m_name]
        if has_duration_hint:
            return PeriodInfo(kind="duration", label=f"{y:04d}年度", year=y, start_date=f"{y:04d}-01-01", end_date=f"{y:04d}-{mo:02d}-{d:02d}")
        edge = balance_edge or ("opening" if (mo, d) == (1, 1) else ("closing" if (mo, d) == (12, 31) else ""))
        return PeriodInfo(kind="point", label=f"{y:04d}-{mo:02d}-{d:02d}", year=y, end_date=f"{y:04d}-{mo:02d}-{d:02d}", balance_edge=edge)

    m = _CN_YEAR_RE.search(norm)
    if m:
        y = int(m.group(1))
        return PeriodInfo(kind="duration", label=f"{y:04d}年度", year=y, start_date=f"{y:04d}-01-01", end_date=f"{y:04d}-12-31", balance_edge=balance_edge)

    # Check bare year (e.g. "2025", "2024", or "2025 $’000 千元")
    c = compact(norm)
    c_year = c if _YEAR_ONLY_RE.fullmatch(c) else compact(_strip_currency_unit_suffix(norm))
    if _YEAR_ONLY_RE.fullmatch(c_year):
        y = int(c_year)
        if is_duration_stmt:
            return PeriodInfo(kind="duration", label=f"{y:04d}年度", year=y, start_date=f"{y:04d}-01-01", end_date=f"{y:04d}-12-31")
        if statement_type == "资产负债表":
            return PeriodInfo(kind="point", label=f"{y:04d}-12-31", year=y, end_date=f"{y:04d}-12-31", balance_edge="closing")
        return PeriodInfo(kind="duration" if has_duration_hint else "year", label=f"{y:04d}", year=y, end_date=f"{y:04d}-12-31")

    if has_duration_hint:
        m_yr = _EN_YEAR_RE.search(norm)
        if m_yr:
            y = int(m_yr.group(1))
            return PeriodInfo(kind="duration", label=f"{y:04d}年度", year=y, start_date=f"{y:04d}-01-01", end_date=f"{y:04d}-12-31")

    if balance_edge:
        if fallback_year:
            date_str = f"{fallback_year:04d}-01-01" if balance_edge == "opening" else f"{fallback_year:04d}-12-31"
            return PeriodInfo(kind="point", label=date_str, year=fallback_year, end_date=date_str, balance_edge=balance_edge)
        return PeriodInfo(kind="point", label=balance_edge, balance_edge=balance_edge)

    return PeriodInfo()


def detect_scope(text: str) -> str:
    """Detect entity scope ('合并' | '母公司' | 'unknown') from a heading or column header."""
    norm = to_simplified(text or "")
    # Strip corporate entity legal suffixes so '股份有限公司' never triggers '母公司'.
    norm = re.sub(
        r"(?:股份|有限责任)?有限公司|co\.,?\s*ltd\.?|limited|corp\.?",
        "",
        norm,
        flags=re.IGNORECASE,
    )
    c = compact(norm).lower()
    if not c:
        return "unknown"
    has_cons = bool(re.search(r"合并|本集团|consolidated|\bgroup\b", c))
    has_comp = bool(
        re.search(
            r"母公司|本公司|本行|"
            r"(?:^|及|、)银行(?:资产负债表|财务状况表|利润表|损益表|综合收益表|全面收益表|现金流量表|股东权益变动表|所有者权益变动表|权益变动表|财务报表|口径|$)|"
            r"(?<!联营)(?<!合营)(?<!子)(?<!附属)(?<!控股)(?<!保险)(?<!证券)(?<!信托)(?<!基金)(?<!财务)(?<!租赁)(?<!关联)(?<!集团)(?<!集团内)(?<!内)公司(?!名|法|章程|债|股|发|业|简|的|及|与|和|间|内|款项)|"
            r"(?<!\w)company(?!\s+name)",
            c,
        )
    )
    if has_cons and has_comp:
        # Both present (e.g. "合并及公司资产负债表") -> ambiguous at table level.
        return "unknown"
    if has_cons:
        return "合并"
    if has_comp:
        return "母公司"
    return "unknown"


_UNIT_SCALE_TO_YUAN: dict[str, Decimal] = {
    "分": Decimal("0.01"),
    "仙": Decimal("0.01"),
    "美仙": Decimal("0.01"),
    "港仙": Decimal("0.01"),
    "cent": Decimal("0.01"),
    "cents": Decimal("0.01"),
    "元": Decimal("1"),
    "千元": Decimal("1000"),
    "万元": Decimal("10000"),
    "十万元": Decimal("100000"),
    "百万元": Decimal("1000000"),
    "千万元": Decimal("10000000"),
    "亿元": Decimal("100000000"),
}


def unit_scale_to_yuan(unit: str) -> Decimal | None:
    if not unit:
        return None
    u = compact(unit)
    return _UNIT_SCALE_TO_YUAN.get(u)


def unit_multiplier(src_unit: str, dst_unit: str) -> Decimal | None:
    """Return multiplier m such that value_in_src * m == value_in_dst."""
    if not src_unit or not dst_unit or src_unit == dst_unit:
        return Decimal("1")
    s = unit_scale_to_yuan(src_unit)
    d = unit_scale_to_yuan(dst_unit)
    if s is None or d is None:
        return None
    return s / d
