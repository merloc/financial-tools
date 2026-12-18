"""Resolve main-statement note paths, targets and gap classifications."""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from audit_core.contracts.table_relations import TableFamily
from audit_core.facts import AmountFact, SHARED_SCOPE
from audit_core.note_refs import (
    accounting_label_key,
    combine_reference,
    format_reference_path,
    identity_label,
    parse_reference,
    parse_reference_path,
)

from .fact_book import normalize_raw_label, period_key
from .gap_taxonomy import (
    GapTaxonomyPolicy,
    MULTIPLE_TARGETS,
    NOT_VERIFIABLE_AMOUNT_ONLY,
    NOTE_CELL_BINDING_INCOMPLETE,
    NOTE_HEADING_MISSING,
    NOTE_PERIOD_NOT_PROVIDED,
    NOTE_TABLE_NOT_FOUND,
    SOURCE_NOT_DISCLOSED,
    TARGET_FACT_NOT_FOUND,
    TARGET_NOT_FOUND,
    TITLE_MISMATCH,
    binding_diagnosis,
    target_fact_diagnosis,
)
from .note_pending_index import heading_exists, pending_note_details
from .note_reference_index import (
    build_note_total_index,
    has_specific_note_title,
    main_label_matches_title,
    note_evidence_path,
    note_specific_titles,
    normalized_title,
    reference_parts,
)
from .note_relation_models import (
    NoteComparisonResult,
    NoteGapResult,
    NoteReferenceResolution,
    NoteTargetEvidence,
    NoteTargetSelection,
    NoteTargetValidation,
)
from .note_relation_rows import build_check_row, build_usage_row
from .table_relation_common import (
    DEFAULT_TOLERANCE,
    compact as _compact,
    fact_evidence as _evidence,
)


_GENERIC_NOTE_LABELS = {
    "合计", "合計", "小计", "小計", "总计", "總計", "总额", "總額",
    "total", "subtotal", "sub-total", "net", "净额", "淨額",
}
_STOP_WORDS = {
    "a", "an", "and", "as", "at", "by", "for", "from", "in", "of",
    "on", "or", "the", "to", "with",
}


def _column_semantic_key(evidence: dict[str, Any]) -> str:
    text = _compact(" ".join(
        str(value or "") for value in evidence.get("column_headers") or []
    )).casefold()
    if re.search(
        r"净额|淨額|净值|淨值|账面价值|賬面價值|账面净值|賬面淨值|"
        r"净敞口|淨敞口|摊余成本|攤餘成本|amortizedcost|"
        r"carryingamount|netbook|netamount|netcarrying|netvalue",
        text,
    ):
        return "net"
    if re.search(
        r"坏账准备|壞賬準備|减值准备|減值準備|跌价准备|跌價準備|"
        r"准备|準備|provision|allowance",
        text,
    ):
        return "provision"
    if re.search(
        r"账面余额|賬面餘額|原值|历史成本|初始成本|成本模式|"
        r"gross|公允价值|公允價值|fairvalue",
        text,
    ):
        return "gross_or_fair_value"
    return "default"


def _target_signature(fact: AmountFact) -> tuple[str, ...]:
    """Return the complete non-value identity of one note target."""

    evidence = _evidence(fact)
    parent_row = evidence.get("parent_row")
    row_group = str(evidence.get("row_group_type") or "")
    if not row_group and evidence.get("row_group_has_adjustments"):
        row_group = "adjustment"
    row_level = evidence.get("row_level")
    return (
        accounting_label_key(_accounting_identity(fact)),
        str(fact.measure_role or ""),
        period_key(fact.period),
        str(fact.scope or "unknown"),
        str(fact.currency or ""),
        str(fact.unit or ""),
        note_evidence_path(evidence),
        _compact(evidence.get("parent_label")).casefold(),
        str(parent_row) if parent_row is not None else "",
        str(
            evidence.get("note_subtitle")
            or evidence.get("subtable_title")
            or ""
        ).strip().casefold(),
        row_group,
        str(evidence.get("row_role") or ""),
        str(evidence.get("column_role") or ""),
        _column_semantic_key(evidence),
        str(row_level) if row_level is not None else "",
    )


def _semantic_tokens(value: Any) -> set[str]:
    text = re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold())
    return {
        token for token in text.split()
        if len(token) >= 2 and token not in _STOP_WORDS
    }


def _column_header_bonus(main_label: str, headers: Iterable[Any]) -> int:
    main_tokens = _semantic_tokens(main_label)
    if len(main_tokens) < 2:
        return 0
    best = 0
    for header in headers:
        header_tokens = _semantic_tokens(header)
        if len(header_tokens) < 2:
            continue
        overlap = len(main_tokens & header_tokens) / len(header_tokens)
        if overlap >= 0.6:
            best = max(best, round(overlap * 6))
    return best


def _adjustment_group_mismatch(main: AmountFact, note: AmountFact) -> bool:
    evidence = _evidence(note)
    if note.measure_role != "note_detail" or not evidence.get("row_group_has_adjustments"):
        return False
    main_compact = accounting_label_key(_accounting_identity(main))
    note_compact = accounting_label_key(_accounting_identity(note))
    return bool(
        main_compact
        and note_compact
        and main_compact != note_compact
        and main_compact in note_compact
        and not note_compact.startswith(main_compact)
    )


