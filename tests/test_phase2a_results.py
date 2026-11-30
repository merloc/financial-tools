import inspect
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote
from urllib.request import Request, urlopen

from openpyxl import load_workbook

import app
from application.query_service import QueryService
from application.view_snapshot import TASK_INDEX_DIR, VIEW_CACHE_DIR
from application.review_service import ReviewService
from audit_core.contracts.results import (
    CheckResult,
    ReviewDecision,
    UnifiedResultEnvelope,
    infer_kind,
)
from local_server import LocalHTTPServer
from migration import legacy_baseline, legacy_result_adapter


def sample_task(task_id="a" * 32):
    results = [
        {
            "id": "BS01-合并2024", "engine": "自动筛查", "category": "资产负债表",
            "scope": "合并 2024", "description": "资产=负债+权益", "formula": "负债 + 权益",
            "calculated": "100", "disclosed": "100", "arithmetic_difference": "0",
            "status": "一致", "severity": "—", "confidence": 0.95,
            "source_id": "source", "source_name": "sample.pdf", "currency": "人民币", "unit": "百万元",
            "evidence": [{"page": 8, "text": "资产 100", "value": "100", "method": "pdf-text", "confidence": 0.95}],
            "evidence_count": 1, "review": None, "candidates": [], "resolution_status": "",
        },
        {
            "id": "MOVE-1", "engine": "同比变动筛查", "category": "利润表",
            "scope": "合并 2024", "description": "营业收入同比", "formula": "(本期-上期)/上期",
            "calculated": "0.20", "disclosed": "120", "arithmetic_difference": "24",
            "status": "待人工复核", "severity": "—", "confidence": 0.8,
            "source_id": "source", "source_name": "sample.pdf", "currency": "人民币", "unit": "百万元",
            "evidence": [{"page": 9, "text": "营业收入 120", "value": "120"}, {"page": 9, "text": "上期 100", "value": "100"}],
            "evidence_count": 2, "review": None, "candidates": [], "resolution_status": "",
        },
        {
            "id": "NOTE-1", "engine": "附注主表核对", "category": "附注主表核对",
            "scope": "合并 2024", "description": "主表货币资金 ↔ 附注", "formula": "主表 - 附注",
            "calculated": "50", "disclosed": "50", "arithmetic_difference": "0",
            "status": "一致", "severity": "—", "confidence": 0.9,
            "source_id": "source", "source_name": "sample.pdf", "currency": "人民币", "unit": "百万元",
            "evidence": [{"page": 20, "text": "货币资金 50", "value": "50"}], "evidence_count": 1,
            "review": None, "candidates": [], "resolution_status": "CONFIRMED",
            "reconciliation_status": "MATCH", "reason_code": "", "template_note": "主表与附注一致",
            "suggested_action": "", "candidate_decisions": [],
        },
    ]
    return {
        "id": task_id, "created": "2026-11-28T10:00:00+08:00", "updated": "2026-11-28T10:05:00+08:00",
        "status": "complete", "stage": "reconciliation", "generated_version": app.APP_VERSION,
        "warnings": [], "note_rules": {"sha256": "rules"},
        "files": [{
            "id": "source", "name": "sample.pdf", "company": "测试发行人", "year": "2024",
            "status": "done", "pages": 30, "sha256": "hash",
            "catalog": [{"name": "资产负债表", "pages": [8], "years": ["2024"], "scopes": ["合并"],
                         "currency": "人民币", "unit": "百万元", "auto": True}],
            "results": results,
            "diagnostics": {"input": {"sha256": "hash"}},
        }],
    }


class Phase2AContractTests(unittest.TestCase):
    def test_envelope_roundtrip_preserves_checks_facts_and_reviews(self):
        source = sample_task()["files"][0]
        envelope = legacy_result_adapter.adapt_legacy_source(source)
        kinds = {check.legacy_id: check.kind for check in envelope.checks}
        self.assertEqual("numeric_reconciliation", kinds["BS01-合并2024"])
        self.assertEqual("reasonableness", kinds["MOVE-1"])
        self.assertEqual("note_reconciliation", kinds["NOTE-1"])
        restored = UnifiedResultEnvelope.from_dict(envelope.to_dict())
        self.assertEqual([check.key for check in envelope.checks], [check.key for check in restored.checks])
        self.assertIsInstance(CheckResult.from_dict(restored.checks[0].to_dict()), CheckResult)
        self.assertIsInstance(ReviewDecision.from_dict(ReviewDecision("x", "一致").to_dict()), ReviewDecision)
        self.assertEqual(len(envelope.catalog), 1)
        self.assertEqual([], envelope.facts)

    def test_adapter_is_issuer_neutral(self):
        source_code = inspect.getsource(legacy_result_adapter)
        for forbidden in ("中国人寿", "新华保险", "中国人保", "友邦"):
            self.assertNotIn(forbidden, source_code)
        self.assertEqual("numeric_reconciliation", infer_kind({"engine": "自动筛查"}))


