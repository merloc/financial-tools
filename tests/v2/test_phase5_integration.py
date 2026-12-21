"""Phase 5 integration tests: UDM adapter protocol, envelope contract, QueryService, Excel export, and coordinator routing."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from application.processing.coordinator import ProcessingCoordinator
from application.query_service import QueryService, build_analysis_completeness
from audit_core.contracts.results import ReviewDecision, UnifiedResultEnvelope
from audit_v2.adapters import DocxAdapter, DocumentAdapter
from audit_v2.integration.envelope_adapter import (
    audit_result_to_envelope,
    populate_v2_source_diagnostics,
    run_docx_to_envelope,
)
from audit_v2.pipeline import run_audit_v2
from presentation.excel_export import export_workbook

WORD_SAMPLE = Path(__file__).resolve().parents[2] / "年报" / "word" / "ZhongAn 2025 PRC report (4+39) -Final.docx"


def test_docx_adapter_implements_document_adapter_protocol() -> None:
    adapter = DocxAdapter()
    assert isinstance(adapter, DocumentAdapter)
    doc = adapter.parse(WORD_SAMPLE)
    assert doc.audit.source_top_tables == 167
    assert doc.audit.parsed_tables == 167


def test_envelope_roundtrip_state_conservation_and_reviews() -> None:
    result = run_audit_v2(WORD_SAMPLE)
    assert result.level_stats("L1")["total"] == 152
    assert result.level_stats("L2")["total"] == 122
    assert result.level_stats("L3")["total"] >= 500

    first_check = result.checks[0]
    prev_review = ReviewDecision(
        result_key=first_check.check_id,
        decision="已确认",
        reason="Phase 5 round-trip check",
    )
    source = {
        "id": "src-1",
        "name": WORD_SAMPLE.name,
        "stored": WORD_SAMPLE.name,
        "status": "queued",
        "diagnostics": {},
    }
    populate_v2_source_diagnostics(source, result)
    envelope = audit_result_to_envelope(result, source=source, previous_reviews=[prev_review])

    # Round-trip serialization losslessness.
    restored = UnifiedResultEnvelope.from_dict(envelope.to_dict())
    assert len(restored.checks) == len(envelope.checks)
    assert restored.metadata["engine"] == "v2"
    assert restored.checks[0].review is not None
    assert restored.checks[0].review.decision == "已确认"
    assert restored.checks[0].review.reason == "Phase 5 round-trip check"

    # State conservation on L1 / L2 / L3.
    completeness = build_analysis_completeness(source, restored)
    assert completeness["summary"]["state_conserved"] is True
    assert completeness["recovered_table_count"] == 167
    assert completeness["source_table_count"] == 167
    for lv in ("L1", "L2", "L3"):
        lv_data = completeness["levels"][lv]
        assert lv_data["state_conserved"] is True
        assert lv_data["candidates"] == lv_data["accounted_total"]


def test_query_service_and_excel_export_integration() -> None:
    source = {
        "id": "src-qs",
        "name": WORD_SAMPLE.name,
        "stored": WORD_SAMPLE.name,
        "status": "done",
        "diagnostics": {},
    }
    envelope = run_docx_to_envelope(WORD_SAMPLE, source=source)
    source["result_envelope"] = envelope.to_dict()
    source["review_decisions"] = []
    task = {
        "id": "task-v2-test",
        "status": "complete",
        "stage": "reconciliation",
        "created": "2026-12-21T20:00:00+08:00",
        "updated": "2026-12-21T20:00:05+08:00",
        "files": [source],
        "warnings": [],
    }

    qs = QueryService(current_version="v2.0.0")
    task_view = qs.task_view(task)
    assert len(task_view.sources) == 1
    assert task_view.sources[0].analysisCompleteness["summary"]["state_conserved"] is True

    result_list = qs.result_list(task, {"section": ["reconciliation"]})
    assert len(result_list.items) == len(envelope.checks)
    assert result_list.total == len(envelope.checks)

    detail = qs.detail(task, result_list.items[0].key)
    assert detail.item.key == result_list.items[0].key

    cov_list = qs.coverage(task)
    assert len(cov_list) == 1
    assert cov_list[0].checkedCount > 0
    assert cov_list[0].checkCount == len(envelope.checks)
    assert cov_list[0].reconciliationSummary["levels"]["L1"]["passed"] == 152

    details = qs.details(task)
    xlsx_bytes = export_workbook(
        task, task_view, details, mode="full", query={}, rules=[],
    )
    assert len(xlsx_bytes) > 1000
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        assert "[Content_Types].xml" in zf.namelist()
        assert "xl/workbook.xml" in zf.namelist()


def _make_stub_coordinator(tmp_path: Path, task: dict, extraction_mock: MagicMock) -> ProcessingCoordinator:
    persistence = SimpleNamespace(
        save=MagicMock(),
        envelope=lambda src, env: src.__setitem__("result_envelope", env.to_dict()),
        diagnostics=MagicMock(),
    )
    service = SimpleNamespace(
        terminology=SimpleNamespace(warning=""),
        task_service=SimpleNamespace(get=lambda _tid: task),
        runtime_diagnostics_fn=lambda: {},
        generic_pipeline_factory=lambda _term: object(),
        _load_rules=lambda _ext: (None, None),
        now_fn=lambda: "2026-12-21T20:00:00+08:00",
        persistence=persistence,
        log=None,
        error_callback=None,
        files_dir=WORD_SAMPLE.parent,
        application_version="v2.0.0",
        file_diagnostics_fn=lambda _p: {},
        extraction_stage=SimpleNamespace(run=extraction_mock),
        fact_stage=SimpleNamespace(run=MagicMock(return_value=object())),
        analysis_stage=SimpleNamespace(
            run=MagicMock(return_value=UnifiedResultEnvelope(source={"id": "s", "name": "n", "status": "done"}, metadata={"engine": "v1"}))
        ),
    )
    return ProcessingCoordinator(service)


def test_coordinator_routes_docx_to_v2_and_honors_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Default: V2 engine for .docx (V1 extraction_stage MUST NOT be called).
    monkeypatch.delenv("AUDIT_ENGINE", raising=False)
    v1_extract_default = MagicMock()
    task_v2 = {
        "id": "t-v2",
        "stage": "reconciliation",
        "status": "queued",
        "files": [{
            "id": "f1",
            "name": WORD_SAMPLE.name,
            "stored": WORD_SAMPLE.name,
            "status": "queued",
        }],
    }
    coord_v2 = _make_stub_coordinator(tmp_path, task_v2, v1_extract_default)
    coord_v2.run("t-v2")
    assert v1_extract_default.call_count == 0
    assert task_v2["files"][0]["status"] == "done"
    assert task_v2["files"][0]["result_envelope"]["metadata"]["engine"] == "v2"
    assert len(task_v2["files"][0]["result_envelope"]["checks"]) > 700

    # Override: AUDIT_ENGINE=v1 routes .docx back to legacy V1 stages.
    monkeypatch.setenv("AUDIT_ENGINE", "v1")
    v1_extract_override = MagicMock(return_value=SimpleNamespace(generic=object()))
    task_v1 = {
        "id": "t-v1",
        "stage": "reconciliation",
        "status": "queued",
        "files": [{
            "id": "f2",
            "name": WORD_SAMPLE.name,
            "stored": WORD_SAMPLE.name,
            "status": "queued",
        }],
    }
    coord_v1 = _make_stub_coordinator(tmp_path, task_v1, v1_extract_override)
    coord_v1.run("t-v1")
    assert v1_extract_override.call_count == 1
    assert task_v1["files"][0]["status"] == "done"
    assert task_v1["files"][0]["result_envelope"]["metadata"]["engine"] == "v1"