def resolve_note_reference(
    main: AmountFact,
    references: dict[str, set[str]],
    family_titles: dict[str, set[str]],
) -> NoteReferenceResolution:
    evidence = _evidence(main)
    note_reference = str(evidence.get("note_reference") or "").strip()
    parent_reference, full_reference = reference_parts(note_reference)
    _, parsed_segments = parse_reference_path(note_reference)
    parsed_child = format_reference_path("", parsed_segments)
    evidence_child = str(evidence.get("note_child_reference") or "").strip()
    child_reference = (
        parsed_child
        if "(" in parsed_child
        else (evidence_child or parsed_child)
    )
    if parent_reference and child_reference:
        full_reference = combine_reference(parent_reference, child_reference)
    if child_reference:
        referenced_families = set(references.get(full_reference, set()))
        if not referenced_families:
            prefix = f"{full_reference}("
            for reference, family_ids in references.items():
                if reference.startswith(prefix):
                    referenced_families.update(family_ids)
    else:
        referenced_families = set(references.get(parent_reference, set()))

    note_family = ""
    note_family_ids: list[str] = []
    status = "missing"
    basis = ""
    if len(referenced_families) == 1:
        note_family = next(iter(referenced_families))
        note_family_ids = [note_family]
        status = "resolved"
        basis = "note_path_unique" if child_reference else "parent_number_unique"
    elif len(referenced_families) > 1:
        title_matches = [
            family_id for family_id in referenced_families
            if any(
                main_label_matches_title(main, title)
                for title in family_titles.get(family_id, set())
            )
        ]
        if len(title_matches) == 1:
            note_family = title_matches[0]
            note_family_ids = [note_family]
            status = "resolved"
            basis = (
                "note_path_and_title"
                if child_reference else "parent_number_and_title"
            )
        else:
            note_family_ids = sorted(referenced_families)
            status = "ambiguous"
            basis = (
                "note_path_multiple"
                if child_reference else "parent_number_multiple"
            )
    return NoteReferenceResolution(
        parent_reference=parent_reference,
        full_reference=full_reference,
        child_reference=child_reference,
        note_family=note_family,
        note_family_ids=tuple(note_family_ids),
        status=status,
        basis=basis,
    )

def _raw_label(fact: AmountFact) -> str:
    return normalize_raw_label(_evidence(fact).get("raw_label"))


def _accounting_identity(fact: AmountFact) -> str:
    return identity_label(
        _evidence(fact).get("raw_label")
        or _evidence(fact).get("standard_label")
        or fact.concept_id
    )


def _label_relation(main_label: str, note_label: str) -> str:
    left_raw = _compact(identity_label(main_label)).casefold()
    right_raw = _compact(identity_label(note_label)).casefold()
    if not left_raw or not right_raw:
        return ""
    if left_raw in _GENERIC_NOTE_LABELS or right_raw in _GENERIC_NOTE_LABELS:
        return ""
    left = accounting_label_key(main_label)
    right = accounting_label_key(note_label)
    if not left or not right:
        return ""
    if left == right:
        return "exact"
    if len(left) >= 4 and left in right:
        return "contains"
    if (
        len(right) >= 4
        and right in left
        and left.startswith(right)
    ):
        return "contains"
    return ""


def _title_identity_basis(
    main: AmountFact,
    specific_titles: tuple[str, ...],
) -> str:
    main_label = accounting_label_key(_accounting_identity(main))
    if not main_label:
        return ""
    exact = any(
        main_label_matches_title(main, title)
        for title in specific_titles
    )
    if exact:
        return "title_exact"
    if len(main_label) >= 4:
        for title in specific_titles:
            normalized = accounting_label_key(normalized_title(title))
            components = {
                accounting_label_key(part)
                for part in re.split(r"及|和|与|、|/", normalized_title(title))
                if part.strip()
            }
            if main_label in components:
                return "title_contains"
            if (
                normalized
                and main_label in normalized
                and len(normalized) - len(main_label) <= 4
            ):
                return "title_contains"
    return ""


def _candidate_score(
    main: AmountFact,
    note: AmountFact,
    validation: NoteTargetValidation,
) -> tuple[int, int, int]:
    evidence = _evidence(note)
    relation = _label_relation(
        _accounting_identity(main),
        _accounting_identity(note),
    )
    label_score = {"exact": 6, "contains": 4}.get(relation, 0)
    title_score = {
        "title_exact": 3,
        "title_contains": 2,
    }.get(validation.identity_basis, 0)
    main_concept = str(main.concept_id or "")
    note_concept = str(note.concept_id or "")
    concept_score = (
        2
        if main_concept
        and main_concept == note_concept
        and not main_concept.startswith(("note_raw:", "note-context-"))
        else 0
    )
    concept_basis = str(evidence.get("concept_match_basis") or "")
    if concept_score and concept_basis and concept_basis != "note_title":
        concept_score += 1
    role_score = {
        "note_total": 3,
        "note_subtotal": 2,
        "note_detail": 1,
    }.get(str(note.measure_role or ""), 0)
    column_bonus = 0
    column_text = _compact(" ".join(
        str(value or "") for value in evidence.get("column_headers") or []
    )).casefold()
    column_header_bonus = _column_header_bonus(
        str(_evidence(main).get("raw_label") or main.concept_id or ""),
        evidence.get("column_headers") or [],
    )
    if main.period.kind == "as_of":
        if re.search(
            r"净额|淨額|净值|淨值|账面价值|賬面價值|账面净值|賬面淨值|"
            r"净敞口|淨敞口|摊余成本|攤餘成本|amortizedcost|"
            r"carryingamount|netbook|netamount|netcarrying|netvalue",
            column_text,
        ):
            column_bonus += 2
        if re.search(
            r"账面余额|賬面餘額|原值|历史成本|初始成本|成本模式|"
            r"坏账准备|壞賬準備|减值准备|減值準備|跌价准备|跌價準備|"
            r"比例|占比|%|percent|gross|fairvalue|公允价值|公允價值",
            column_text,
        ):
            column_bonus -= 2
    closing_score = 0
    if main.period.kind == "as_of":
        context_text = " ".join((
            _compact(evidence.get("parent_label")),
            _compact(evidence.get("raw_label")),
        )).casefold()
        row_text = _compact(evidence.get("raw_label")).casefold()
        parent_text = _compact(evidence.get("parent_label")).casefold()
        period_end = bool(re.search(
            r"12月31日|31december|年末|期末|年末餘額|期末餘額|"
            r"账面价值|賬面價值|账面净值|賬面淨值|"
            r"endofyear|yearend|closing|ending",
            context_text,
        ))
        if period_end:
            closing_score = 2
        is_net = bool(
            re.search(
                r"列示净额|列示淨額|净额|淨額|"
                r"账面价值|賬面價值|账面净值|賬面淨值|"
                r"carryingamount|netbook|netamount|netcarrying",
                context_text,
            )
            or re.search(
                r"^(?:net|netdeferred|netbook|netamount|netcarrying|"
                r"carryingamount)",
                row_text,
            )
            or re.search(
                r"^(?:net|netbook|carryingamount)",
                parent_text,
            )
        )
        if is_net:
            closing_score = 6 if period_end else 5
        elif re.search(
            r"1月1日|1january|年初|期初|opening|beginning|"
            r"累计折旧|accumulateddepreciation",
            context_text,
        ):
            closing_score = -2
    primary_score = (
        1 if int(evidence.get("note_heading_level") or 1) <= 1 else 0
    )
    table_title = _compact(evidence.get("table_title") or "").casefold()
    is_nested_or_continuation = bool(
        str(evidence.get("note_subtitle") or "").strip()
        or evidence.get("table_continuation")
        or table_title.endswith(("(续)", "（续）", "continued"))
    )
    primary_table_score = -3 if is_nested_or_continuation else 2
    total = (
        label_score + title_score + concept_score + role_score
        + closing_score + primary_score + column_bonus + primary_table_score
        + column_header_bonus
    )
    return (
        total,
        role_score,
        closing_score,
        column_bonus,
        primary_table_score,
        column_header_bonus,
        label_score,
        title_score,
        concept_score,
        primary_score,
    )