class Phase2AQueryTests(unittest.TestCase):
    def test_filtering_keeps_global_numbering_and_detail_contract(self):
        task = sample_task()
        service = QueryService(current_version=app.APP_VERSION)
        view = service.task_view(task)
        self.assertEqual(3, len(view.results))
        self.assertEqual([1, 2, 3], [item.number for item in view.results])
        filtered = service.result_list(task, {"section": ["reasonableness"], "status": ["待人工复核"]})
        self.assertEqual(1, filtered.filtered)
        self.assertEqual(2, filtered.items[0].number)
        detail = service.detail(task, view.results[2].key)
        self.assertEqual("note_reconciliation", detail.item.kind)
        self.assertIn("template_note", detail.metadata)
        self.assertEqual(3, detail.item.number)
        self.assertEqual(1, len(service.coverage(task)))

    def test_review_is_independent_state_and_stale_check_has_scope(self):
        source = sample_task()["files"][0]
        service = ReviewService(timestamp="2026-11-28T11:00:00+08:00")
        check, review = service.save(
            source, key="source:BS01-合并2024", decision="不一致",
            reviewer="复核人", reason="手工判断",
        )
        self.assertEqual("一致", check.conclusion)
        self.assertEqual("不一致", check.review.decision)
        self.assertNotIn("results", source)
        self.assertNotIn("catalog", source)
        restored = UnifiedResultEnvelope.from_dict(source["result_envelope"])
        result = restored.compatibility_results()[0]
        self.assertEqual("不一致", result["status"])
        self.assertEqual("一致", result["conclusion"])
        self.assertEqual([review.to_dict()], source["review_decisions"])
        self.assertEqual("legacy_result_adapter", source["result_envelope"]["metadata"]["producer"])

    def test_task_storage_writes_summary_and_view_sidecars(self):
        task = sample_task("d" * 32)
        source = task["files"][0]
        source["generic_extraction"] = {
            "pipeline_version": "test", "diagnostics": {"ok": True},
            "tables": [{"id": "t"}], "sections": [{"id": "s"}],
            "amount_cells": [{"id": "c"}], "facts": [{"id": "f"}],
            "pending_items": [{"id": "p"}],
        }
        legacy_baseline.attach_reconciliation_result(source, source["results"], application_version=app.APP_VERSION)
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)):
            app.save_task(task)
            full = Path(directory) / (task["id"] + ".json")
            summary = Path(directory) / TASK_INDEX_DIR / (task["id"] + ".json")
            snapshot = Path(directory) / VIEW_CACHE_DIR / (task["id"] + ".json")
            self.assertTrue(summary.is_file())
            self.assertTrue(snapshot.is_file())
            self.assertLess(summary.stat().st_size, 4096)
            self.assertLess(snapshot.stat().st_size, full.stat().st_size)
            stored = json.loads(full.read_text(encoding="utf-8"))
            self.assertNotIn("tables", stored["files"][0]["generic_extraction"])
            self.assertEqual(1, stored["files"][0]["generic_extraction"]["counts"]["tables"])
            with patch.object(app, "get_task", side_effect=AssertionError("must use sidecar")):
                loaded = app.get_view_task(task["id"])
                summaries = app.task_list_summaries()
            self.assertTrue(loaded["view_snapshot"])
            self.assertEqual([task["id"]], [item["id"] for item in summaries])

    def test_frontend_modules_read_view_models_without_monkey_patching(self):
        root = app.ROOT / "web"
        index = (root / "index.html").read_text(encoding="utf-8")
        modules = [
            "api_client.js", "task_store.js", "selectors.js", "utils.js", "main.js",
            "renderers/task_list.js", "renderers/result_table.js",
            "renderers/detail_panel.js", "renderers/review_form.js",
            "renderers/extraction_view.js",
        ]
        source = "\n".join((root / path).read_text(encoding="utf-8") for path in modules)
        self.assertIn('<script type="module" src="/main.js"></script>', index)
        self.assertNotIn("app.js", index)
        self.assertNotIn("app_ext.js", index)
        self.assertNotIn("config_status.js", index)
        self.assertNotIn("file.results", source)
        self.assertNotIn("window.fetch", source)
        self.assertNotIn("render = function", source)
        self.assertNotIn("renderRows =", source)
        self.assertNotIn("detail = async function", source)
        self.assertIn("/api/tasks/${id}/view", (root / "task_store.js").read_text(encoding="utf-8"))
        self.assertIn("task?.results", (root / "selectors.js").read_text(encoding="utf-8"))
        self.assertIn("loadExtractionView", source)
        self.assertIn("resultItems(state.task)", source)


