"""Evidence and decisions shared by note extraction, reconciliation and export."""

import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path


DIAGNOSTICS = {
    "NOT_SUPPORTED_PROFILE": ("附注分析尚未适配", "查看当前报告的支持范围"),
    "NOT_FOUND_NOTE": ("未定位引用附注", "从主表引用和附注目录确认编号"),
    "MAIN_TABLE_NOT_RECOGNIZED": ("未定位可分析的主表引用", "核对主表、金额列和附注编号"),
    "TABLE_NOT_RECOGNIZED": ("附注表格尚未恢复", "打开候选页核对表格或正文披露"),
    "CONTINUATION_UNBOUND": ("附注续页表头待确认", "核对上一页标题和本页列位置"),
    "SCOPE_CONFLICT": ("附注口径与主表不一致", "核对合并与公司披露"),
    "PERIOD_NOT_BOUND": ("附注期间待确认", "核对年度、期初期末及重述说明"),
    "COLUMN_NOT_BOUND": ("附注金额列待确认", "核对目标列及列头"),
    "CONCEPT_NOT_MATCHED": ("表格行与主表科目未建立对应", "核对行名、合计层级或补充术语"),
    "CONCEPT_AMBIGUOUS": ("科目术语存在冲突", "核对术语配置的适用范围"),
    "MULTIPLE_AMOUNT_CANDIDATES": ("存在多个独立的金额候选", "按原文行、列和口径确认候选"),
    "DISCLOSURE_NOT_SEPARATE": ("引用附注未单列该金额", "核对分项披露或相关报表"),
    "UNIT_OR_CURRENCY_CONFLICT": ("币种或计量单位不同", "核对原表单位及换算关系"),
    "OCR_LOW_CONFIDENCE": ("关键金额识别质量不足", "对照 PDF 原页核对数字"),
    "EXTRACTION_ERROR": ("未取得可读页面", "核对原文件或本地 OCR 支持"),
}

CONFIRMED = "CONFIRMED"
VERSION = "2.0"


def load_rules(root: Path, user_path: Path | None = None):
    """Snapshot the same validated JSON rules for the whole task."""
    warning = None
    for path in (user_path, root / "note_aliases.json"):
        if path is None or not path.is_file():
            continue
        try:
            raw = path.read_bytes()
            rules = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(rules, dict) or rules.get("schema_version", 1) != 1:
                raise ValueError("不支持的附注规则版本")
            for group in rules["equivalent_labels"]:
                if not isinstance(group, list) or len(group) < 2 or not all(isinstance(x, str) and x.strip() for x in group):
                    raise ValueError("等价标签须含至少两项非空文字")
            for key in ("xinhua_rows_by_note_title", "rows_by_note_title", "related_sources"):
                mapping = rules.get(key, {})
                if not isinstance(mapping, dict):
                    raise ValueError(f"{key} 须为对象")
                for label, value in mapping.items():
                    valid = isinstance(value, str) if key == "related_sources" else (
                        isinstance(value, dict) and all(isinstance(v, str) and v.strip() for v in value.values()))
                    if not label.strip() or not valid:
                        raise ValueError(f"{key} 含无效映射")
            contexts = rules.get("context_rows", {})
            if not isinstance(contexts, dict) or any(
                not isinstance(group, dict) or any(
                    not isinstance(item, dict) or set(item) != {"row", "after"}
                    or not all(isinstance(v, str) and v.strip() for v in item.values())
                    for item in group.values()
                ) for group in contexts.values()
            ):
                raise ValueError("context_rows 每条规则须指定非空的 row 和 after")
            normalized = {}
            for group in rules["equivalent_labels"]:
                for label in group:
                    if label in normalized and normalized[label] != group[0]:
                        raise ValueError(f"等价标签冲突：{label}")
                    normalized[label] = group[0]
            return rules, {"version": rules.get("rules_version", "1"), "sha256": hashlib.sha256(raw).hexdigest(),
                           "path": str(path), "warning": warning}
        except (ValueError, KeyError, TypeError, OSError) as exc:
            if path != user_path:
                raise
            warning = f"附注规则无效，已使用内置规则。{exc}"
    raise FileNotFoundError("缺少内置附注规则")


def candidate_record(head, row, index, basis, source_type, money, rejection=None):
    column = row["columns"][index] if len(row["columns"]) == len(row["years"]) else row["columns"]
    bbox = row["bboxes"][index] if isinstance(column, int) else None
    key = [head["page_number"], row["line_index"], column, row["years"][index], row.get("header_page"), head["title"]]
    return {
        "id": hashlib.sha256(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()[:16],
        "page": head["page_number"], "table": head["title"], "label": row["label"],
        "text": row["text"], "value": str(row["values"][index]), "raw_amount": row["tokens"][index],
        "period": row["years"][index], "scope": head["scope"],
        "period_type": (row["period_types"] + [None] * len(row["years"]))[index],
        "restated": (row["restated"] + [None] * len(row["years"]))[index],
        "column": column, "column_semantics": row["role"], "headers": row["header"],
        "header_page": row.get("header_page", head["page_number"]),
        "bbox": bbox, "component_bboxes": row.get("component_bboxes", []) + (
            row["bboxes"] if isinstance(column, list) else []),
        "method": row["method"], "confidence": row["confidence"],
        "source_type": source_type, "match_basis": basis, "rejection": rejection,
        "score": {"行匹配": 2 if basis == "原文科目" else 1 if basis else 0,
                  "期间": int(bool(row["years"][index])), "金额坐标": int(bool(bbox))},
        "currency": money[0], "unit": money[1],
    }


def resolve_period(candidates, period, period_type, money, restated=None):
    """Return a structural decision. The primary statement value is never an input."""
    year = re.search(r"20\d{2}", period)
    if not year or re.search(r"年初|期初", period):
        return "PERIOD_NOT_BOUND", None
    relevant = [item for item in candidates if item["period"] == year[0]]
    if not relevant:
        return "PERIOD_NOT_BOUND", None
    bound = [item for item in relevant if item["period_type"] in (None, period_type)
             and (item["restated"] is None or restated is None or restated == item["restated"])]
    if not bound:
        return "PERIOD_NOT_BOUND", None
    comparable = [item for item in bound if (item["currency"], item["unit"]) == money]
    if not comparable:
        return "UNIT_OR_CURRENCY_CONFLICT", None
    if len(comparable) != 1:
        return "MULTIPLE_AMOUNT_CANDIDATES", None
    selected, = comparable
    if selected["confidence"] < 0.8:
        return "OCR_LOW_CONFIDENCE", None
    return CONFIRMED, selected


def compare_amounts(main_value, note_value, confidence, tolerance=Decimal(1)):
    difference = main_value - note_value
    opposite = main_value * note_value < 0
    if opposite and abs(main_value + note_value) <= tolerance:
        return "SIGN_CONVENTION_DIFFERENCE", "待人工复核", None
    if confidence < 0.8:
        return "LOW_CONFIDENCE", "待人工复核", None
    if opposite:
        return "SIGN_AND_VALUE_DIFFERENCE", "待人工复核", difference
    if abs(difference) <= tolerance:
        return "MATCHED", "一致", difference
    return "DIFFERENT", "不一致", difference