def _reference_values(main: AmountFact, note: AmountFact) -> tuple[str, str, str, str]:
    main_parent, main_parsed_child = parse_reference(
        _evidence(main).get("note_reference")
    )
    main_child = str(
        _evidence(main).get("note_child_reference") or main_parsed_child
    ).strip()
    note_parent, note_parsed_child = parse_reference(
        _evidence(note).get("note_reference")
    )
    note_child = str(
        _evidence(note).get("note_child_reference") or note_parsed_child
    ).strip()
    return main_parent, main_child, note_parent, note_child


def _reference_status(main_parent: str, main_child: str,
                     note_parent: str, note_child: str) -> str:
    if not main_parent or not note_parent:
        return "unknown"
    if main_parent != note_parent:
        return "conflict"
    if main_child and note_child != main_child:
        return "conflict"
    return "matched"


def _value_status(left: object, right: object) -> str:
    left_value = str(left or "").strip()
    right_value = str(right or "").strip()
    if not left_value or not right_value:
        return "unknown"
    if left_value == "unknown" or right_value == "unknown":
        return "unknown"
    return "matched" if left_value == right_value else "conflict"


_KNOWN_SCOPES = {"合并", "母公司", "公司", "单一主体"}


def _fact_scope_values(fact: AmountFact) -> set[str]:
    evidence = _evidence(fact)
    values = {
        str(value).strip()
        for value in evidence.get("applicable_scopes") or []
        if str(value).strip() in _KNOWN_SCOPES
    }
    scope = str(fact.scope or "unknown").strip()
    if scope == SHARED_SCOPE:
        values.update({"合并", "母公司"})
    elif scope in _KNOWN_SCOPES:
        values.add(scope)
    return values


def _scope_dimension(
    main: AmountFact,
    note: AmountFact,
) -> tuple[str, str, str]:
    left = _fact_scope_values(main)
    right = _fact_scope_values(note)
    left_text = "|".join(sorted(left))
    right_text = "|".join(sorted(right))
    if not left or not right:
        return "unknown", left_text, right_text
    return (
        "matched" if left & right else "conflict",
        left_text,
        right_text,
    )


def _period_status(main: AmountFact, note: AmountFact) -> str:
    left = main.period
    right = note.period
    if not left.kind or not right.kind:
        return "unknown"
    if left.kind == "unknown" or right.kind == "unknown":
        return "unknown"
    if left.kind != right.kind:
        return "conflict"
    fields = ("as_of",) if left.kind == "as_of" else ("start_date", "end_date")
    missing = False
    for name in fields:
        left_value = str(getattr(left, name) or "")
        right_value = str(getattr(right, name) or "")
        if left_value and right_value:
            if left_value != right_value:
                return "conflict"
        else:
            missing = True
    left_restatement = str(left.restatement or "unknown")
    right_restatement = str(right.restatement or "unknown")
    if (
        left_restatement != "unknown" and right_restatement != "unknown"
        and left_restatement != right_restatement
    ):
        return "conflict"
    return "unknown" if missing else "matched"


_NON_PERIOD_TARGET_DIMENSIONS = (
    "note_path", "scope", "currency", "unit", "measure_role",
)


def _bound_period_value(fact: AmountFact) -> tuple[str, ...]:
    period = fact.period
    if period.kind == "as_of" and period.as_of:
        return ("as_of", str(period.as_of))
    if period.kind == "flow" and period.end_date:
        return (
            "flow", str(period.start_date or ""), str(period.end_date),
        )
    return ()


def _known_period_conflict(main: AmountFact, note: AmountFact) -> bool:
    main_value = _bound_period_value(main)
    note_value = _bound_period_value(note)
    return bool(main_value and note_value and main_value != note_value)


def _dimension_statuses(validation: NoteTargetValidation) -> dict[str, str]:
    return {
        item.dimension: item.status for item in validation.evidence
    }


def _period_lane_missing(
    main: AmountFact,
    diagnostic_rows: list[tuple[AmountFact, NoteTargetValidation]],
) -> bool:
    """Return true only when every target candidate is an explicit
    other-period fact and no same-period or unknown-period candidate exists.

    Scope/currency/unit/role differences are never re-labelled as a period
    gap.  Identity conflicts are allowed because they do not create a period
    lane; same-period identity conflicts are caught before this helper.
    """
    if not diagnostic_rows:
        return False
    for fact, validation in diagnostic_rows:
        if not _known_period_conflict(main, fact):
            return False
        statuses = _dimension_statuses(validation)
        if any(
            statuses.get(dimension) != "matched"
            for dimension in _NON_PERIOD_TARGET_DIMENSIONS
        ):
            return False
    return True


def _scope_lane_missing(
    main: AmountFact,
    diagnostic_rows: list[tuple[AmountFact, NoteTargetValidation]],
) -> bool:
    """Return true only when every target candidate is a known other scope."""
    if not _fact_scope_values(main) or not diagnostic_rows:
        return False
    for _fact, validation in diagnostic_rows:
        if _dimension_statuses(validation).get("scope") != "conflict":
            return False
    return True


def _period_lane_missing_for_facts(
    main: AmountFact,
    facts: list[AmountFact],
) -> bool:
    relevant = [
        fact for fact in facts
        if fact.measure_role in {"note_total", "note_subtotal"}
    ] or list(facts)
    if not relevant:
        return False
    main_concept = str(main.concept_id or "").strip()
    if main_concept and main_concept not in {"unknown", "note_raw"}:
        same_concept = [
            fact for fact in relevant
            if str(fact.concept_id or "").strip() == main_concept
        ]
        if same_concept:
            relevant = same_concept
    for fact in relevant:
        if not _known_period_conflict(main, fact):
            return False
        if not (_fact_scope_values(main) & _fact_scope_values(fact)):
            return False
        if str(fact.currency or "") != str(main.currency or ""):
            return False
        if str(fact.unit or "") != str(main.unit or ""):
            return False
    return True


