"""Select main-note target facts without value proximity."""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

from audit_core.note_refs import accounting_label_key, identity_label, parse_reference


TARGET_MOVEMENT_MARKERS = (
    "期初", "年初", "本年增加", "本年减少", "本期增加", "本期减少",
    "变动额", "摊销", "转回", "支付", "收到", "转出", "转入",
)
TERMINAL_LABELS = {
    "净额", "淨額", "账面价值", "賬面價值", "账面净值", "賬面淨值",
    "期末余额", "年末余额", "期末餘額", "年末餘額",
    "合计", "小计", "本期合计", "本年合计",
}
_STOP_WORDS = {
    "a", "an", "and", "as", "at", "by", "for", "from", "in", "of",
    "on", "or", "the", "to", "with",
}


def _compact(value) -> str:
    return re.sub(r"[\s\u1160\uffa0\ufff0\u200b]+", "", str(value or ""))


def _normalized_identity_title(value) -> str:
    text = _compact(identity_label(value))
    text = re.sub(
        r"^(?:附注|附註)?(?:\d{1,3}(?:\.\d+)*|[一二三四五六七八九十百]+)[.．、]?",
        "",
        text,
    )
    text = re.sub(
        r"(?:[（(](?:续|續|continued)[）)]|-?continued)$",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return text.strip(":：-—_")


def _period_key(fact) -> tuple[str, str, str, str, str]:
    period = fact.period
    return (
        str(period.kind or ""),
        str(period.as_of or ""),
        str(period.start_date or ""),
        str(period.end_date or ""),
        str(period.restatement or ""),
    )


def _semantic_tokens(value) -> set[str]:
    text = re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold())
    return {
        token for token in text.split()
        if len(token) >= 2 and token not in _STOP_WORDS
    }


def _column_header_bonus(main_label: str, headers) -> int:
    main_tokens = _semantic_tokens(main_label)
    if len(main_tokens) < 2:
        return 0
    best = 0
    for header in headers or []:
        header_tokens = _semantic_tokens(header)
        if len(header_tokens) < 2:
            continue
        overlap = len(main_tokens & header_tokens) / len(header_tokens)
        if overlap >= 0.6:
            best = max(best, round(overlap * 6))
    return best


def _embedded_detail_in_adjustment_group(main_label: str, note_label: str, fact) -> bool:
    evidence = dict(fact.evidence or {})
    if fact.measure_role != "note_detail" or not evidence.get("row_group_has_adjustments"):
        return False
    if not main_label or not note_label or main_label == note_label:
        return False
    return main_label in note_label and not note_label.startswith(main_label)


def target_label_matches(main, fact) -> bool:
    main_evidence = dict(main.evidence or {})
    note_evidence = dict(fact.evidence or {})
    main_label = accounting_label_key(identity_label(
        main_evidence.get("raw_label") or main.concept_id
    ))
    note_label = accounting_label_key(
        note_evidence.get("raw_label")
        or note_evidence.get("standard_label")
        or fact.concept_id
    )
    if _embedded_detail_in_adjustment_group(main_label, note_label, fact):
        return False
    if not main_label or not note_label:
        return False
    if main_label == note_label:
        return True
    if main_label not in note_label:
        return False
    if any(
        marker in note_label and marker not in main_label
        for marker in TARGET_MOVEMENT_MARKERS
    ):
        return False
    return bool(re.search(
        r"(?:20\d{2}年12月31日|期末|年末|余额|餘額|合计|合計|"
        r"总计|總計|净额|淨額|账面价值|賬面價值)",
        note_label,
    ))


