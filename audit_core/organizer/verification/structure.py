"""Build typed structural facts used by L1/L2/L3 producers."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Iterable

from audit_core.facts import MAIN_STATEMENTS, AmountFact, fact_readiness
from audit_core.note_refs import identity_label, parse_reference

from ..fact_book import FactBook
from ..gap_taxonomy import (
    DEFAULT_GAP_TAXONOMY_POLICY,
    REFERENCE_NOT_APPLICABLE,
    GapTaxonomyPolicy,
)
from ..note_pending_index import (
    build_note_heading_reference_index,
    build_note_pending_index,
)
from ..note_reference_index import build_note_reference_index, build_note_total_index
from ..note_relation_resolver import (
    compare_note_target,
    diagnose_note_gap,
    resolve_note_reference,
    select_note_target,
)
from ..note_relation_rows import build_usage_row
from ..note_relation_models import (
    NoteComparisonResult,
    NoteGapResult,
    NoteReferenceResolution,
    NoteTargetSelection,
)
from ..table_family_index import build_families as _build_families
from ..table_relation_checks import (
    build_parent_children,
    component_fact_ids,
    fact_dimension_state,
    fact_physical_column_key,
)
from ..table_relation_common import (
    compact as _compact,
    decimal_text as _decimal_text,
    fact_column_index as _column_index,
    fact_evidence as _evidence,
    fact_row_index as _row_index,
    fact_row_role as _row_role,
    fact_statement as _statement,
    fact_table_id as _table_id,
    is_note_fact as _is_note_fact,
)
from .models import (
    NoteResolution,
    StructuralEvaluation,
    StructuralTotalCheck,
    VerificationGap,
)
from .note_needs import iter_note_needs
from .policy import VerificationPolicy, load_verification_policy


def _declared_component_ids(total: AmountFact) -> list[str]:
    return [
        str(value)
        for value in _evidence(total).get("component_fact_ids") or []
        if str(value)
    ]


@dataclass(frozen=True)
class _StructuralTotalAnalysis:
    checks: list[StructuralTotalCheck]
    gaps: list[VerificationGap]
    single_component: int = 0
    explicit_candidate_count: int = 0
    numeric_closure_count: int = 0
    ambiguous_count: int = 0
    candidate_not_found_count: int = 0
    structure_incomplete_count: int = 0


def _structure_gap(
    *,
    level: str,
    reason: str,
    table_id: str,
    column_index: int = -1,
    fact_ids: Iterable[str] = (),
    total_fact_id: str = "",
    note_reference: str = "",
) -> VerificationGap:
    return VerificationGap(
        level=level,  # type: ignore[arg-type]
        reason_code=reason,
        reason=reason,
        total_fact_id=total_fact_id,
        note_reference=note_reference,
        candidate_fact_ids=tuple(fact_ids),
        details=(reason,),
        table_id=table_id,
        column_index=column_index,
    )


_NON_SUM_NOTE_TITLE_MARKERS = (
    "调节表",
    "变动表",
    "长期股权投资",
    "公允价值层级",
    "市场风险",
    "敏感性分析",
    "所有权归属分类",
)


def _plain_fact_label(fact: AmountFact) -> str:
    evidence = _evidence(fact)
    return _compact(identity_label(
        evidence.get("raw_label") or fact.concept_id or ""
    )).casefold()


def _note_family_supports_sum(facts: list[AmountFact]) -> bool:
    has_reference = False
    titles = []
    for fact in facts:
        evidence = _evidence(fact)
        identity = dict(evidence.get("note_identity") or {})
        has_reference = has_reference or bool(
            str(evidence.get("note_reference") or "").strip()
            or str(evidence.get("note_sequence_reference") or "").strip()
            or str(identity.get("sequence_reference") or "").strip()
        )
        titles.append(_compact(
            evidence.get("table_title") or identity.get("title") or ""
        ).casefold())
    if not has_reference:
        return False
    joined = " ".join(titles)
    return not any(
        marker.casefold() in joined
        for marker in _NON_SUM_NOTE_TITLE_MARKERS
    )


def _same_formula_column(
    total: AmountFact,
    facts: list[AmountFact],
) -> list[AmountFact]:
    physical = fact_physical_column_key(total)
    return [
        fact for fact in facts
        if fact.id != total.id
        and fact_readiness(fact).structure_ready
        and fact_physical_column_key(fact) == physical
        and str(fact.scope or "unknown") == str(total.scope or "unknown")
        and str(fact.currency or "") == str(total.currency or "")
        and str(fact.unit or "") == str(total.unit or "")
    ]


def _formula_dimension_state(
    facts: list[AmountFact],
) -> tuple[str, tuple[str, ...]]:
    missing: list[str] = []
    for name in ("scope", "currency", "unit"):
        values = {
            str(getattr(fact, name) or "")
            for fact in facts
            if str(getattr(fact, name) or "")
        }
        if len(values) > 1:
            return "conflict", tuple(missing)
        if any(
            not str(getattr(fact, name) or "")
            or (name == "scope" and fact.scope == "unknown")
            for fact in facts
        ):
            missing.append(name)
    if missing:
        return "unknown", tuple(dict.fromkeys(missing))
    return "matched", ()


def _find_exact_fact(
    facts: list[AmountFact],
    labels: set[str],
) -> AmountFact | None:
    wanted = {_compact(identity_label(label)).casefold() for label in labels}
    matches = [fact for fact in facts if _plain_fact_label(fact) in wanted]
    return matches[0] if len(matches) == 1 else None


def _find_contains_fact(
    facts: list[AmountFact],
    fragment: str,
) -> AmountFact | None:
    needle = _compact(identity_label(fragment)).casefold()
    matches = [
        fact for fact in facts
        if needle and needle in _plain_fact_label(fact)
    ]
    return matches[0] if len(matches) == 1 else None


def _formula_for_total(
    total: AmountFact,
    facts: list[AmountFact],
) -> tuple[tuple[AmountFact, ...], tuple[Decimal, ...], str] | None:
    label = _plain_fact_label(total)
    statement = _statement(total)
    candidates = _same_formula_column(total, facts)
    if not candidates:
        return None

    def parts(
        values: list[tuple[AmountFact | None, Decimal]],
        reason: str,
    ) -> tuple[tuple[AmountFact, ...], tuple[Decimal, ...], str] | None:
        if any(fact is None for fact, _ in values):
            return None
        return (
            tuple(fact for fact, _ in values if fact is not None),
            tuple(coefficient for _, coefficient in values),
            reason,
        )

    if statement in {"利润表", "全面收入表", "收入表"}:
        if label == _compact("归属于母公司股东的净利润").casefold():
            net = _find_exact_fact(candidates, {"净利润"})
            minority = _find_exact_fact(
                candidates,
                {"少数股东损益", "归属于少数股东的净利润"},
            )
            return parts(
                [(net, Decimal("1")), (minority, Decimal("-1"))],
                "net_profit_attribution",
            )
        if label == _compact("综合收益总额").casefold():
            net = _find_exact_fact(candidates, {"净利润"})
            other = _find_exact_fact(
                candidates,
                {"其他综合收益的税后净额", "其他综合收益"},
            )
            return parts(
                [(net, Decimal("1")), (other, Decimal("1"))],
                "comprehensive_income",
            )
        if label == _compact("归属于母公司股东的综合收益总额").casefold():
            net = _find_exact_fact(
                candidates,
                {"归属于母公司股东的净利润"},
            )
            other = _find_exact_fact(
                candidates,
                {
                    "归属于母公司股东的其他综合收益的税后净额",
                    "归属于母公司股东的其他综合收益",
                },
            )
            return parts(
                [(net, Decimal("1")), (other, Decimal("1"))],
                "parent_comprehensive_income",
            )
        if label == _compact("归属于少数股东的综合收益总额").casefold():
            net = _find_exact_fact(
                candidates,
                {"少数股东损益", "归属于少数股东的净利润"},
            )
            other = _find_exact_fact(
                candidates,
                {
                    "归属于少数股东的其他综合收益的税后净额",
                    "归属于少数股东的其他综合收益",
                },
            )
            return parts(
                [(net, Decimal("1")), (other, Decimal("1"))],
                "minority_comprehensive_income",
            )

    if statement == "现金流量表":
        section_labels = {
            "经营活动产生的现金流量净额": (
                "经营活动现金流入小计",
                "经营活动现金流出小计",
            ),
            "投资活动产生的现金流量净额": (
                "投资活动现金流入小计",
                "投资活动现金流出小计",
            ),
            "筹资活动产生的现金流量净额": (
                "筹资活动现金流入小计",
                "筹资活动现金流出小计",
            ),
        }
        if label in section_labels:
            inflow_label, outflow_label = section_labels[label]
            inflow = _find_exact_fact(candidates, {inflow_label})
            outflow = _find_exact_fact(candidates, {outflow_label})
            if inflow is not None and outflow is not None:
                outflow_coefficient = (
                    Decimal("1")
                    if outflow.value is not None and outflow.value < 0
                    else Decimal("-1")
                )
                return parts(
                    [
                        (inflow, Decimal("1")),
                        (outflow, outflow_coefficient),
                    ],
                    f"{label}_formula",
                )
        if "现金及现金等价物净增加" in label:
            operating = _find_exact_fact(
                candidates,
                {"经营活动产生的现金流量净额"},
            )
            investing = _find_exact_fact(
                candidates,
                {"投资活动产生的现金流量净额"},
            )
            financing = _find_exact_fact(
                candidates,
                {"筹资活动产生的现金流量净额"},
            )
            effect = _find_exact_fact(
                candidates,
                {"汇率变动对现金及现金等价物的影响"},
            )
            if operating and investing and financing:
                return parts(
                    [
                        (operating, Decimal("1")),
                        (investing, Decimal("1")),
                        (financing, Decimal("1")),
                        (effect, Decimal("1")),
                    ],
                    "net_increase_in_cash",
                )
        if label in {
            _compact("期末现金及现金等价物余额").casefold(),
            _compact("现金及现金等价物期末余额").casefold(),
        }:
            increase = _find_contains_fact(candidates, "现金及现金等价物净增加")
            opening = _find_exact_fact(
                candidates,
                {"期初现金及现金等价物余额", "年初现金及现金等价物余额"},
            )
            return parts(
                [(increase, Decimal("1")), (opening, Decimal("1"))],
                "ending_cash_balance",
            )
    return None


def _contiguous_runs(facts: list[AmountFact]) -> list[list[AmountFact]]:
    runs: list[list[AmountFact]] = []
    for fact in sorted(facts, key=lambda item: (_row_index(item), item.id)):
        row = _row_index(fact)
        if not runs or row != _row_index(runs[-1][-1]) + 1:
            runs.append([fact])
        else:
            runs[-1].append(fact)
    return runs


def _leaf_components(facts: list[AmountFact]) -> list[AmountFact]:
    rows = {_row_index(fact): fact for fact in facts}
    parents = build_parent_children(facts)
    parent_rows = {
        row for row, children in parents.items()
        if row in rows and any(child in rows for child in children)
    }
    return [fact for fact in facts if _row_index(fact) not in parent_rows]


def _numeric_closure_rows(
    family_id: str,
    family_facts: list[AmountFact],
    *,
    level: str,
    policy: VerificationPolicy,
) -> tuple[list[StructuralTotalCheck], list[VerificationGap], int, int]:
    checks: list[StructuralTotalCheck] = []
    gaps: list[VerificationGap] = []
    ambiguous_count = 0
    not_found_count = 0
    groups: dict[tuple[str, int], list[AmountFact]] = defaultdict(list)
    for fact in family_facts:
        groups[fact_physical_column_key(fact)].append(fact)
    for (table_id, column_index), group in sorted(groups.items()):
        if len(group) < policy.min_components + 1:
            continue
        closures: list[tuple[AmountFact, list[AmountFact], int, int, str, tuple[str, ...]]] = []
        for run in _contiguous_runs(group):
            for total_index in range(policy.min_components, len(run)):
                total = run[total_index]
                for start in range(total_index - policy.min_components + 1):
                    block = run[start:total_index]
                    components = _leaf_components(block)
                    if len(components) < policy.min_components:
                        continue
                    calculated = sum((fact.value for fact in components), Decimal(0))
                    if abs(calculated - total.value) > policy.default_tolerance:
                        continue
                    dimension_status, unknown = fact_dimension_state(
                        [total, *components]
                    )
                    closures.append((
                        total, components, _row_index(run[start]),
                        _row_index(run[total_index - 1]), dimension_status, unknown,
                    ))
        if not closures:
            not_found_count += 1
            gaps.append(_structure_gap(
                level=level,
                reason="candidate_not_found",
                table_id=table_id,
                column_index=column_index,
                fact_ids=(fact.id for fact in group),
            ))
            continue
        total, components, start_row, end_row, dimension_status, unknown = closures[0]
        calculated = sum((fact.value for fact in components), Decimal(0))
        difference = calculated - total.value
        if len(closures) > 1:
            ambiguous_count += 1
            status = "candidate_ambiguous"
            missing_reasons = ("candidate_ambiguous",)
        elif dimension_status == "conflict":
            status = "not_verifiable"
            missing_reasons = ("dimension_conflict",)
        else:
            status = (
                "passed"
                if abs(difference) <= policy.default_tolerance
                else "failed"
            )
            missing_reasons = (
                ("dimension_unknown",) if dimension_status == "unknown" else ()
            )
        confidence = 0.7
        if dimension_status == "unknown":
            confidence -= 0.15
        if len(closures) > 1:
            confidence = 0.0
        checks.append(StructuralTotalCheck(
            family_id=family_id,
            table_id=table_id,
            total=total,
            components=tuple(components),
            component_source="numeric_closure",
            inference_reason="",
            calculated=calculated,
            difference=difference,
            status=status,
            missing_reasons=missing_reasons,
            evidence_pages=tuple(sorted({
                int(fact.page) for fact in (total, *components)
                if fact.page is not None
            })),
            total_label=str(
                _evidence(total).get("raw_label") or total.concept_id or ""
            ),
            note_reference=str(_evidence(total).get("note_reference") or ""),
            column_index=column_index,
            tolerance=policy.default_tolerance,
            role_basis="numeric_closure",
            candidate_confidence=round(confidence, 3),
            block_start_row=start_row,
            block_end_row=end_row,
            total_row=_row_index(total),
            dimension_status=dimension_status,
            dimension_unknown=unknown,
        ))
    return checks, gaps, ambiguous_count, not_found_count


_TOTAL_COLUMN_LEAF = re.compile(
    r"(?:合计|合計|总计|總計|总额|總額)$"
)
_SUBTOTAL_COLUMN_LEAF = re.compile(
    r"(?:小计|小計|subtotal|sub-total)$"
)
_PERCENT_COLUMN = re.compile(
    r"比例|占比|%|percent|percentage|rate",
    re.IGNORECASE,
)
_PERIOD_LIKE_HEADER = re.compile(
    r"(?:19|20)\d{2}|年度|year|january|december|"
    r"期初|期末|年初|年末",
    re.IGNORECASE,
)


def _header_path(fact: AmountFact) -> tuple[str, ...]:
    return tuple(
        re.sub(r"\s+", "", str(value or "")).casefold()
        for value in _evidence(fact).get("column_headers") or []
        if str(value or "").strip()
    )


def _is_total_column_header(value: str) -> bool:
    compact = re.sub(r"\s+", "", str(value or "")).casefold()
    return bool(
        compact
        and not _SUBTOTAL_COLUMN_LEAF.search(compact)
        and (
            _TOTAL_COLUMN_LEAF.search(compact)
            or compact == "total"
        )
    )


def _is_subtotal_column_header(value: str) -> bool:
    compact = re.sub(r"\s+", "", str(value or "")).casefold()
    return bool(compact and _SUBTOTAL_COLUMN_LEAF.search(compact))


def _horizontal_total_checks(
    family_id: str,
    family_facts: list[AmountFact],
    *,
    policy: VerificationPolicy,
) -> tuple[list[StructuralTotalCheck], int]:
    """Verify note columns whose header declares a total across siblings."""

    checks: list[StructuralTotalCheck] = []
    ambiguous = 0
    by_table: dict[str, list[AmountFact]] = defaultdict(list)
    for fact in family_facts:
        by_table[_table_id(fact)].append(fact)
    for table_id, table_facts in by_table.items():
        paths: dict[int, tuple[str, ...]] = {}
        for fact in table_facts:
            column = _column_index(fact)
            path = _header_path(fact)
            if path and (
                column not in paths or len(path) > len(paths[column])
            ):
                paths[column] = path
        if len(paths) < policy.min_components + 1:
            continue
        rows: dict[int, list[AmountFact]] = defaultdict(list)
        for fact in table_facts:
            rows[_row_index(fact)].append(fact)

        for total_column, total_path in sorted(paths.items()):
            if not total_path or not _is_total_column_header(total_path[-1]):
                continue
            if any(_PERCENT_COLUMN.search(item) for item in total_path):
                continue
            prefix = total_path[:-1]
            group_is_period = bool(prefix) and any(
                _PERIOD_LIKE_HEADER.search(item) for item in prefix
            )
            before_columns = [
                column for column in paths
                if column < total_column
                and column != total_column
            ]
            candidate_side = (
                before_columns
                if len(before_columns) >= policy.min_components
                else [column for column in paths if column > total_column]
            )
            component_columns = sorted({
                column for column in candidate_side
                if not any(
                    _is_total_column_header(item)
                    or _is_subtotal_column_header(item)
                    for item in paths[column]
                )
                and not any(
                    _PERCENT_COLUMN.search(item) for item in paths[column]
                )
                and (
                    not prefix
                    or paths[column][:len(prefix)] == prefix
                    or (
                        group_is_period
                        and
                        len(paths[column]) == 1
                        and not any(
                            _PERIOD_LIKE_HEADER.search(item)
                            for item in paths[column]
                        )
                    )
                )
            })
            if len(component_columns) < policy.min_components:
                continue
            component_set = set(component_columns)
            for row_index, row_facts in sorted(rows.items()):
                totals = [
                    fact for fact in row_facts
                    if _column_index(fact) == total_column
                ]
                if not totals:
                    continue
                if len(totals) > 1:
                    ambiguous += 1
                    status = "candidate_ambiguous"
                    missing_reasons = ("candidate_ambiguous",)
                    total = totals[0]
                    components: list[AmountFact] = []
                    calculated = None
                    difference = None
                    dimension_status, dimension_unknown = "unknown", ()
                else:
                    total = totals[0]
                    components = sorted(
                        (
                            fact for fact in row_facts
                            if _column_index(fact) in component_set
                        ),
                        key=lambda item: (
                            _column_index(item),
                            item.id,
                        ),
                    )
                    if len(components) < policy.min_components:
                        continue
                    dimension_status, dimension_unknown = fact_dimension_state(
                        [total, *components],
                    )
                    calculated = sum(
                        (fact.value for fact in components), Decimal(0),
                    )
                    difference = calculated - total.value
                    aligned = len(components) == len(component_columns)
                    if dimension_status == "conflict":
                        status = "not_verifiable"
                        missing_reasons = ("dimension_conflict",)
                    elif abs(difference) <= policy.default_tolerance:
                        status = "passed"
                        missing_reasons = (
                            ("dimension_unknown",)
                            if dimension_status == "unknown" else ()
                        )
                    elif not aligned:
                        status = "not_verifiable"
                        missing_reasons = ("component_missing",)
                    else:
                        status = "failed"
                        missing_reasons = (
                            ("dimension_unknown",)
                            if dimension_status == "unknown" else ()
                        )
                checks.append(StructuralTotalCheck(
                    family_id=family_id,
                    table_id=table_id,
                    total=total,
                    components=tuple(components),
                    component_source="inferred",
                    inference_reason="horizontal_total_column",
                    calculated=calculated,
                    difference=difference,
                    status=status,
                    missing_reasons=missing_reasons,
                    evidence_pages=tuple(sorted({
                        int(fact.page) for fact in (total, *components)
                        if fact.page is not None
                    })),
                    total_label=str(
                        _evidence(total).get("raw_label")
                        or total.concept_id or ""
                    ),
                    note_reference=str(
                        _evidence(total).get("note_reference") or ""
                    ),
                    column_index=total_column,
                    tolerance=policy.default_tolerance,
                    role_basis="column_total_header",
                    candidate_confidence=(
                        0.82 if status == "passed"
                        else 0.65 if status == "not_verifiable"
                        else 0.9 if status == "failed" else 0.0
                    ),
                    block_start_row=row_index,
                    block_end_row=row_index,
                    total_row=row_index,
                    dimension_status=dimension_status,
                    dimension_unknown=dimension_unknown,
                ))
    return checks, ambiguous


def _compact_structural_checks(
    checks: list[StructuralTotalCheck],
) -> list[StructuralTotalCheck]:
    grouped: dict[tuple[Any, ...], list[StructuralTotalCheck]] = defaultdict(list)
    for check in checks:
        if check.total_row is None:
            grouped[("__single__", id(check))].append(check)
            continue
        key = (
            check.family_id,
            check.table_id,
            check.total_row,
            check.total_label,
            check.role_basis,
            check.note_reference,
        )
        grouped[key].append(check)
    compacted: list[StructuralTotalCheck] = []
    for group in grouped.values():
        if len(group) == 1:
            compacted.extend(group)
            continue
        ordered = sorted(group, key=lambda item: (item.column_index, item.total.id))
        representative = next(
            (
                item for item in ordered
                if item.status == "candidate_ambiguous"
            ),
            ordered[0],
        )
        missing_reasons = tuple(dict.fromkeys(
            reason
            for item in ordered
            for reason in item.missing_reasons
        ))
        statuses = {item.status for item in ordered}
        if "failed" in statuses:
            status = "failed"
        elif "candidate_ambiguous" in statuses:
            status = "candidate_ambiguous"
        elif statuses == {"passed"}:
            status = "passed"
        else:
            status = "not_verifiable"
        components: dict[str, AmountFact] = {}
        for item in ordered:
            for fact in item.components:
                components.setdefault(fact.id, fact)
        column_details = tuple({
            "column_index": item.column_index,
            "status": item.status,
            "total_fact_id": item.total.id,
            "component_fact_ids": [fact.id for fact in item.components],
            "component_coefficients": [
                _decimal_text(coefficient)
                for coefficient in item.component_coefficients
            ],
            "calculated": (
                _decimal_text(item.calculated)
                if item.calculated is not None else ""
            ),
            "difference": (
                _decimal_text(item.difference)
                if item.difference is not None else ""
            ),
            "disclosed": _decimal_text(item.total.value),
            "missing_reasons": list(item.missing_reasons),
        } for item in ordered)
        compacted.append(replace(
            representative,
            column_index=-1,
            column_indices=tuple(item.column_index for item in ordered),
            column_totals=tuple(item.total for item in ordered),
            column_details=column_details,
            components=tuple(components.values()),
            component_coefficients=(),
            calculated=None if len(ordered) > 1 else representative.calculated,
            difference=None if len(ordered) > 1 else representative.difference,
            status=status,
            missing_reasons=missing_reasons,
            candidate_confidence=min(
                item.candidate_confidence for item in ordered
            ),
            block_start_row=None,
            block_end_row=None,
            evidence_pages=tuple(sorted({
                page for item in ordered for page in item.evidence_pages
            })),
        ))
    return compacted


def _build_structural_total_analysis(
    facts_by_family: dict[str, list[AmountFact]],
    fact_by_id: dict[str, AmountFact],
    *,
    main_only: bool = False,
    note_only: bool = False,
    allow_inference: bool = True,
    policy: VerificationPolicy | None = None,
) -> _StructuralTotalAnalysis:
    policy = policy or load_verification_policy()
    level = "L3" if note_only else "L1"
    rows: list[StructuralTotalCheck] = []
    single_component = 0
    gaps: list[VerificationGap] = []
    explicit_candidate_count = 0
    numeric_closure_count = 0
    ambiguous_count = 0
    candidate_not_found_count = 0
    structure_incomplete_count = 0
    for family_id, family_facts in facts_by_family.items():
        note_family = any(_is_note_fact(fact) for fact in family_facts)
        if note_only and not note_family:
            continue
        if main_only and note_family:
            continue
        scoped_facts = [
            fact for fact in family_facts
            if (
                (note_only and _is_note_fact(fact))
                or (
                    main_only
                    and not _is_note_fact(fact)
                    and _statement(fact) in MAIN_STATEMENTS
                )
                or (not main_only and not note_only)
            )
        ]
        if main_only and any(
            _statement(fact) == "股东权益变动表"
            for fact in scoped_facts
        ):
            continue
        if note_only and not _note_family_supports_sum(scoped_facts):
            continue
        incomplete = [
            fact for fact in scoped_facts
            if not fact_readiness(fact).structure_ready
        ]
        if incomplete:
            structure_incomplete_count += len(incomplete)
            incomplete_by_table: dict[str, list[AmountFact]] = defaultdict(list)
            for fact in incomplete:
                incomplete_by_table[_table_id(fact)].append(fact)
            for table_id, table_facts in sorted(incomplete_by_table.items()):
                gaps.append(_structure_gap(
                    level=level,
                    reason="structure_incomplete",
                    table_id=table_id,
                    column_index=_column_index(table_facts[0]),
                    fact_ids=(fact.id for fact in table_facts),
                    total_fact_id=table_facts[0].id,
                    note_reference=str(
                        _evidence(table_facts[0]).get("note_reference") or ""
                    ),
                ))
        structure_facts = [
            fact for fact in scoped_facts
            if fact_readiness(fact).structure_ready
        ]
        explicit_by_column: dict[tuple[str, int], list[AmountFact]] = defaultdict(list)
        for total in structure_facts:
            if _row_role(total) not in {"total", "subtotal"}:
                continue
            explicit_candidate_count += 1
            explicit_by_column[fact_physical_column_key(total)].append(total)
            declared = _declared_component_ids(total)
            formula = (
                _formula_for_total(total, structure_facts)
                if not declared and main_only
                else None
            )
            components: tuple[AmountFact, ...] = ()
            component_coefficients: tuple[Decimal, ...] = ()
            if declared:
                component_ids, reason = declared, ""
                component_source = "declared"
            elif formula is not None:
                components, component_coefficients, reason = formula
                component_ids = [fact.id for fact in components]
                component_source = "formula"
            elif allow_inference:
                component_ids, reason = component_fact_ids(
                    total,
                    structure_facts,
                    physical_column_only=policy.require_physical_column,
                    stop_at_row_gaps=False,
                )
                component_source = "inferred"
            else:
                component_ids, reason = [], (
                    "formula_not_declared" if main_only else "component_mapping_missing"
                )
                component_source = "none"
            if note_only and len(component_ids) == 1:
                single_component += 1
                continue
            if (
                not declared
                and formula is None
                and allow_inference
                and len(component_ids) < policy.min_components
            ):
                component_ids = []
                reason = reason or "component_missing"
            if not component_ids:
                component_source = "none"
            if component_source != "formula":
                components = tuple(
                    fact_by_id[fact_id]
                    for fact_id in component_ids
                    if fact_id in fact_by_id
                    and fact_readiness(fact_by_id[fact_id]).structure_ready
                )
                component_coefficients = tuple(
                    Decimal("1") for _fact in components
                )
            if component_source == "formula":
                dimension_status, dimension_unknown = (
                    _formula_dimension_state([total, *components])
                )
            else:
                dimension_status, dimension_unknown = fact_dimension_state(
                    [total, *components]
                )
            if dimension_status == "conflict":
                component_ids = []
                components = ()
                component_coefficients = ()
                reason = "dimension_conflict"
                component_source = "none"
            calculated = None
            difference = None
            status = "not_verifiable"
            if not component_ids:
                missing_reasons = (reason or "component_missing",)
            elif len(component_ids) < policy.min_components:
                missing_reasons = ("component_missing",)
            elif len(components) != len(component_ids):
                missing_reasons = ("component_fact_missing",)
            else:
                calculated = sum(
                    (
                        fact.value * coefficient
                        for fact, coefficient in zip(
                            components, component_coefficients,
                        )
                    ),
                    Decimal(0),
                )
                difference = calculated - total.value
                status = (
                    "passed"
                    if abs(difference) <= policy.default_tolerance
                    else "failed"
                )
                missing_reasons = (
                    ("dimension_unknown",)
                    if dimension_status == "unknown" else ()
                )
            evidence = _evidence(total)
            rows.append(StructuralTotalCheck(
                family_id=family_id,
                table_id=_table_id(total),
                total=total,
                components=components,
                component_source=component_source,
                inference_reason=reason,
                calculated=calculated,
                difference=difference,
                status=status,
                missing_reasons=missing_reasons,
                evidence_pages=tuple(sorted({
                    int(fact.page)
                    for fact in (total, *components)
                    if fact.page is not None
                })),
                total_label=str(
                    evidence.get("raw_label") or total.concept_id or ""
                ),
                note_reference=str(evidence.get("note_reference") or ""),
                column_index=_column_index(total),
                tolerance=policy.default_tolerance,
                role_basis="explicit_role",
                candidate_confidence=(
                    1.0 if dimension_status == "matched"
                    else 0.85 if dimension_status == "unknown"
                    else 0.5
                ),
                block_start_row=(
                    _row_index(components[0]) if components else None
                ),
                block_end_row=(
                    _row_index(components[-1]) if components else None
                ),
                total_row=_row_index(total),
                dimension_status=dimension_status,
                dimension_unknown=dimension_unknown,
                component_coefficients=component_coefficients,
            ))
        if policy.allow_numeric_closure:
            grouped_facts: dict[tuple[str, int], list[AmountFact]] = defaultdict(list)
            for fact in structure_facts:
                grouped_facts[fact_physical_column_key(fact)].append(fact)
            numeric_facts = [
                fact
                for key, facts in grouped_facts.items()
                if key not in explicit_by_column
                for fact in facts
            ]
            closure_checks, closure_gaps, closure_ambiguous, closure_not_found = (
                _numeric_closure_rows(
                    family_id,
                    numeric_facts,
                    level=level,
                    policy=policy,
                )
            )
            rows.extend(closure_checks)
            gaps.extend(closure_gaps)
            numeric_closure_count += len(closure_checks)
            ambiguous_count += closure_ambiguous
            candidate_not_found_count += closure_not_found
        if note_only and allow_inference:
            horizontal_checks, horizontal_ambiguous = _horizontal_total_checks(
                family_id,
                structure_facts,
                policy=policy,
            )
            rows.extend(horizontal_checks)
            ambiguous_count += horizontal_ambiguous
    return _StructuralTotalAnalysis(
        checks=_compact_structural_checks(rows),
        gaps=gaps,
        single_component=single_component,
        explicit_candidate_count=explicit_candidate_count,
        numeric_closure_count=numeric_closure_count,
        ambiguous_count=ambiguous_count,
        candidate_not_found_count=candidate_not_found_count,
        structure_incomplete_count=structure_incomplete_count,
    )


def build_structural_total_checks(
    facts_by_family: dict[str, list[AmountFact]],
    fact_by_id: dict[str, AmountFact],
    *,
    main_only: bool = False,
    note_only: bool = False,
    allow_inference: bool = True,
    policy: VerificationPolicy | None = None,
) -> tuple[list[StructuralTotalCheck], int]:
    analysis = _build_structural_total_analysis(
        facts_by_family,
        fact_by_id,
        main_only=main_only,
        note_only=note_only,
        allow_inference=allow_inference,
        policy=policy,
    )
    return analysis.checks, analysis.single_component


def _build_note_resolutions(
    book: FactBook,
    *,
    families: dict[str, Any],
    facts_by_family: dict[str, list[AmountFact]],
    family_by_fact_id: dict[str, str],
    catalog: list[dict[str, Any]],
    note_facts: list[AmountFact],
    gap_taxonomy_policy: GapTaxonomyPolicy,
    verification_policy: VerificationPolicy,
) -> tuple[list[NoteResolution], list[dict[str, Any]]]:
    references, family_titles = build_note_reference_index(
        families, catalog, note_facts,
    )
    heading_references = build_note_heading_reference_index(book)
    pending_by_reference = build_note_pending_index(book)
    exact, loose, parent_loose, linked, reference_index = build_note_total_index(
        note_facts
    )
    resolutions: list[NoteResolution] = []
    usage_rows: list[dict[str, Any]] = []
    for need in iter_note_needs(
        book,
        allow_inline_note_markers=(
            verification_policy.allow_inline_note_markers
        ),
    ):
        main = need.main
        if need.deterministic_status:
            parent_reference, child_reference = parse_reference(
                need.note_reference,
            )
            reference = NoteReferenceResolution(
                parent_reference=parent_reference,
                full_reference=need.note_reference,
                child_reference=child_reference,
                note_family="",
                note_family_ids=(),
                status="not_applicable",
                basis=need.deterministic_reason,
            )
            selection = NoteTargetSelection(
                note_fact=None,
                candidate_facts=(),
                basis="reference_validation",
                reason_code=need.deterministic_status,
                missing_reasons=(need.deterministic_reason,),
            )
            comparison = NoteComparisonResult("not_applicable", None)
            gap = NoteGapResult(
                need.deterministic_status,
                need.deterministic_reason,
                (need.deterministic_reason,),
                (need.deterministic_reason,),
                REFERENCE_NOT_APPLICABLE,
            )
            main_family = family_by_fact_id.get(main.id, "")
            note_family = ""
            match_basis = "reference_validation"
            resolutions.append(NoteResolution(
                main=main,
                note_reference=need.note_reference,
                reference=reference,
                selection=selection,
                comparison=comparison,
                gap=gap,
                main_family_id=main_family,
                note_family_id=note_family,
                match_basis=match_basis,
            ))
            usage_rows.append(build_usage_row(
                main, need.note_reference, reference, selection, comparison, gap,
                main_family, note_family, families, family_titles,
            ))
            continue
        if need.note_reference:
            evidence = dict(_evidence(main))
            parent_reference, child_reference = parse_reference(
                need.note_reference,
            )
            evidence.update({
                "note_reference": need.note_reference,
                "note_references": [need.note_reference],
                "note_reference_parent": parent_reference,
                "note_reference_child": child_reference,
                "note_child_reference": child_reference,
            })
            main = replace(main, evidence=evidence)
        reference = resolve_note_reference(main, references, family_titles)
        selection = select_note_target(
            main, reference, exact, loose, parent_loose, linked,
            family_by_fact_id,
            reference_index=reference_index,
            degraded=True,
        )
        comparison = compare_note_target(main, selection)
        gap = diagnose_note_gap(
            main, reference, selection, comparison, facts_by_family,
            heading_references, pending_by_reference,
            gap_taxonomy_policy=gap_taxonomy_policy,
            degraded=True,
        )
        main_family = family_by_fact_id.get(main.id, "")
        note_family = reference.note_family or (
            family_by_fact_id.get(selection.note_fact.id, "")
            if selection.note_fact is not None else ""
        )
        match_basis = str(
            getattr(selection, "basis", "") if selection.note_fact is not None else ""
        )
        resolutions.append(NoteResolution(
            main=main,
            note_reference=need.note_reference or str(
                _evidence(main).get("note_reference") or ""
            ).strip(),
            reference=reference,
            selection=selection,
            comparison=comparison,
            gap=gap,
            main_family_id=main_family,
            note_family_id=note_family,
            match_basis=match_basis,
        ))
        usage_rows.append(build_usage_row(
            main, need.note_reference, reference, selection, comparison, gap,
            main_family, note_family, families, family_titles,
        ))
    return resolutions, usage_rows


class StructuralEvaluationBuilder:
    def __init__(
        self,
        *,
        gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
        verification_policy: VerificationPolicy | None = None,
    ):
        self.gap_taxonomy_policy = (
            gap_taxonomy_policy or DEFAULT_GAP_TAXONOMY_POLICY
        )
        self.verification_policy = (
            verification_policy or load_verification_policy()
        )

    def build(self, book: FactBook, *,
              table_catalog: Iterable[dict[str, Any]] | None = None,
              source_id: str = "",
              source_name: str = "",
              ) -> StructuralEvaluation:
        facts = list(book.facts)
        catalog = list(
            table_catalog
            if table_catalog is not None
            else book.collection.diagnostics.get("table_catalog") or []
        )
        families, facts_by_family, family_by_fact_id = _build_families(
            facts, catalog,
        )
        fact_by_id = {fact.id: fact for fact in facts}
        structure_facts = [
            fact for fact in facts if fact_readiness(fact).structure_ready
        ]
        main_facts = [
            fact for fact in structure_facts if not _is_note_fact(fact)
        ]
        note_facts = [fact for fact in structure_facts if _is_note_fact(fact)]
        main_analysis = _build_structural_total_analysis(
            facts_by_family,
            fact_by_id,
            main_only=True,
            allow_inference=True,
            policy=self.verification_policy,
        )
        note_analysis = _build_structural_total_analysis(
            facts_by_family,
            fact_by_id,
            note_only=True,
            allow_inference=True,
            policy=self.verification_policy,
        )
        main_total_checks = main_analysis.checks
        note_total_checks = note_analysis.checks
        single_component = note_analysis.single_component
        note_resolutions, usage_rows = _build_note_resolutions(
            book,
            families=families,
            facts_by_family=facts_by_family,
            family_by_fact_id=family_by_fact_id,
            catalog=catalog,
            note_facts=note_facts,
            gap_taxonomy_policy=self.gap_taxonomy_policy,
            verification_policy=self.verification_policy,
        )
        diagnostics = {
            "family_count": len(families),
            "main_fact_count": len(main_facts),
            "note_fact_count": len(note_facts),
            "main_total_candidates": len(main_total_checks),
            "note_total_candidates": len(note_total_checks),
            "note_single_component_not_applicable": single_component,
            "note_reference_needs": len(note_resolutions),
            "observed_fact_count": len(facts),
            "structure_ready_fact_count": len(structure_facts),
            "semantic_ready_fact_count": sum(
                fact_readiness(fact).semantic_ready for fact in facts
            ),
            "rule_ready_fact_count": sum(
                fact_readiness(fact).rule_ready for fact in facts
            ),
            "main_structure_incomplete_count": (
                main_analysis.structure_incomplete_count
            ),
            "note_structure_incomplete_count": (
                note_analysis.structure_incomplete_count
            ),
            "main_candidate_not_found_count": (
                main_analysis.candidate_not_found_count
            ),
            "note_candidate_not_found_count": (
                note_analysis.candidate_not_found_count
            ),
            "numeric_closure_candidate_count": (
                main_analysis.numeric_closure_count
                + note_analysis.numeric_closure_count
            ),
            "candidate_ambiguous_count": (
                main_analysis.ambiguous_count + note_analysis.ambiguous_count
            ),
        }
        return StructuralEvaluation(
            book=book,
            families=families,
            facts_by_family=facts_by_family,
            fact_by_id=fact_by_id,
            main_facts=main_facts,
            note_facts=note_facts,
            main_total_checks=main_total_checks,
            note_total_checks=note_total_checks,
            note_resolutions=note_resolutions,
            usage_rows=usage_rows,
            table_catalog=catalog,
            diagnostics=diagnostics,
            note_single_component_count=single_component,
            source_id=source_id,
            source_name=source_name,
            main_structural_gaps=main_analysis.gaps,
            note_structural_gaps=note_analysis.gaps,
            structural_diagnostics={
                "main": {
                    "explicit_candidate_count": main_analysis.explicit_candidate_count,
                    "numeric_closure_count": main_analysis.numeric_closure_count,
                    "ambiguous_count": main_analysis.ambiguous_count,
                    "candidate_not_found_count": main_analysis.candidate_not_found_count,
                    "structure_incomplete_count": main_analysis.structure_incomplete_count,
                },
                "note": {
                    "explicit_candidate_count": note_analysis.explicit_candidate_count,
                    "numeric_closure_count": note_analysis.numeric_closure_count,
                    "ambiguous_count": note_analysis.ambiguous_count,
                    "candidate_not_found_count": note_analysis.candidate_not_found_count,
                    "structure_incomplete_count": note_analysis.structure_incomplete_count,
                },
            },
        )


def build_structural_evaluation(
    book: FactBook,
    *,
    table_catalog: Iterable[dict[str, Any]] | None = None,
    gap_taxonomy_policy: GapTaxonomyPolicy | None = None,
    verification_policy: VerificationPolicy | None = None,
    source_id: str = "",
    source_name: str = "",
) -> StructuralEvaluation:
    return StructuralEvaluationBuilder(
        gap_taxonomy_policy=gap_taxonomy_policy,
        verification_policy=verification_policy,
    ).build(
        book, table_catalog=table_catalog,
        source_id=source_id, source_name=source_name,
    )


def structural_total_to_row(row: StructuralTotalCheck) -> dict[str, Any]:
    evidence = _evidence(row.total)
    is_note = _is_note_fact(row.total)
    return {
        "table_family_id": row.family_id,
        "table_id": row.table_id,
        "statement_type": _statement(row.total),
        "table_role": (
            "note" if is_note
            else "main_statement" if _statement(row.total) in MAIN_STATEMENTS
            else "other"
        ),
        "note_family_id": row.family_id if is_note else "",
        "note_reference": evidence.get("note_reference", ""),
        "note_child_reference": evidence.get("note_child_reference", ""),
        "page": row.total.page,
        "column_index": row.column_index,
        "total_fact_id": row.total.id,
        "total_label": row.total_label,
        "total_role": "note_total" if row.total.measure_role == "note_total" else (
            "note_subtotal" if row.total.measure_role == "note_subtotal" else _row_role(row.total)
        ),
        "component_fact_ids": [fact.id for fact in row.components],
        "component_source": row.component_source,
        "component_inference_reason": row.inference_reason,
        "formula": "sum(components)",
        "calculated": _decimal_text(row.calculated),
        "disclosed": _decimal_text(row.total.value),
        "difference": _decimal_text(row.difference),
        "tolerance": _decimal_text(row.tolerance),
        "status": row.status,
        "missing_reasons": list(row.missing_reasons),
        "evidence_pages": list(row.evidence_pages),
        "role_basis": row.role_basis,
        "candidate_confidence": row.candidate_confidence,
        "block_start_row": row.block_start_row,
        "block_end_row": row.block_end_row,
        "total_row": row.total_row,
        "dimension_status": row.dimension_status,
        "dimension_unknown": list(row.dimension_unknown),
        "column_indexes": list(row.column_indices),
        "column_count": len(row.column_indices) or 1,
        "column_details": [dict(item) for item in row.column_details],
    }


__all__ = [
    "StructuralEvaluationBuilder",
    "build_structural_evaluation",
    "build_structural_total_checks",
    "structural_total_to_row",
]