def _validate_note_target(
    main: AmountFact,
    note: AmountFact,
    *,
    family_path_unique: bool = False,
    detail_title_fallback: bool = False,
) -> NoteTargetValidation:
    """Validate one final target without consulting either amount value."""
    main_parent, main_child, note_parent, note_child = _reference_values(main, note)
    path_status = _reference_status(main_parent, main_child, note_parent, note_child)
    scope_status, main_scope_text, note_scope_text = _scope_dimension(main, note)
    dimension_rows = [
        NoteTargetEvidence(
            "note_path",
            path_status,
            f"{main_parent}({main_child})" if main_child else main_parent,
            f"{note_parent}({note_child})" if note_child else note_parent,
        ),
        NoteTargetEvidence(
            "period",
            _period_status(main, note),
            period_key(main.period),
            period_key(note.period),
        ),
        NoteTargetEvidence(
            "scope", scope_status, main_scope_text, note_scope_text,
        ),
        NoteTargetEvidence("currency", _value_status(main.currency, note.currency),
                           str(main.currency or ""), str(note.currency or "")),
        NoteTargetEvidence("unit", _value_status(main.unit, note.unit),
                           str(main.unit or ""), str(note.unit or "")),
    ]
    role_status = (
        "matched" if note.measure_role in {"note_total", "note_subtotal", "note_detail"}
        else "conflict"
    )
    dimension_rows.append(NoteTargetEvidence(
        "measure_role", role_status, main.measure_role, note.measure_role,
    ))

    main_label = _raw_label(main)
    note_label = _raw_label(note)
    note_evidence = _evidence(note)
    column_header_identity = bool(
        _column_header_bonus(
            str(_evidence(main).get("raw_label") or main.concept_id or ""),
            note_evidence.get("column_headers") or [],
        ) >= 3
    )
    specific_titles = note_specific_titles(note)
    title_identity_basis = (
        _title_identity_basis(main, specific_titles)
        if has_specific_note_title(note) else ""
    )
    label_relation = _label_relation(
        _accounting_identity(main),
        _accounting_identity(note),
    )
    label_match = label_relation == "exact"
    adjustment_group_mismatch = _adjustment_group_mismatch(main, note)
    main_concept = str(main.concept_id or "").strip()
    note_concept = str(note.concept_id or "").strip()
    concept_match = bool(
        main_concept and note_concept
        and main_concept not in {"unknown", "note_raw"}
        and main_concept == note_concept
    )
    concept_basis = str(note_evidence.get("concept_match_basis") or "")
    concept_from_row = concept_basis != "note_title"
    note_label_generic = (
        _compact(note_label).casefold() in _GENERIC_NOTE_LABELS
    )
    note_label_fragment = bool(re.match(
        r"^(?:的|及|和|与|或|、|[（(]续[）)])",
        _compact(note_label),
    ))
    main_compact_label = accounting_label_key(_accounting_identity(main))
    note_compact_label = accounting_label_key(_accounting_identity(note))
    total_prefixed_label = bool(
        note_compact_label.startswith(("total", "grandtotal", "nettotal"))
        or main_compact_label.startswith(("total", "grandtotal"))
    )
    allow_row_identity = (
        note.measure_role in {"note_detail", "note_subtotal"}
        or (
            note.measure_role == "note_total"
            and label_relation == "contains"
            and total_prefixed_label
        )
    )
    unique_family_row_identity = (
        family_path_unique
        and not note_label_generic
        and label_relation in {"exact", "contains"}
    )
    row_identity_basis = ""
    if unique_family_row_identity and label_match:
        row_identity_basis = "raw_label_exact"
    elif unique_family_row_identity and label_relation == "contains":
        row_identity_basis = "raw_label_contains"
    elif allow_row_identity and label_match:
        row_identity_basis = "raw_label_exact"
    elif allow_row_identity and label_relation == "contains":
        row_identity_basis = "raw_label_contains"
    elif column_header_identity:
        row_identity_basis = "column_header_match"
    elif concept_match and concept_from_row and not note_label_generic:
        row_identity_basis = "concept_exact"
    title_detail_fallback_suppressed = bool(
        specific_titles
        and title_identity_basis
        and note.measure_role == "note_detail"
        and not detail_title_fallback
        and not note_label_fragment
        and not row_identity_basis
    )
    if adjustment_group_mismatch:
        identity_status = "conflict"
        identity_basis = ""
    elif specific_titles:
        if row_identity_basis:
            identity_status = "matched"
            identity_basis = row_identity_basis
        elif title_identity_basis and (
            note_label_generic
            or (
                detail_title_fallback
                and not note_label_fragment
            )
        ):
            identity_status = "matched"
            identity_basis = title_identity_basis
        elif title_detail_fallback_suppressed:
            identity_status = "unknown"
            identity_basis = ""
        else:
            identity_status = "conflict"
            identity_basis = ""
    elif row_identity_basis:
        identity_status = "matched"
        identity_basis = row_identity_basis
    elif concept_match:
        identity_status = "matched"
        identity_basis = "concept_exact"
    else:
        identity_status = "unknown"
        identity_basis = ""
    dimension_rows.append(NoteTargetEvidence(
        "identity", identity_status, main_label, "|".join(specific_titles or (note_label,)),
        identity_basis,
    ))

    conflict_dimensions = [
        row.dimension for row in dimension_rows
        if row.status == "conflict" and row.dimension != "identity"
    ]
    required_dimensions = {
        "note_path", "period", "scope", "currency", "unit", "measure_role",
    }
    unmatched_dimensions = [
        row.dimension for row in dimension_rows
        if row.dimension in required_dimensions and row.status != "matched"
    ]
    missing_reasons = [f"{name}_mismatch" for name in conflict_dimensions]
    missing_reasons.extend(
        f"{name}_unbound" for name in unmatched_dimensions
        if name not in conflict_dimensions
    )
    if identity_status == "conflict":
        missing_reasons.append("note_title_mismatch")
    elif identity_status == "unknown":
        missing_reasons.append("semantic_identity_missing")
    missing_reasons = list(dict.fromkeys(missing_reasons))

    if conflict_dimensions or unmatched_dimensions:
        reason_code = TARGET_NOT_FOUND
    elif title_detail_fallback_suppressed:
        reason_code = TARGET_NOT_FOUND
    elif identity_status == "conflict":
        reason_code = TITLE_MISMATCH
    elif identity_status == "unknown":
        reason_code = NOT_VERIFIABLE_AMOUNT_ONLY
    else:
        reason_code = ""
    return NoteTargetValidation(
        valid=(
            not unmatched_dimensions
            and not conflict_dimensions
            and identity_status == "matched"
        ),
        reason_code=reason_code,
        identity_basis=identity_basis,
        evidence=tuple(dimension_rows),
        missing_reasons=tuple(missing_reasons),
    )


