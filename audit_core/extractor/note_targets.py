"""Select main-note target facts without value proximity."""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

from audit_core.note_refs import parse_reference


TARGET_MOVEMENT_MARKERS = (
    "期初", "年初", "本年增加", "本年减少", "本期增加", "本期减少",
    "变动额", "摊销", "转回", "支付", "收到", "转出", "转入",
)
TERMINAL_LABELS = {
    "净额", "账面价值", "账面净值", "期末余额", "年末余额",
    "合计", "小计", "本期合计", "本年合计",
}


def _compact(value) -> str:
    return re.sub(r"[\s\u1160\uffa0\ufff0\u200b]+", "", str(value or ""))


def _period_key(fact) -> tuple[str, str, str, str, str]:
    period = fact.period
    return (
        str(period.kind or ""),
        str(period.as_of or ""),
        str(period.start_date or ""),
        str(period.end_date or ""),
        str(period.restatement or ""),
    )


def target_label_matches(main, fact) -> bool:
    main_evidence = dict(main.evidence or {})
    note_evidence = dict(fact.evidence or {})
    main_label = _compact(main_evidence.get("raw_label") or main.concept_id)
    note_label = _compact(
        note_evidence.get("raw_label")
        or note_evidence.get("standard_label")
        or fact.concept_id
    )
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
        r"(?:20\d{2}年12月31日|期末|年末|余额|合计|总计|净额|账面价值)",
        note_label,
    ))


def target_score(main, fact) -> int:
    evidence = dict(fact.evidence or {})
    main_label = _compact((main.evidence or {}).get("raw_label") or main.concept_id)
    table_title = _compact(evidence.get("table_title") or "")
    note_label = _compact(
        evidence.get("raw_label")
        or evidence.get("standard_label")
        or fact.concept_id
    )
    score = 0
    if fact.measure_role == "note_total":
        score += 100
    if str(evidence.get("role_basis") or "") == "single_row_note_table":
        score += 90
    if fact.concept_id == main.concept_id:
        score += 60
    if target_label_matches(main, fact):
        score += 50
    if main_label and table_title and main_label == table_title:
        score += 30
    if note_label == main_label:
        score += 20
    if note_label in TERMINAL_LABELS:
        score += 40
    elif note_label == "公允价值":
        score += 10
    if any(
        marker in note_label and marker not in main_label
        for marker in TARGET_MOVEMENT_MARKERS
    ):
        score -= 100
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
