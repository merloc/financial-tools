"""PDF Phase D tests: cross-insurer generalization, eligibility pre-check, and coordinator PDF V2 routing."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from application.processing.coordinator import ProcessingCoordinator
from application.query_service import QueryService, build_analysis_completeness
from audit_v2.adapters import is_vector_text_pdf_for_v2
from audit_v2.pipeline import run_audit_v2
from presentation.excel_export import export_workbook

REPO_ROOT = Path(__file__).resolve().parents[2]
PDF_DIR = REPO_ROOT / "年报" / "pdf"
NON_LISTED_DIR = REPO_ROOT / "年报" / "非上市公司"


def _make_stub_coordinator(tmp_path: Path, task: dict, extraction_mock: MagicMock) -> ProcessingCoordinator:
    saved_tasks: dict[str, dict] = {task["id"]: task}

    def save_envelope(source: dict, envelope) -> None:
        source["result_envelope"] = envelope.to_dict()

    def save_diagnostics(source: dict, envelope, timings: dict) -> None:
        source.setdefault("diagnostics", {})["timings"] = dict(timings)

    service = SimpleNamespace(
        terminology=SimpleNamespace(warning=""),
        files_dir=tmp_path,
        application_version="v2.0.0",
        log=None,
        error_callback=None,
        task_service=SimpleNamespace(get=lambda tid: saved_tasks[tid]),
        persistence=SimpleNamespace(
            save=lambda t: saved_tasks.__setitem__(t["id"], t),
            envelope=save_envelope,
            diagnostics=save_diagnostics,
        ),
        runtime_diagnostics_fn=lambda: {},
        file_diagnostics_fn=lambda _p: {},
        generic_pipeline_factory=lambda _term: MagicMock(),
        _load_rules=lambda _mode: (None, None),
        now_fn=lambda: "2026-12-23T14:00:00+08:00",
        extraction_stage=SimpleNamespace(run=extraction_mock),
        fact_stage=SimpleNamespace(run=MagicMock()),
        analysis_stage=SimpleNamespace(run=MagicMock()),
    )
    return ProcessingCoordinator(service)


@pytest.mark.parametrize(
    ("rel_path", "min_mt", "min_l1_rate", "min_l3_rate", "min_l2_passed"),
    [
        ("pdf/中国平安：中国平安2025年年度报告.pdf", 5, 0.95, 0.75, 50),
        ("pdf/新华保险：新华保险2025年年度报告.pdf", 6, 0.80, 0.78, 50),
        ("pdf/中国太保：中国太保2025年年度报告.pdf", 7, 0.65, 0.78, 30),
        ("pdf/中国财险：2025年度报告.pdf", 2, 0.90, 0.85, 0),
        ("pdf/中国再保险：二O二五年年度报告.pdf", 4, 0.70, 0.68, 25),
        ("非上市公司/建信人寿保险股份有限公司.pdf", 3, 0.90, 0.85, 40),
        ("非上市公司/工银安盛人寿保险有限公司.pdf", 6, 0.85, 0.75, 0),
    ],
)
def test_pdf_phase_d_cross_insurer_generalization(
    rel_path: str,
    min_mt: int,
    min_l1_rate: float,
    min_l3_rate: float,
    min_l2_passed: int,
) -> None:
    pdf_path = REPO_ROOT / "年报" / rel_path
    assert pdf_path.exists(), f"Missing benchmark PDF: {pdf_path}"

    res = run_audit_v2(pdf_path)
    assert res.elapsed_seconds < 20.0
    assert res.structure_summary["main_logical_tables"] >= min_mt

    l1 = res.level_stats("L1")
    l2 = res.level_stats("L2")
    l3 = res.level_stats("L3")

    assert l1["total"] > 0 and l1["passed"] / l1["total"] >= min_l1_rate
    assert l3["total"] > 0 and l3["passed"] / l3["total"] >= min_l3_rate
    assert l2["passed"] >= min_l2_passed
    # Zero fake note references across all issuers.
    assert all(c.metadata.get("fake_ref") is not True for c in res.checks if c.level == "L2")


def test_is_vector_text_pdf_for_v2_classification(tmp_path: Path) -> None:
    ok_pdf = PDF_DIR / "中国人寿：中国人寿2025年年度报告.pdf"
    assert is_vector_text_pdf_for_v2(ok_pdf) == (True, "vector_text_pdf")

    tc_pdf = PDF_DIR / "中国财险：2025年度报告.pdf"
    assert is_vector_text_pdf_for_v2(tc_pdf) == (True, "vector_text_pdf")

    # PICC 2025 has broken numeric font (Chinese text layer present, digits missing).
    picc_pdf = PDF_DIR / "中国人保：中国人保2025年年度报告.pdf"
    assert is_vector_text_pdf_for_v2(picc_pdf) == (False, "missing_numeric_text_layer")

    # Single-page cover/placeholder PDF.
    sunshine_pdf = PDF_DIR / "阳光保险集团股份有限公司.pdf"
    assert is_vector_text_pdf_for_v2(sunshine_pdf) == (False, "too_few_pages")

    # Nonexistent / corrupt dummy files never raise.
    assert is_vector_text_pdf_for_v2(tmp_path / "missing.pdf") == (False, "unreadable_pdf")
    dummy = tmp_path / "dummy.pdf"
    dummy.write_bytes(b"not a valid pdf")
    assert is_vector_text_pdf_for_v2(dummy) == (False, "unreadable_pdf")


def test_coordinator_routes_vector_pdf_to_v2_and_falls_back_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    cl_pdf = PDF_DIR / "中国人寿：中国人寿2025年年度报告.pdf"
    picc_pdf = PDF_DIR / "中国人保：中国人保2025年年度报告.pdf"
    local_cl = tmp_path / "cl2025.pdf"
    local_picc = tmp_path / "picc2025.pdf"
    local_cl.write_bytes(cl_pdf.read_bytes())
    local_picc.write_bytes(picc_pdf.read_bytes())

    # 1. Vector text PDF defaults to V2 end-to-end (envelope + QueryService + Excel export).
    monkeypatch.delenv("AUDIT_ENGINE", raising=False)
    v1_extract_default = MagicMock()
    src_v2 = {
        "id": "src-pdf-v2",
        "name": cl_pdf.name,
        "stored": local_cl.name,
        "status": "queued",
        "diagnostics": {},
    }
    task_v2 = {
        "id": "task-pdf-v2",
        "status": "queued",
        "stage": "reconciliation",
        "created": "2026-12-23T14:00:00+08:00",
        "updated": "2026-12-23T14:00:00+08:00",
        "files": [src_v2],
        "warnings": [],
    }
    coord = _make_stub_coordinator(tmp_path, task_v2, v1_extract_default)
    coord.run(task_v2["id"])
    assert not v1_extract_default.called
    assert src_v2["status"] == "done"
    assert src_v2["diagnostics"]["v2_routing"] == {"engine": "v2", "reason": "vector_text_pdf"}
    assert src_v2["generic_extraction"]["diagnostics"]["grid"]["source_format"] == "pdf"

    qs = QueryService(current_version="v2.0.0")
    task_view = qs.task_view(task_v2)
    assert task_view.sources[0].analysisCompleteness["summary"]["state_conserved"] is True
    details = qs.details(task_v2)
    xlsx_bytes = export_workbook(task_v2, task_view, details, mode="full", query={}, rules=[])
    assert len(xlsx_bytes) > 1000
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        assert "xl/workbook.xml" in zf.namelist()

    # 2. AUDIT_ENGINE=v1 forces V1 fallback even for eligible vector PDFs.
    monkeypatch.setenv("AUDIT_ENGINE", "v1")
    v1_extract_override = MagicMock(side_effect=RuntimeError("v1_override_reached"))
    src_v1 = {
        "id": "src-pdf-v1",
        "name": cl_pdf.name,
        "stored": local_cl.name,
        "status": "queued",
        "diagnostics": {},
    }
    task_v1 = {
        "id": "task-pdf-v1",
        "status": "queued",
        "stage": "reconciliation",
        "files": [src_v1],
        "warnings": [],
    }
    coord_v1 = _make_stub_coordinator(tmp_path, task_v1, v1_extract_override)
    coord_v1.run(task_v1["id"])
    assert v1_extract_override.called
    assert src_v1["diagnostics"]["v2_routing"] == {"engine": "v1", "reason": "engine_override_v1"}

    # 3. Broken numeric font PDF auto-falls back to V1 without requiring env override.
    monkeypatch.delenv("AUDIT_ENGINE", raising=False)
    v1_extract_picc = MagicMock(side_effect=RuntimeError("v1_ocr_fallback_reached"))
    src_picc = {
        "id": "src-pdf-picc",
        "name": picc_pdf.name,
        "stored": local_picc.name,
        "status": "queued",
        "diagnostics": {},
    }
    task_picc = {
        "id": "task-pdf-picc",
        "status": "queued",
        "stage": "reconciliation",
        "files": [src_picc],
        "warnings": [],
    }
    coord_picc = _make_stub_coordinator(tmp_path, task_picc, v1_extract_picc)
    coord_picc.run(task_picc["id"])
    assert v1_extract_picc.called
    assert src_picc["diagnostics"]["v2_routing"] == {"engine": "v1", "reason": "missing_numeric_text_layer"}