def _dedupe_facts(facts: list[AmountFact]) -> list[AmountFact]:
    return list({fact.id: fact for fact in facts}.values())


def _family_candidates(
    facts: list[AmountFact],
    family_by_fact_id: dict[str, str],
    target_families: set[str],
) -> list[AmountFact]:
    return [
        fact for fact in _dedupe_facts(facts)
        if not target_families
        or family_by_fact_id.get(fact.id, "") in target_families
    ]


def _equivalent_target_group(facts: list[AmountFact]) -> bool:
    if len(facts) < 2:
        return False
    if len({fact.value for fact in facts}) != 1:
        return False
    table_ids = {
        str(_evidence(fact).get("table_id") or "")
        for fact in facts
    }
    row_indices = {
        str(_evidence(fact).get("row_index") if _evidence(fact).get("row_index") is not None else "")
        for fact in facts
    }
    if (
        len(table_ids) == 1
        and len(row_indices) > 1
        and any(
            fact.measure_role not in {"note_total", "note_subtotal"}
            for fact in facts
        )
    ):
        return False
    return len({_target_signature(fact) for fact in facts}) == 1


def _selection_basis(
    tier: str,
    validation: NoteTargetValidation,
    main: AmountFact,
    note: AmountFact,
) -> str:
    if tier == "prebound_link":
        return tier
    main_concept = str(main.concept_id or "")
    note_concept = str(note.concept_id or "")
    concept_known = bool(main_concept and main_concept != "unknown")
    concept_match = concept_known and main_concept == note_concept
    if tier == "exact_key" and concept_match:
        return tier
    if (
        tier in {"loose_key", "parent_loose_key"}
        and validation.identity_basis == "title_exact"
        and not concept_match
    ):
        return validation.identity_basis
    if tier in {"loose_key", "parent_loose_key"} and concept_known:
        return tier
    return validation.identity_basis or tier


def _selection_from_tier(
    main: AmountFact,
    facts: list[AmountFact],
    *,
    tier: str,
    family_path_unique: bool = False,
) -> tuple[NoteTargetSelection | None, list[tuple[AmountFact, NoteTargetValidation]]]:
    unique_facts = _dedupe_facts(facts)
    detail_count = sum(
        fact.measure_role == "note_detail" for fact in unique_facts
    )
    total_count = sum(
        fact.measure_role in {"note_total", "note_subtotal"}
        for fact in unique_facts
    )
    detail_title_fallback = (
        family_path_unique
        and detail_count == 1
        and total_count == 0
    )
    validations = [
        (
            fact,
            _validate_note_target(
                main,
                fact,
                family_path_unique=family_path_unique,
                detail_title_fallback=detail_title_fallback,
            ),
        )
        for fact in facts
    ]
    valid = [fact for fact, validation in validations if validation.valid]
    invalid = [(fact, validation) for fact, validation in validations if not validation.valid]
    if not valid:
        return None, invalid
    by_id = {fact.id: validation for fact, validation in validations}
    scored = [
        (_candidate_score(main, fact, by_id[fact.id]), fact)
        for fact in valid
    ]
    best_score = max(score for score, _fact in scored)
    preferred = [
        fact for score, fact in scored
        if score == best_score
    ]
    if len(preferred) == 1:
        fact = preferred[0]
        validation = by_id[fact.id]
        return NoteTargetSelection(
            note_fact=fact,
            candidate_facts=(fact,),
            basis=_selection_basis(tier, validation, main, fact),
            evidence=validation.evidence,
            missing_reasons=validation.missing_reasons,
            family_path_unique=family_path_unique,
            detail_title_fallback=detail_title_fallback,
        ), invalid
    if _equivalent_target_group(preferred):
        representative = sorted(
            preferred,
            key=lambda fact: (
                str(_evidence(fact).get("row_index") or ""),
                fact.id,
            ),
        )[0]
        validation = by_id[representative.id]
        return NoteTargetSelection(
            note_fact=representative,
            candidate_facts=tuple(preferred),
            basis=_selection_basis(tier, validation, main, representative),
            evidence=validation.evidence,
            missing_reasons=validation.missing_reasons,
            family_path_unique=family_path_unique,
            detail_title_fallback=detail_title_fallback,
        ), invalid
    return NoteTargetSelection(
        note_fact=None,
        candidate_facts=tuple(preferred),
        basis=tier,
        reason_code=MULTIPLE_TARGETS,
        evidence=by_id[preferred[0].id].evidence,
        missing_reasons=("multiple_note_candidates",),
        family_path_unique=family_path_unique,
        detail_title_fallback=detail_title_fallback,
    ), invalid


