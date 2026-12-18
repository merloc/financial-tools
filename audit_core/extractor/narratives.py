"""Extract target-linked amounts disclosed only in note prose."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from typing import Any

from audit_core.extraction.amounts import narrative_amounts
from audit_core.facts import AmountFact, MAIN_STATEMENTS, Period, SINGLE_ENTITY_SCOPE
from audit_core.note_refs import (
    accounting_label_key,
    combine_reference,
    parse_reference,
)

from .headers import normalize_text


_SENTENCE_END = re.compile(r"[。！？!?；;]$")
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;])\s*")
_PAGE_NOISE = re.compile(
    r"^(?:\d{1,4}|第?\d{1,4}页?|page\d{1,4}|"
    r".*(?:有限公司|股份有限公司).*(?:年度报告|年報))$",
    re.IGNORECASE,
)
_TABLE_LIKE_NUMBERS = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NARRATIVE_CUES = re.compile(
    r"账面|賬面|余额|餘額|金额|金額|价值|價值|净值|淨值|净额|淨額|"
    r"合计|合計|为|為|是|达|達|占|共计|合計|"
    r"carrying|book value|amount|balance|total|was|were|is|are|"
    r"amounted|reached|represented",
    re.IGNORECASE,
)
_NARRATIVE_PREDICATE = re.compile(
    r"账面|賬面|余额|餘額|金额|金額|价值|價值|"
    r"为|為|是|达|達|占|共计|合計|"
    r"carrying|amount|balance|value|was|were|is|are|"
    r"amounted|reached|represented",
    re.IGNORECASE,
)
_DATE_ONLY = re.compile(
    r"^(?:截至|于|於)?[（(]?(?:19|20)\d{2}年"
    r"(?:\d{1,2}月\d{1,2}日)?[）)]?[，,]?$"
)
_GROUP_TERMS = re.compile(r"本集团|本集團|the\s+group", re.IGNORECASE)
_COMPANY_TERMS = re.compile(
    r"本公司|母公司|the\s+company|parent\s+company",
    re.IGNORECASE,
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

_CN_FLOW = re.compile(
    r"(?:截至\s*)?((?:19|20)\d{2})\s*年\s*12\s*月\s*31\s*日\s*止年度"
)
_CN_YEAR = re.compile(r"((?:19|20)\d{2})\s*年度")
_CN_DATE = re.compile(
    r"((?:19|20)\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)
_EN_FLOW = re.compile(
    r"(?:for\s+the\s+)?year\s+ended\s+(\d{1,2})\s+"
    r"([A-Za-z]{3,9})\s*,?\s*((?:19|20)\d{2})",
    re.IGNORECASE,
)
_EN_DATE = re.compile(
    r"(\d{1,2})\s+([A-Za-z]{3,9})\s*,?\s*((?:19|20)\d{2})",
    re.IGNORECASE,
)


def _page_number(page: Any) -> int | None:
    value = getattr(page, "page_number", None)
    return int(value) if value is not None else None


def _head_path(head: Any) -> str:
    identity = getattr(head, "identity", None)
    sequence = str(
        getattr(identity, "sequence_reference", "") or ""
    ).strip()
    if sequence and re.match(r"^\d", sequence):
        return sequence
    reference = str(getattr(head, "reference", "") or "").strip()
    child = str(getattr(head, "child_reference", "") or "").strip()
    if reference and child:
        if child.startswith("("):
            return f"{reference}{child}"
        return combine_reference(reference, child)
    return reference


def _main_note_path(fact: AmountFact) -> str:
    evidence = dict(fact.evidence or {})
    parent, child = parse_reference(evidence.get("note_reference"))
    if not parent:
        return ""
    if child:
        return combine_reference(parent, child)
    evidence_child = str(evidence.get("note_child_reference") or "").strip()
    if not evidence_child:
        return parent
    if evidence_child.startswith("("):
        return f"{parent}{evidence_child}"
    return combine_reference(parent, evidence_child)


def _valid_date(year, month, day):
    try:
        parsed = date(int(year), int(month), int(day))
    except (TypeError, ValueError):
        return ""
    return parsed.isoformat()


def _month_number(value):
    return _MONTHS.get(str(value or "").casefold())


def _narrative_periods(text, alert_kind="unknown"):
    normalized = unicodedata.normalize("NFKC", str(text or ""))
    found: list[tuple[int, int, Period]] = []

    def add(start, end, period):
        if not period:
            return
        if any(not (end <= old_start or start >= old_end) for old_start, old_end, _ in found):
            return
        found.append((start, end, period))

    for match in _CN_FLOW.finditer(normalized):
        year = match.group(1)
        add(match.start(), match.end(), Period(
            "flow",
            start_date=f"{year}-01-01",
            end_date=f"{year}-12-31",
        ))
    for match in _EN_FLOW.finditer(normalized):
        month = _month_number(match.group(2))
        day = int(match.group(1))
        year = int(match.group(3))
        if month == 12 and day == 31:
            add(match.start(), match.end(), Period(
                "flow",
                start_date=f"{year:04d}-01-01",
                end_date=f"{year:04d}-12-31",
            ))
    for match in _CN_YEAR.finditer(normalized):
        year = match.group(1)
        add(match.start(), match.end(), Period(
            "flow",
            start_date=f"{year}-01-01",
            end_date=f"{year}-12-31",
        ))
    for match in _CN_DATE.finditer(normalized):
        value = _valid_date(match.group(1), match.group(2), match.group(3))
        if value:
            add(match.start(), match.end(), Period("as_of", as_of=value))
    for match in _EN_DATE.finditer(normalized):
        month = _month_number(match.group(2))
        value = _valid_date(match.group(3), month, match.group(1)) if month else ""
        if value:
            add(match.start(), match.end(), Period("as_of", as_of=value))
    periods = []
    for _start, _end, period in sorted(found, key=lambda item: (item[0], item[1])):
        if period not in periods:
            periods.append(period)
    return periods


def _sentence_ends(text):
    return bool(_SENTENCE_END.search(str(text or "").strip()))


def _looks_like_table_line(text):
    compact = normalize_text(text)
    if not compact:
        return True
    if _sentence_ends(text):
        return False
    if _DATE_ONLY.fullmatch(compact):
        return False
    if _NARRATIVE_CUES.search(text):
        return False
    numbers = _TABLE_LIKE_NUMBERS.findall(text)
    return bool(numbers) and len(compact) <= 100


def _candidate_sentences(head: Any) -> list[str]:
    raw_lines = [
        str(getattr(line, "text", "") or "").strip()
        for line in (getattr(head, "lines", []) or [])[1:]
    ]
    lines = [
        line for line in raw_lines
        if line and not _PAGE_NOISE.fullmatch(normalize_text(line))
    ]
    candidates = []
    for index, line in enumerate(lines):
        if not narrative_amounts(line):
            continue
        start = index
        while (
            start > 0
            and index - start < 3
            and not _sentence_ends(lines[start - 1])
            and not _looks_like_table_line(lines[start - 1])
        ):
            start -= 1
        end = index
        while (
            end + 1 < len(lines)
            and end - index < 3
            and not _sentence_ends(lines[end])
            and not _looks_like_table_line(lines[end + 1])
        ):
            end += 1
        block = " ".join(lines[start:end + 1]).strip()
        for sentence in _SENTENCE_SPLIT.split(block):
            sentence = sentence.strip()
            if sentence and narrative_amounts(sentence):
                candidates.append(sentence)
    return list(dict.fromkeys(candidates))


def _main_targets(main_facts):
    index = defaultdict(lambda: defaultdict(list))
    for fact in main_facts:
        evidence = dict(fact.evidence or {})
        if str(evidence.get("statement_type") or "") not in MAIN_STATEMENTS:
            continue
        path = _main_note_path(fact)
        if not path:
            continue
        raw_label = str(evidence.get("raw_label") or fact.concept_id or "")
        key = accounting_label_key(raw_label)
        if key:
            index[path][key].append((raw_label, fact))
    return index


def _scope_for_sentence(sentence, head_scope, target_facts):
    group = bool(_GROUP_TERMS.search(sentence))
    company = bool(_COMPANY_TERMS.search(sentence))
    if group and not company:
        return "合并"
    if company and not group:
        return "母公司"
    if not group and not company:
        scopes = {
            str(fact.scope or "unknown")
            for fact in target_facts
            if str(fact.scope or "unknown") in {
                "合并", "母公司", SINGLE_ENTITY_SCOPE,
            }
        }
        if len(scopes) == 1:
            return next(iter(scopes))
    if str(head_scope or "unknown") in {
        "合并", "母公司", "公司", SINGLE_ENTITY_SCOPE,
    }:
        return str(head_scope)
    return "unknown"


def _subject_prefix(sentence, amount, fallback):
    prefix = sentence[:int(amount["start"])]
    if re.search(r"[,，]", prefix):
        clauses = re.split(r"[,，]", prefix)
        if any(_narrative_periods(clause) for clause in clauses[:-1]):
            prefix = clauses[-1]
    prefix = re.sub(
        r"^\s*(?:本集团|本集團|本公司|本行|公司|"
        r"the\s+group|the\s+company)\s*",
        "",
        prefix,
        flags=re.IGNORECASE,
    )
    prefix = re.sub(
        r"\s*(?:为|為|是|达|達|共计|合計|"
        r"was|were|is|are|amounted\s+to|totall?ed|reached|of)\s*$",
        "",
        prefix,
        flags=re.IGNORECASE,
    )
    prefix = prefix.strip(" :：,，;；-—_")
    return prefix or str(fallback or "")


def _role_for_narrative(subject, sentence):
    context = f"{subject} {sentence}"
    if re.search(
        r"账面价值|賬面價值|账面余额|賬面餘額|净值|淨值|净额|淨額|"
        r"合计|合計|余额|餘額|金额|金額|"
        r"carrying\s+amount|book\s+value|balance|net\s+amount|total",
        context,
        re.IGNORECASE,
    ):
        return "note_total"
    return "note_detail"


def _concept(terminology, label):
    if terminology is None or not label:
        return "", "", "", ""
    try:
        matches = terminology.match(label)
    except (AttributeError, TypeError, ValueError):
        return "", "", "", ""
    if len(matches) != 1:
        return "", "", "", ""
    winner = matches[0]
    score = float(winner.get("match_score") or 0)
    if winner.get("requires_review") or score < 0.94:
        return "", "", "", ""
    return (
        str(winner.get("id") or ""),
        str(winner.get("standard_name") or ""),
        str(winner.get("match_basis") or "terminology"),
        "canonical",
    )


def _unique_fact_dimension(facts, name):
    values = {
        str(getattr(fact, name) or "").strip()
        for fact in facts
        if str(getattr(fact, name) or "").strip()
    }
    return next(iter(values)) if len(values) == 1 else ""


def extract_narrative_note_facts(
    heads,
    pages_by_number,
    main_facts,
    terminology=None,
    *,
    entity="unknown",
    document_sha256="",
    default_currency="",
    default_unit="",
):
    """Return target-linked AmountFacts from unambiguous note prose."""

    target_index = _main_targets(list(main_facts))
    facts = []
    skipped = Counter()
    candidate_count = 0
    for head in heads:
        path = _head_path(head)
        targets_by_key = target_index.get(path) or {}
        if not path or not targets_by_key:
            continue
        page = pages_by_number.get(getattr(head, "page", None))
        if page is None:
            continue
        parent, child = parse_reference(path)
        if not parent:
            continue
        note_reference = parent
        child_reference = child
        for sentence in _candidate_sentences(head):
            candidate_count += 1
            if not _NARRATIVE_PREDICATE.search(sentence):
                skipped["predicate_missing"] += 1
                continue
            amounts = narrative_amounts(sentence)
            unique_amounts = {
                (item["value"], item["currency"], item["unit"])
                for item in amounts
            }
            if len(unique_amounts) != 1:
                skipped["multiple_amounts"] += 1
                continue
            amount = amounts[0]
            periods = _narrative_periods(sentence)
            if not periods:
                skipped["period_missing_or_ambiguous"] += 1
                continue
            if len(periods) != 1:
                skipped["multiple_periods"] += 1
                continue
            sentence_key = accounting_label_key(sentence)
            matched_keys = [
                key for key in targets_by_key
                if key and key in sentence_key
            ]
            if len(matched_keys) != 1:
                skipped[
                    "target_subject_missing" if not matched_keys
                    else "multiple_target_subjects"
                ] += 1
                continue
            target_key = matched_keys[0]
            target_rows = targets_by_key[target_key]
            target_facts = [fact for _raw, fact in target_rows]
            target_raw = target_rows[0][0]
            scope = _scope_for_sentence(
                sentence,
                getattr(head, "scope", "unknown"),
                target_facts,
            )
            currency = (
                amount["currency"]
                or _unique_fact_dimension(target_facts, "currency")
                or default_currency
            )
            unit = (
                amount["unit"]
                or _unique_fact_dimension(target_facts, "unit")
                or default_unit
            )
            if scope not in {
                "合并", "母公司", "公司", SINGLE_ENTITY_SCOPE,
            } or not currency or not unit:
                skipped["scope_or_unit_unresolved"] += 1
                continue
            subject = _subject_prefix(sentence, amount, getattr(head, "title", ""))
            subject_key = accounting_label_key(subject)
            if target_key not in subject_key:
                subject = f"{target_raw} {subject}".strip()
            role = _role_for_narrative(subject, sentence)
            concept_id, concept_name, concept_basis, concept_kind = _concept(
                terminology, subject,
            )
            if not concept_id:
                concept_id, concept_name, concept_basis, concept_kind = _concept(
                    terminology, getattr(head, "title", ""),
                )
            if not concept_id:
                concept_id = f"note_narrative:{normalize_text(subject)}"
                concept_name = subject
                concept_basis = "narrative_label"
                concept_kind = "contextual_role"
            period = periods[0]
            identity = getattr(head, "identity", None)
            identity_payload = identity.to_dict() if identity is not None else {}
            sentence_identity = hashlib.sha256(
                (
                    f"{document_sha256}|{path}|{getattr(head, 'page', '')}|"
                    f"{getattr(head, 'start', '')}|{normalize_text(sentence)}|"
                    f"{amount['value']}|{unit}"
                ).encode("utf-8")
            ).hexdigest()[:16]
            table_identity = hashlib.sha256(
                (
                    f"{document_sha256}|{path}|{getattr(head, 'page', '')}|"
                    f"{getattr(head, 'start', '')}|narrative"
                ).encode("utf-8")
            ).hexdigest()[:16]
            table_id = f"NARR-{table_identity}"
            period_year = (
                period.end_date[:4]
                if period.kind == "flow" and period.end_date
                else period.as_of[:4] if period.as_of else ""
            )
            fact = AmountFact(
                id=f"NFACT-NARR-{sentence_identity}",
                document_sha256=document_sha256,
                raw_amount=amount["number"],
                value=amount["value"],
                page=getattr(head, "page", None),
                location=(
                    f"note-narrative:{path}:"
                    f"{getattr(head, 'page', None)}:{getattr(head, 'start', 0)}"
                ),
                entity=entity or "unknown",
                scope=scope,
                concept_id=concept_id,
                period=period,
                measure_role=role,
                currency=currency,
                unit=unit,
                source_type="CITED_NOTE",
                source_path=(table_id, "narrative", sentence_identity),
                method=f"{getattr(head, 'source_method', '') or ''}+narrative",
                confidence=round(min(
                    0.95,
                    max(0.8, float(getattr(head, "source_confidence", 0.85) or 0.85)),
                ), 3),
                evidence={
                    "raw_label": subject,
                    "standard_label": concept_name or subject,
                    "statement_type": "附注",
                    "table_id": table_id,
                    "table_title": str(getattr(head, "title", "") or ""),
                    "note_title": str(getattr(head, "title", "") or ""),
                    "primary_note_title": str(
                        getattr(head, "parent_title", "")
                        or getattr(head, "title", "")
                        or ""
                    ),
                    "note_subtitle": "",
                    "note_heading_level": 1,
                    "table_continuation": bool(getattr(head, "continuation", False)),
                    "context_path": [],
                    "row_index": None,
                    "column_index": None,
                    "column_headers": [],
                    "column_role": "narrative",
                    "period": {
                        "year": period_year,
                        "kind": period.kind,
                        "restatement": period.restatement,
                    },
                    "period_basis": "narrative_explicit_period",
                    "restatement": period.restatement,
                    "note_reference": note_reference,
                    "note_sequence_reference": path,
                    "table_note_reference": "",
                    "row_note_reference": path,
                    "note_reference_source": "note_heading",
                    "note_reference_confidence": "explicit",
                    "note_physical_reference": str(
                        getattr(head, "physical_reference", "") or ""
                    ),
                    "note_identity": identity_payload,
                    "note_identity_status": identity_payload.get("status", ""),
                    "note_identity_basis": identity_payload.get("basis", ""),
                    "note_child_reference": child_reference,
                    "source_text": sentence,
                    "page_method": str(getattr(head, "source_method", "") or ""),
                    "concept_match_basis": concept_basis,
                    "concept_kind": concept_kind,
                    "binding_kind": "narrative_only",
                    "binding_status": "narrative_bound",
                    "row_role": "narrative",
                    "role_basis": "narrative_measure_wording",
                    "row_level": None,
                    "parent_row": None,
                    "parent_label": "",
                    "row_group_type": "narrative",
                    "row_group_has_adjustments": False,
                    "label_source": "narrative_text",
                    "amount_source": "narrative_text",
                    "fact_channel": "narrative",
                    "narrative_unit_explicit": True,
                    "narrative_period_explicit": True,
                },
            )
            facts.append(fact)
    unique_facts = list({
        fact.id: fact for fact in facts
    }.values())
    diagnostics = {
        "narrative_candidate_sentence_count": candidate_count,
        "narrative_fact_count": len(unique_facts),
        "narrative_skipped_reason_counts": dict(skipped),
        "narrative_boundary": (
            "UNIQUE EXPLICIT UNIT, PERIOD, SCOPE AND TARGET SUBJECT ONLY"
        ),
    }
    return unique_facts, diagnostics


__all__ = [
    "extract_narrative_note_facts",
]
