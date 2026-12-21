"""Phase 4 acceptance tests: L2 main-statement to note checks and mutation tests."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from audit_v2.adapters.docx_reader import read_docx
from audit_v2.checks.l2_main_to_note import run_l2_checks
from audit_v2.models.checks import CheckStatus
from audit_v2.structure.outline import build_structure

WORD_DIR = Path(__file__).resolve().parents[2] / "年报" / "word"

BENCHMARK_DOCS = [
    ("1.新华人寿2025年PRC审计报告-A股-final for print.docx", 0.80, None, 85),
    ("ZhongAn 2025 HKFRS Report-final.docx", 0.75, None, 0),
    ("ZhongAn 2025 PRC report (17+9) - final.docx", 0.88, 0, 0),
    ("ZhongAn 2025 PRC report (4+39) -Final.docx", 0.95, 0, 0),
]


def _pick_diverse_passed_checks(checks: list, count: int = 4) -> list:
    """Pick up to `count` passed L2 checks covering distinct note tables / archetypes."""
    eligible = [
        c for c in checks
        if c.status == CheckStatus.EXACT_MATCH
        and len(c.evidence) >= 2
        and c.evidence[1].role == "note"
        and c.metadata.get("note_table_id")
    ]
    picked = []
    seen_arch: set[str] = set()
    seen_tbl: set[str] = set()
    # First pass: maximize archetype diversity.
    for c in eligible:
        arch = str(c.metadata.get("note_archetype") or "")
        tid = str(c.metadata.get("note_table_id") or "")
        if arch not in seen_arch and tid not in seen_tbl:
            picked.append(c)
            seen_arch.add(arch)
            seen_tbl.add(tid)
            if len(picked) >= count:
                return picked
    # Second pass: maximize table diversity.
    for c in eligible:
        tid = str(c.metadata.get("note_table_id") or "")
        if tid not in seen_tbl:
            picked.append(c)
            seen_tbl.add(tid)
            if len(picked) >= count:
                return picked
    return picked


@pytest.mark.parametrize("filename,min_rate,max_mm,min_scope_nd", BENCHMARK_DOCS)
def test_l2_coverage_and_no_fake_refs(filename: str, min_rate: float, max_mm: int | None, min_scope_nd: int) -> None:
    path = WORD_DIR / filename
    assert path.exists(), f"Missing benchmark sample: {path}"
    structure = build_structure(read_docx(path))
    checks = run_l2_checks(structure, tolerance=Decimal("1"))
    assert len(checks) > 0

    node_missing = [c for c in checks if c.reason == "note_node_not_found"]
    assert len(node_missing) == 0, f"{filename}: unexpected fake/missing note refs: {[c.title for c in node_missing]}"

    scope_nd = [c for c in checks if c.status == CheckStatus.SCOPE_NOT_DISCLOSED]
    assert len(scope_nd) >= min_scope_nd

    eligible = [c for c in checks if c.status != CheckStatus.SCOPE_NOT_DISCLOSED]
    passed = [c for c in eligible if c.status in (CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH)]
    mismatched = [c for c in eligible if c.status == CheckStatus.MISMATCH]

    rate = len(passed) / len(eligible)
    assert rate >= min_rate, f"{filename}: L2 pass rate {rate:.3f} < {min_rate:.3f} ({len(passed)}/{len(eligible)})"
    if max_mm is not None:
        assert len(mismatched) <= max_mm, f"{filename}: L2 mismatch {len(mismatched)} > {max_mm}"


def test_l2_overall_pass_rate() -> None:
    total_elig = 0
    total_passed = 0
    for filename, *_ in BENCHMARK_DOCS:
        structure = build_structure(read_docx(WORD_DIR / filename))
        checks = run_l2_checks(structure, tolerance=Decimal("1"))
        eligible = [c for c in checks if c.status != CheckStatus.SCOPE_NOT_DISCLOSED]
        passed = [c for c in eligible if c.status in (CheckStatus.EXACT_MATCH, CheckStatus.ROUNDING_MATCH)]
        total_elig += len(eligible)
        total_passed += len(passed)
    overall = total_passed / total_elig
    assert overall >= 0.85, f"Overall L2 pass rate {overall:.3f} < 0.85 ({total_passed}/{total_elig})"


@pytest.mark.parametrize("filename", [d[0] for d in BENCHMARK_DOCS])
def test_l2_mutation_detection_100_percent(filename: str) -> None:
    """Tamper note target cells by +12345 and confirm 100% are detected as MISMATCH."""
    path = WORD_DIR / filename
    base_structure = build_structure(read_docx(path))
    base_checks = run_l2_checks(base_structure, tolerance=Decimal("1"))
    targets = _pick_diverse_passed_checks(base_checks, count=4)
    assert len(targets) == 4, f"{filename}: expected 4 diverse passed L2 checks, got {len(targets)}"

    delta = Decimal("12345")
    for target in targets:
        ev = target.evidence[1]
        note_tbl_id = target.metadata["note_table_id"]
        note_tbl = next(t for t in base_structure.note_tables if t.table_id == note_tbl_id)
        mut_row = next(
            r for r in note_tbl.rows
            if r.phys_table_no == ev.table_no and r.phys_row_idx == ev.row_idx
        )
        orig_val = mut_row.values[ev.col_idx]
        assert orig_val is not None
        mut_row.values[ev.col_idx] = orig_val + delta
        try:
            after = run_l2_checks(base_structure, tolerance=Decimal("1"))
        finally:
            mut_row.values[ev.col_idx] = orig_val
        matched = [c for c in after if c.check_id == target.check_id]
        assert len(matched) == 1, f"{filename}: mutated check {target.title} disappeared"
        assert matched[0].status == CheckStatus.MISMATCH, (
            f"{filename}: mutation on {target.title} ({note_tbl_id}) NOT caught! "
            f"status={matched[0].status}, diff={matched[0].difference}"
        )