def _selection_across_tiers(
    main: AmountFact,
    tiers: list[tuple[str, list[AmountFact]]],
    *,
    family_path_unique: bool = False,
) -> tuple[NoteTargetSelection | None, list[tuple[AmountFact, NoteTargetValidation]]]:
    all_tier_facts = _dedupe_facts([
        fact
        for _tier, candidates in tiers
        for fact in candidates
    ])
    detail_count = sum(
        fact.measure_role == "note_detail" for fact in all_tier_facts
    )
    total_count = sum(
        fact.measure_role in {"note_total", "note_subtotal"}
        for fact in all_tier_facts
    )
    detail_title_fallback = (
        family_path_unique
        and detail_count == 1
        and total_count == 0
    )
    validations: dict[str, NoteTargetValidation] = {}
    valid_by_id: dict[str, tuple[int, str, AmountFact, NoteTargetValidation]] = {}
    invalid_by_id: dict[str, tuple[AmountFact, NoteTargetValidation]] = {}
    for rank, (tier, candidates) in enumerate(tiers):
        for fact in candidates:
            validation = validations.get(fact.id)
            if validation is None:
                validation = _validate_note_target(
                    main,
                    fact,
                    family_path_unique=family_path_unique,
                    detail_title_fallback=detail_title_fallback,
                )
                validations[fact.id] = validation
            if validation.valid:
                current = valid_by_id.get(fact.id)
                if current is None or rank < current[0]:
                    valid_by_id[fact.id] = (rank, tier, fact, validation)
            else:
                invalid_by_id.setdefault(fact.id, (fact, validation))
    if not valid_by_id:
        return None, list(invalid_by_id.values())

    scored = [
        (_candidate_score(main, fact, validation), rank, tier, fact, validation)
        for rank, tier, fact, validation in valid_by_id.values()
    ]
    best_score = max(item[0] for item in scored)
    preferred = [item for item in scored if item[0] == best_score]
    best_rank = min(item[1] for item in preferred)
    preferred = [item for item in preferred if item[1] == best_rank]
    if len(preferred) == 1:
        _, _, tier, fact, validation = preferred[0]
        return NoteTargetSelection(
            note_fact=fact,
            candidate_facts=(fact,),
            basis=_selection_basis(tier, validation, main, fact),
            evidence=validation.evidence,
            missing_reasons=validation.missing_reasons,
            family_path_unique=family_path_unique,
            detail_title_fallback=detail_title_fallback,
        ), list(invalid_by_id.values())
    preferred_facts = [item[3] for item in preferred]
    if _equivalent_target_group(preferred_facts):
        chosen = sorted(
            preferred,
            key=lambda item: (
                str(_evidence(item[3]).get("row_index") or ""),
                item[3].id,
            ),
        )[0]
        _, _, tier, fact, validation = chosen
        return NoteTargetSelection(
            note_fact=fact,
            candidate_facts=tuple(preferred_facts),
            basis=_selection_basis(tier, validation, main, fact),
            evidence=validation.evidence,
            missing_reasons=validation.missing_reasons,
            family_path_unique=family_path_unique,
            detail_title_fallback=detail_title_fallback,
        ), list(invalid_by_id.values())
    tier = preferred[0][2]
    candidates = tuple(item[3] for item in preferred)
    return NoteTargetSelection(
        note_fact=None,
        candidate_facts=candidates,
        basis=tier,
        reason_code=MULTIPLE_TARGETS,
        evidence=preferred[0][4].evidence,
        missing_reasons=("multiple_note_candidates",),
        family_path_unique=family_path_unique,
        detail_title_fallback=detail_title_fallback,
    ), list(invalid_by_id.values())


def select_note_target(
    main: AmountFact,
    reference: NoteReferenceResolution,
    exact: dict[tuple[Any, ...], list[AmountFact]],
    loose: dict[tuple[Any, ...], list[AmountFact]],
    parent_loose: dict[tuple[Any, ...], list[AmountFact]],
    linked: dict[str, AmountFact],
    family_by_fact_id: dict[str, str],
    reference_index: dict[str, list[AmountFact]] | None = None,
    degraded: bool = False,
) -> NoteTargetSelection:
    target_families = set(reference.note_family_ids) if reference.note_family_ids else (
        {reference.note_family} if reference.note_family else set()
    )
    family_path_unique = len(target_families) == 1
    invalid: list[tuple[AmountFact, NoteTargetValidation]] = []
    linked_invalid: list[tuple[AmountFact, NoteTargetValidation]] = []
    path_candidates: list[AmountFact] = []
    if reference_index is not None and reference.parent_reference:
        path_key = reference.full_reference or combine_reference(
            reference.parent_reference,
            reference.child_reference,
        )
        exact_path = _family_candidates(
            list(reference_index.get(path_key, ())),
            family_by_fact_id,
            target_families,
        )
        path_candidates = exact_path
        path_scope_selection, path_scope_invalid = _selection_from_tier(
            main, path_candidates, tier="reference_path",
            family_path_unique=family_path_unique,
        )
        path_invalid = list(path_scope_invalid)
        if path_scope_selection is None:
            parent_root, parent_segments = parse_reference_path(path_key)
            descendants = [
                fact
                for key, facts in reference_index.items()
                for root, segments in (parse_reference_path(key),)
                if (
                    root == parent_root
                    and segments[:len(parent_segments)] == parent_segments
                    and len(segments) == len(parent_segments) + 1
                )
                for fact in facts
            ]
            if descendants:
                desc_selection, desc_invalid = _selection_from_tier(
                    main, descendants, tier="reference_path",
                    family_path_unique=family_path_unique,
                )
                if desc_selection is not None:
                    path_candidates = descendants
                    path_scope_selection = desc_selection
                elif not path_candidates:
                    path_candidates = descendants
                path_invalid.extend(desc_invalid)
        invalid.extend(path_invalid)
        if (
            path_scope_selection is not None
            and path_scope_selection.reason_code == MULTIPLE_TARGETS
        ):
            return path_scope_selection
    linked_note = linked.get(main.id)
    if linked_note is not None:
        linked_candidates = _family_candidates(
            [linked_note], family_by_fact_id, target_families,
        )
        selection, linked_invalid = _selection_from_tier(
            main, linked_candidates, tier="prebound_link",
            family_path_unique=family_path_unique,
        )
        if selection is not None and selection.note_fact is not None:
            return selection
        if selection is not None and selection.reason_code == MULTIPLE_TARGETS:
            return selection
        linked_invalid = list(linked_invalid)
        invalid.extend(linked_invalid)

    concept_known = bool(main.concept_id and main.concept_id != "unknown")
    exact_key = (
        reference.parent_reference,
        reference.child_reference,
        str(main.scope or "unknown"),
        period_key(main.period),
        main.concept_id,
        str(main.currency or ""),
        str(main.unit or ""),
    )
    loose_key = (
        reference.parent_reference,
        reference.child_reference,
        str(main.scope or "unknown"),
        period_key(main.period),
        str(main.currency or ""),
        str(main.unit or ""),
    )
    tiers: list[tuple[str, list[AmountFact]]] = []
    if concept_known:
        tiers.extend((
            ("exact_key", list(exact.get(exact_key, []))),
            ("loose_key", list(loose.get(loose_key, []))),
        ))
    if not reference.child_reference:
        parent_key = (
            reference.parent_reference,
            str(main.scope or "unknown"),
            period_key(main.period),
            main.concept_id,
            str(main.currency or ""),
            str(main.unit or ""),
        )
        parent_candidates = [
            fact
            for fact in parent_loose.get(parent_key, [])
            if not parse_reference_path(
                note_evidence_path(_evidence(fact))
            )[1]
        ]
        tiers.append(("parent_loose_key", parent_candidates))

    normalized_tiers: list[tuple[str, list[AmountFact]]] = []
    for tier, candidates in tiers:
        filtered = _family_candidates(
            candidates, family_by_fact_id, target_families,
        )
        normalized_tiers.append((tier, filtered))

    if reference_index is not None and reference.parent_reference:
        normalized_tiers.append(("reference_path", path_candidates))

    selection, tier_invalid = _selection_across_tiers(
        main,
        normalized_tiers,
        family_path_unique=family_path_unique,
    )
    invalid.extend(tier_invalid)
    if selection is not None:
        return selection

    diagnostic_rows = list(linked_invalid) + list(invalid)
    diagnostics = _dedupe_facts([fact for fact, _ in diagnostic_rows])
    reason_codes = {
        validation.reason_code for _, validation in diagnostic_rows
    }
    if _period_lane_missing(main, diagnostic_rows):
        reason_code = NOTE_PERIOD_NOT_PROVIDED
    elif _scope_lane_missing(main, diagnostic_rows):
        reason_code = SOURCE_NOT_DISCLOSED
    elif TITLE_MISMATCH in reason_codes:
        reason_code = TITLE_MISMATCH
    elif degraded and NOT_VERIFIABLE_AMOUNT_ONLY in reason_codes:
        reason_code = NOT_VERIFIABLE_AMOUNT_ONLY
    elif degraded:
        reason_code = TARGET_NOT_FOUND
    else:
        reason_code = ""
    evidence = next(
        (validation.evidence for _, validation in diagnostic_rows
         if validation.evidence),
        (),
    )
    if reason_code == NOTE_PERIOD_NOT_PROVIDED:
        missing_reasons = next(
            (validation.missing_reasons for fact, validation in diagnostic_rows
             if _known_period_conflict(main, fact)
             and validation.missing_reasons),
            ("period_mismatch",),
        )
    elif reason_code == SOURCE_NOT_DISCLOSED:
        missing_reasons = next(
            (validation.missing_reasons for _, validation in diagnostic_rows
             if "scope_mismatch" in validation.missing_reasons),
            ("scope_mismatch",),
        )
    else:
        missing_reasons = next(
            (validation.missing_reasons for _, validation in diagnostic_rows
             if validation.reason_code == reason_code
             and validation.missing_reasons),
            (),
        )
    return NoteTargetSelection(
        note_fact=None,
        candidate_facts=tuple(diagnostics),
        reason_code=reason_code,
        evidence=evidence,
        missing_reasons=missing_reasons,
    )