class Phase2AApiTests(unittest.TestCase):
    def test_view_api_filter_detail_and_review_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)):
            task = sample_task("b" * 32)
            app.save_task(task)
            server = LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                with urlopen(base + f"/api/tasks/{task['id']}/view") as response:
                    view = json.load(response)
                self.assertEqual(3, len(view["results"]))
                with urlopen(base + f"/api/tasks/{task['id']}") as response:
                    legacy = json.load(response)
                self.assertEqual(task["id"], legacy["id"])
                self.assertIn("results", legacy["files"][0])
                self.assertIn("catalog", legacy["files"][0])
                self.assertEqual(3, view["results"][2]["number"])
                with urlopen(base + f"/api/tasks/{task['id']}/view/results?section=reasonableness") as response:
                    listing = json.load(response)
                self.assertEqual(1, listing["filtered"])
                self.assertEqual(2, listing["items"][0]["number"])
                key = quote(view["results"][0]["key"], safe="")
                with urlopen(base + f"/api/tasks/{task['id']}/view/results/{key}") as response:
                    detail = json.load(response)
                self.assertEqual("numeric_reconciliation", detail["kind"])
                request = Request(
                    base + f"/api/tasks/{task['id']}/results/{key}/review",
                    data=json.dumps({"decision": "不一致", "reviewer": "审核员", "reason": "差异需说明"}).encode(),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with urlopen(request) as response:
                    saved = json.load(response)
                self.assertEqual("不一致", saved["status"])
                with urlopen(base + f"/api/tasks/{task['id']}/view") as response:
                    reviewed = json.load(response)
                item = reviewed["results"][0]
                self.assertEqual("一致", item["conclusion"])
                self.assertEqual("不一致", item["reviewStatus"])
                persisted = app.get_task(task["id"])
                self.assertEqual("不一致", persisted["files"][0]["review_decisions"][0]["decision"])
                self.assertNotIn("results", persisted["files"][0])
                self.assertNotIn("catalog", persisted["files"][0])
                self.assertNotIn("reconciliation_result", persisted["files"][0])
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)


class Phase2AExcelTests(unittest.TestCase):
    def test_workbook_uses_view_result_rows_and_keeps_sheet_contract(self):
        task = sample_task("c" * 32)
        data = app.EXPORT_SERVICE.export_xlsx(task, "full", {})
        book = load_workbook(io.BytesIO(data))
        expected = [
            "使用说明", "检查汇总", "批次汇总", "扫描目录", "覆盖边界", "解析诊断",
            "候选金额", "数字核对", "异常清单", "合理性分析", "数据提取明细",
            "自动规则", "新华范表参考", "来源定位",
        ]
        self.assertEqual(expected, book.sheetnames)
        numeric = [(row[1].value, row[7].value) for row in book["数字核对"].iter_rows(min_row=2)]
        expected_numeric = [
            ("BS01-合并2024", "负债 + 权益"),
            ("NOTE-1", "主表 - 附注"),
        ]
        self.assertEqual(expected_numeric, numeric)
        self.assertEqual(1, len([row for row in book["合理性分析"].iter_rows(min_row=2)]))

    def test_full_workbook_keeps_fourteen_sheets_when_note_evidence_is_empty(self):
        task = sample_task("d" * 32)
        task["files"][0]["results"] = [item for item in task["files"][0]["results"]
                                       if item["id"] != "NOTE-1"]
        data = app.EXPORT_SERVICE.export_xlsx(task, "full", {})
        book = load_workbook(io.BytesIO(data))
        self.assertEqual(14, len(book.sheetnames))
        for name in ("解析诊断", "候选金额", "数字核对", "合理性分析"):
            self.assertIn(name, book.sheetnames)


if __name__ == "__main__":
    unittest.main()