def target_score(main, fact) -> int:
    evidence = dict(fact.evidence or {})
    main_label = accounting_label_key(identity_label(
        (main.evidence or {}).get("raw_label") or main.concept_id
    ))
    table_title = _compact(evidence.get("table_title") or "").casefold()
    normalized_table_title = _normalized_identity_title(table_title)
    raw_note_label = _compact(
        evidence.get("raw_label")
        or evidence.get("standard_label")
        or fact.concept_id
    ).casefold()
    note_label = accounting_label_key(
        evidence.get("raw_label")
        or evidence.get("standard_label")
        or fact.concept_id
    )
    if _embedded_detail_in_adjustment_group(main_label, note_label, fact):
        return 0
    column_text = _compact(" ".join(
        str(value or "") for value in evidence.get("column_headers") or []
    )).casefold()
    column_header_bonus = _column_header_bonus(
        str((main.evidence or {}).get("raw_label") or main.concept_id or ""),
        evidence.get("column_headers") or [],
    )
    score = 0
    if fact.measure_role == "note_total":
        score += 60
    if str(evidence.get("role_basis") or "") == "single_row_note_table":
        score += 80
    if fact.concept_id == main.concept_id:
        score += 50
    if note_label == main_label:
        score += 180
    elif main_label and main_label in note_label:
        score += 130
    elif (
        note_label
        and note_label in main_label
        and main_label.startswith(note_label)
    ):
        score += 100
    elif target_label_matches(main, fact):
        score += 50
    title_exact = bool(
        main_label and normalized_table_title
        and main_label == accounting_label_key(normalized_table_title)
    )
    title_contains = bool(
        main_label and normalized_table_title
        and main_label in accounting_label_key(normalized_table_title)
    )
    if title_exact:
        score += 100
    elif title_contains:
        score += 40
    if title_exact and fact.measure_role == "note_total":
        score += 150
    if raw_note_label in TERMINAL_LABELS:
        score += 20
    elif raw_note_label == "公允价值":
        score += 5
    is_nested_or_continuation = bool(
        str(evidence.get("note_subtitle") or "").strip()
        or evidence.get("table_continuation")
        or table_title.casefold().endswith(("(续)", "（续）", "continued"))
    )
    score += -50 if is_nested_or_continuation else 20
    score += column_header_bonus
    if re.search(
        r"净额|淨額|净值|淨值|账面价值|賬面價值|账面净值|賬面淨值|"
        r"净敞口|淨敞口|摊余成本|攤餘成本|amortizedcost|"
        r"carryingamount|netbook|netamount|netcarrying|netvalue",
        column_text,
    ):
        score += 30
    if re.search(
        r"账面余额|賬面餘額|原值|历史成本|初始成本|成本模式|"
        r"坏账准备|壞賬準備|减值准备|減值準備|跌价准备|跌價準備|"
        r"比例|占比|%|percent|gross|公允价值|公允價值|fairvalue",
        column_text,
    ):
        score -= 20
    if any(
        accounting_label_key(marker) in note_label
        and accounting_label_key(marker) not in main_label
        for marker in TARGET_MOVEMENT_MARKERS
    ):
        score -= 100
    if getattr(main.period, "kind", "") == "as_of":
        context_text = _compact(
            f"{evidence.get('parent_label') or ''}"
            f"{evidence.get('raw_label') or ''}"
        ).casefold()
        row_text = _compact(evidence.get("raw_label")).casefold()
        parent_text = _compact(evidence.get("parent_label")).casefold()
        period_end = bool(re.search(
            r"12月31日|31december|年末|期末|年末餘額|期末餘額|endofyear|yearend|"
            r"closing|ending",
            context_text,
        ))
        is_net = bool(
            re.search(
                r"列示净额|列示淨額|净额|淨額|账面价值|賬面價值|"
                r"账面净值|賬面淨值|"
            r"carryingamount|netbook|netamount|netcarrying",
            context_text,
        ) or re.search(
            r"^(?:net|netdeferred|netbook|netamount|netcarrying|"
            r"carryingamount)",
            row_text,
        ) or re.search(
            r"^(?:net|netbook|carryingamount)",
            parent_text,
        ))
        if is_net and period_end:
            score += 220
        elif is_net:
            score += 200
        elif period_end:
            score += 80
        elif re.search(
            r"1月1日|1january|年初|期初|opening|beginning|累计折旧",
            context_text,
        ):
            score -= 50
    return score


def link_main_facts(note_facts, main_facts) -> int:
    context_index = defaultdict(list)
    for note_fact in note_facts:
        evidence = dict(note_fact.evidence or {})
        parent_reference, child_reference = parse_reference(
            evidence.get("note_reference")
        )
        child_reference = child_reference or str(
            evidence.get("note_child_reference") or ""
        )
        key = (
            parent_reference,
            child_reference,
            str(note_fact.scope or "unknown"),
            _period_key(note_fact),
            str(note_fact.currency or ""),
            str(note_fact.unit or ""),
        )
        context_index[key].append(note_fact)

    linked = 0
    linked_main_ids: set[str] = set()
    for main in main_facts:
        statement = str(main.evidence.get("statement_type") or "")
        note_reference = str(main.evidence.get("note_reference") or "")
        if (
            statement not in {
                "资产负债表", "利润表", "现金流量表", "收入表", "全面收入表",
                "股东权益变动表", "所有者权益变动表",
            }
            or not note_reference
            or main.id in linked_main_ids
        ):
            continue
        parent_reference, child_reference = parse_reference(note_reference)
        child_reference = child_reference or str(
            main.evidence.get("note_child_reference") or ""
        )
        key = (
            parent_reference,
            child_reference,
            str(main.scope or "unknown"),
            _period_key(main),
            str(main.currency or ""),
            str(main.unit or ""),
        )
        scored = [
            (target_score(main, candidate), candidate)
            for candidate in context_index.get(key, [])
        ]
        scored = [(score, candidate) for score, candidate in scored if score > 0]
        if not scored:
            continue
        best_score = max(score for score, _ in scored)
        best = [candidate for score, candidate in scored if score == best_score]
        if len(best) != 1:
            continue
        target = best[0]
        multiplier = Decimal("1")
        if main.value * target.value < 0:
            multiplier = Decimal("-1")
        links = list(target.evidence.get("note_links") or [])
        links.append({
            "main_fact_id": main.id,
            "source_multiplier": str(multiplier),
            "presentation_rule": "generic_opposite_sign" if multiplier != 1 else "",
            "target_selection": "semantic_path_label_role",
            "target_score": best_score,
        })
        target.evidence["note_links"] = links
        target.evidence["target_role"] = "main_note_total_candidate"
        linked_main_ids.add(main.id)
        linked += 1
    return linked


__all__ = [
    "TARGET_MOVEMENT_MARKERS",
    "TERMINAL_LABELS",
    "link_main_facts",
    "target_label_matches",
    "target_score",
]