def compare_note_target(
    main: AmountFact,
    selection: NoteTargetSelection,
) -> NoteComparisonResult:
    note_fact = selection.note_fact
    if note_fact is None or not _validate_note_target(
        main,
        note_fact,
        family_path_unique=selection.family_path_unique,
        detail_title_fallback=selection.detail_title_fallback,
    ).valid:
        return NoteComparisonResult("not_verifiable", None)
    multiplier = Decimal("1")
    presentation_rule = ""
    matched_link = False
    for link in _evidence(note_fact).get("note_links") or []:
        if str(link.get("main_fact_id") or "") == main.id:
            multiplier = Decimal(str(link.get("source_multiplier") or "1"))
            presentation_rule = str(link.get("presentation_rule") or "")
            matched_link = True
            break
    if not matched_link and main.value * note_fact.value < 0:
        multiplier = Decimal("-1")
        presentation_rule = "generic_opposite_sign"
    difference = note_fact.value * multiplier - main.value
    status = "passed" if abs(difference) <= DEFAULT_TOLERANCE else "failed"
    return NoteComparisonResult(
        status,
        difference,
        source_multiplier=multiplier,
        presentation_rule=presentation_rule,
    )


def _binding_gap(subreason: str, details: list[str]) -> NoteGapResult:
    resolved_details = tuple(details)
    return NoteGapResult(
        NOTE_CELL_BINDING_INCOMPLETE, subreason, resolved_details,
        ("note_total_missing", "note_cell_binding_incomplete", *resolved_details),
        "NOTE_TABLE_NOT_RECOVERED",
    )


def _resolved_reference_gap(
    main: AmountFact,
    family_facts: list[AmountFact],
    binding_subreason: str,
    binding_details: list[str],
    gap_taxonomy_policy: GapTaxonomyPolicy | None,
) -> NoteGapResult:
    if not family_facts and binding_subreason:
        return _binding_gap(binding_subreason, binding_details)
    if not family_facts:
        return NoteGapResult(
            NOTE_TABLE_NOT_FOUND, "table_has_no_facts",
            ("note_table_not_found",),
            ("note_total_missing", "note_table_not_found"),
            "NOTE_TABLE_NOT_RECOVERED",
        )
    subreason, details = target_fact_diagnosis(
        main, family_facts, policy=gap_taxonomy_policy,
    )
    if (
        subreason == "period_mismatch"
        and _period_lane_missing_for_facts(main, family_facts)
    ):
        return NoteGapResult(
            NOTE_PERIOD_NOT_PROVIDED,
            "note_period_not_provided",
            tuple(details),
            ("note_total_missing", NOTE_PERIOD_NOT_PROVIDED, *details),
            NOTE_PERIOD_NOT_PROVIDED,
        )
    if not subreason:
        subreason = "target_dimension_mismatch"
    if not details:
        details = [subreason]
    return NoteGapResult(
        TARGET_FACT_NOT_FOUND, subreason, tuple(details),
        ("note_total_missing", subreason, *details),
        "TARGET_TOTAL_MISSING",
    )


def _missing_reference_gap(
    main: AmountFact,
    reference: NoteReferenceResolution,
    heading_references: set[tuple[str, str]],
    binding_subreason: str,
    binding_details: list[str],
) -> NoteGapResult:
    if heading_exists(
        heading_references,
        str(main.scope or "unknown"),
        reference.full_reference,
        reference.parent_reference,
    ):
        if binding_subreason:
            return _binding_gap(binding_subreason, binding_details)
        return NoteGapResult(
            NOTE_TABLE_NOT_FOUND, "note_table_not_found",
            ("note_table_not_found",),
            ("note_total_missing", "note_table_not_found"),
            "NOTE_TABLE_NOT_RECOVERED",
        )
    return NoteGapResult(
        NOTE_HEADING_MISSING, "heading_not_found",
        ("note_heading_missing",),
        ("note_total_missing", "note_heading_missing"),
        NOTE_HEADING_MISSING,
    )


def diagnose_note_gap(
    main: AmountFact,
    reference: NoteReferenceResolution,
    selection: NoteTargetSelection,
    comparison: NoteComparisonResult,
    facts_by_family: dict[str, list[AmountFact]],
    heading_references: set[tuple[str, str]],
    pending_by_reference: dict[tuple[str, str, str], list[dict[str, Any]]],
    *,
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
    degraded: bool = False,
) -> NoteGapResult:
    if comparison.status in {"passed", "failed"}:
        return NoteGapResult("", "", (), (), "")
    if reference.status == "ambiguous":
        return NoteGapResult(
            MULTIPLE_TARGETS, "multiple_note_candidates",
            ("multiple_note_candidates",), ("multiple_note_candidates",),
            "NOTE_TABLE_BOUNDARY_AMBIGUOUS",
        )
    if selection.reason_code == NOTE_PERIOD_NOT_PROVIDED:
        details = selection.missing_reasons or ("note_period_not_provided",)
        return NoteGapResult(
            NOTE_PERIOD_NOT_PROVIDED,
            "note_period_not_provided",
            details,
            tuple(dict.fromkeys((NOTE_PERIOD_NOT_PROVIDED, *details))),
            NOTE_PERIOD_NOT_PROVIDED,
        )
    if selection.reason_code == SOURCE_NOT_DISCLOSED:
        details = selection.missing_reasons or ("scope_not_disclosed",)
        return NoteGapResult(
            SOURCE_NOT_DISCLOSED,
            "scope_not_disclosed",
            details,
            tuple(dict.fromkeys((SOURCE_NOT_DISCLOSED, *details))),
            SOURCE_NOT_DISCLOSED,
        )
    if selection.reason_code == MULTIPLE_TARGETS:
        return NoteGapResult(
            MULTIPLE_TARGETS, "multiple_note_candidates",
            ("multiple_note_candidates",), ("multiple_note_candidates",),
            "MULTIPLE_TARGET_TOTALS",
        )
    if selection.reason_code == NOT_VERIFIABLE_AMOUNT_ONLY:
        details = selection.missing_reasons or ("amount_only_without_semantic_identity",)
        return NoteGapResult(
            NOT_VERIFIABLE_AMOUNT_ONLY,
            "amount_only_without_semantic_identity",
            details,
            (NOT_VERIFIABLE_AMOUNT_ONLY, *details),
            NOT_VERIFIABLE_AMOUNT_ONLY,
        )
    if selection.reason_code == TITLE_MISMATCH:
        details = selection.missing_reasons or ("note_title_mismatch",)
        return NoteGapResult(
            TITLE_MISMATCH, "note_title_mismatch",
            details, tuple(dict.fromkeys(("note_title_mismatch", *details))),
            TITLE_MISMATCH,
        )
    if selection.reason_code == TARGET_NOT_FOUND:
        details = selection.missing_reasons or ("target_not_found",)
        return NoteGapResult(
            TARGET_NOT_FOUND, "target_not_found",
            details, tuple(dict.fromkeys((TARGET_NOT_FOUND, *details))),
            TARGET_NOT_FOUND,
        )
    pending_items = pending_note_details(
        pending_by_reference,
        str(main.scope or "unknown"),
        reference.parent_reference,
        reference.child_reference,
    )
    pending_reasons = [
        str(reason)
        for item in pending_items
        for reason in (item.get("reasons") or [])
        if reason
    ]
    binding_subreason, binding_details = binding_diagnosis(
        pending_reasons, policy=gap_taxonomy_policy,
    )
    family_facts = list(facts_by_family.get(reference.note_family, []))
    if reference.status == "resolved":
        return _resolved_reference_gap(
            main, family_facts, binding_subreason, binding_details,
            gap_taxonomy_policy,
        )
    return _missing_reference_gap(
        main, reference, heading_references,
        binding_subreason, binding_details,
    )


def build_main_note_rows(
    main_facts: list[AmountFact],
    note_facts: list[AmountFact],
    family_by_fact_id: dict[str, str],
    families: dict[str, TableFamily],
    facts_by_family: dict[str, list[AmountFact]],
    references: dict[str, set[str]],
    family_titles: dict[str, set[str]],
    heading_references: set[tuple[str, str]],
    pending_by_reference: dict[tuple[str, str, str], list[dict[str, Any]]],
    *,
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    exact, loose, parent_loose, linked, reference_index = build_note_total_index(
        note_facts
    )
    usage: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    for main in main_facts:
        evidence = _evidence(main)
        note_reference = str(evidence.get("note_reference") or "").strip()
        if not note_reference:
            continue
        main_family = family_by_fact_id.get(main.id, "")
        reference = resolve_note_reference(main, references, family_titles)
        selection = select_note_target(
            main, reference, exact, loose, parent_loose, linked, family_by_fact_id,
            reference_index=reference_index,
        )
        comparison = compare_note_target(main, selection)
        gap = diagnose_note_gap(
            main, reference, selection, comparison, facts_by_family,
            heading_references, pending_by_reference,
            gap_taxonomy_policy=gap_taxonomy_policy,
        )
        note_family = reference.note_family or (
            family_by_fact_id.get(selection.note_fact.id, "")
            if selection.note_fact is not None else ""
        )
        usage.append(build_usage_row(
            main, note_reference, reference, selection, comparison, gap,
            main_family, note_family, families, family_titles,
        ))
        if comparison.status in {"passed", "failed"} and selection.note_fact is not None:
            checks.append(build_check_row(
                main, note_reference, reference, selection, comparison, gap,
                main_family, note_family,
            ))
    return usage, checks

__all__ = [
    "build_main_note_rows",
    "compare_note_target",
    "diagnose_note_gap",
    "resolve_note_reference",
    "select_note_target",
]
