import json
import tempfile
import threading
import unittest
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
from unittest.mock import patch

import app
from application.diagnostic_service import diagnostic_log
from audit_core.contracts.results import CheckResult, UnifiedResultEnvelope
from audit_core.extractor.facts import _match_concept
from audit_core.semantics.terminology import TerminologyStore
from openpyxl import load_workbook


DEFAULT = Path(__file__).resolve().parents[1] / "config" / "terminology.default.json"


class TerminologyTests(unittest.TestCase):
    def test_default_knowledge_is_read_only_and_overlay_adds_aliases(self):
        with tempfile.TemporaryDirectory() as folder:
            overlay_path = Path(folder) / "config" / "terminology.overrides.json"
            first = TerminologyStore.load(DEFAULT, overlay_path)
            self.assertEqual(1, first.version)
            self.assertFalse(overlay_path.exists())
            overlay_path.parent.mkdir(parents=True)
            overlay_path.write_text(json.dumps({
                "document_type": "terminology_overlay",
                "schema_version": 1,
                "aliases": {"bs-assets-total": ["用户别名"]},
            }, ensure_ascii=False), encoding="utf-8")
            second = TerminologyStore.load(DEFAULT, overlay_path)
            self.assertIn("用户别名", second.aliases_for("资产总计", "资产负债表"))
            self.assertIsNone(second.warning)
            self.assertEqual(str(overlay_path), second.overlay_path)

    def test_full_snapshot_format_is_ignored_without_automatic_merge(self):
        with tempfile.TemporaryDirectory() as folder:
            overlay_path = Path(folder) / "config" / "terminology.json"
            old = json.loads(DEFAULT.read_text(encoding="utf-8"))
            old["terms"][0]["aliases"].append("旧文件别名")
            old["vocabulary_version"] = "2026.2"
            overlay_path.parent.mkdir(parents=True)
            before = json.dumps(old, ensure_ascii=False)
            overlay_path.write_text(before, encoding="utf-8")
            store = TerminologyStore.load(DEFAULT, overlay_path)
            self.assertTrue(store.warning)
            self.assertIn("terminology_overlay", store.warning)
            self.assertNotIn("旧文件别名", store.aliases_for("资产总计", "资产负债表"))
            self.assertEqual(before, overlay_path.read_text(encoding="utf-8"))
            self.assertEqual(str(DEFAULT), store.base_path)

    def test_invalid_overlay_falls_back_without_overwriting(self):
        with tempfile.TemporaryDirectory() as folder:
            overlay_path = Path(folder) / "terminology.overrides.json"
            broken = '{"document_type":"terminology_overlay","schema_version":99}'
            overlay_path.write_text(broken, encoding="utf-8")
            store = TerminologyStore.load(DEFAULT, overlay_path)
            self.assertTrue(store.warning)
            self.assertTrue(store.aliases_for("资产总计", "资产负债表"))
            self.assertEqual(broken, overlay_path.read_text(encoding="utf-8"))
            self.assertFalse(store.overlay_path)

    def test_overlay_can_disable_and_declare_new_knowledge_terms(self):
        with tempfile.TemporaryDirectory() as folder:
            overlay_path = Path(folder) / "terminology.overrides.json"
            overlay_path.write_text(json.dumps({
                "document_type": "terminology_overlay",
                "schema_version": 1,
                "disabled": ["bs-cash"],
                "terms": [{
                    "id": "custom-cash-pool", "standard_name": "资金池", "category": "asset",
                    "statements": ["资产负债表"], "aliases": ["集中资金"],
                    "industries": [], "value_type": "amount", "enabled": True,
                }],
            }, ensure_ascii=False), encoding="utf-8")
            store = TerminologyStore.load(DEFAULT, overlay_path)
            self.assertIsNone(store.warning)
            self.assertEqual([], store.match("货币资金", "资产负债表"))
            self.assertEqual("custom-cash-pool", store.match("集中资金", "资产负债表")[0]["id"])

    def test_disabled_and_deleted_terms_are_not_used(self):
        data = json.loads(DEFAULT.read_text(encoding="utf-8"))
        data["terms"][0]["enabled"] = False
        data["terms"] = data["terms"][1:]
        store = TerminologyStore(TerminologyStore.validate(data), 1, "test")
        self.assertEqual((), store.aliases_for("资产总计", "资产负债表"))

    def test_rejects_duplicate_ids_unknown_statement_and_missing_fields(self):
        data = json.loads(DEFAULT.read_text(encoding="utf-8"))
        data["terms"].append(dict(data["terms"][0]))
        with self.assertRaisesRegex(ValueError, "重复"):
            TerminologyStore.validate(data)
        data = json.loads(DEFAULT.read_text(encoding="utf-8"))
        data["terms"][0]["statements"] = ["未知报表"]
        with self.assertRaisesRegex(ValueError, "未知报表"):
            TerminologyStore.validate(data)
        data["terms"][0].pop("enabled")
        with self.assertRaisesRegex(ValueError, "必填字段"):
            TerminologyStore.validate(data)

    def test_a4_common_aliases_and_cross_statement_scope(self):
        store = TerminologyStore.load(DEFAULT, Path("/nonexistent/terminology.overrides.json"))
        self.assertEqual("2026.5", store.vocabulary_version)
        cases = {
            "利息收益": "pl-interest-income",
            "税项抵免": "pl-income-tax",
            "保险合约负债": "bs-insurance-contract-liabilities",
            "买入返售证券": "bs-reverse-repo-assets",
            "经营活动现金净额": "cf-operating-net-cash",
            "汇率变动影响": "cf-fx-effect",
            "现金及现金等价物净变动": "cf-cash-net-change",
        }
        for label, concept_id in cases.items():
            with self.subTest(label=label):
                matches = store.match(label)
                self.assertEqual([concept_id], [item["id"] for item in matches])
                self.assertFalse(matches[0]["requires_review"])
        for concept_id in (
            "pl-interest-income", "pl-associate-investment-income",
            "bs-credit-impairment-loss", "pl-other-asset-impairment-loss",
            "pl-asset-impairment-loss",
        ):
            term = next(item for item in store.entries if item["id"] == concept_id)
            self.assertIn("现金流量表", term["statements"])

    def test_default_terminology_has_production_aliases_without_overlay(self):
        store = TerminologyStore.load(DEFAULT, Path("/nonexistent/terminology.overrides.json"))
        cases = {
            "营业收入合计": "pl-revenue",
            "保险服务收入合计": "pl-insurance-revenue",
            "保险服务费用小计": "pl-insurance-service-expense",
            "营业总支出": "pl-operating-expenses",
            "投资活动使用的现金流量净额": "cf-investing-net-cash",
            "现金及现金等价物的年末余额": "cf-ending-cash",
            "现金及现金等价物的年初余额": "cf-beginning-cash",
            "权益法下不可转损益的其他综合收益":
                "pl-oci-equity-method-nonreclassifiable",
            "承保财务损失": "pl-insurance-finance-result",
            "在损益中确认的保险合同金融变动额":
                "pl-insurance-finance-result",
            "现金及现金等价物期末余额": "cf-ending-cash",
            "减：现金及现金等价物期初余额": "cf-beginning-cash",
        }
        for label, concept_id in cases.items():
            with self.subTest(label=label):
                matched_id, _name, _basis, reasons = _match_concept(
                    store, label, "附注", "保险",
                )
                self.assertEqual(concept_id, matched_id)
                self.assertEqual([], reasons)

    def test_default_vocabulary_rejects_duplicate_aliases(self):
        data = json.loads(DEFAULT.read_text(encoding="utf-8"))
        data["terms"][0]["aliases"].append(data["terms"][0]["aliases"][0])
        with self.assertRaisesRegex(ValueError, "aliases 含重复项"):
            TerminologyStore.validate(data)

    def test_a4_insurance_concepts_and_positive_labels(self):
        store = TerminologyStore.load(DEFAULT, Path("/nonexistent/terminology.overrides.json"))
        cases = {
            "保险服务收入": ("pl-insurance-revenue", "利润表"),
            "Insurance revenue保險服務收入": ("pl-insurance-revenue", "利润表"),
            "本期保险服务费用": ("pl-insurance-service-expense", "利润表"),
            "Investment return投資回報": ("pl-investment-return", "利润表"),
            "除税后溢利": ("pl-net-profit", "利润表"),
            "法定存款": ("bs-statutory-deposits", "资产负债表"),
            "Goodwill商譽": ("bs-goodwill", "资产负债表"),
            "现金和现金等价物": ("bs-cash", "资产负债表"),
            "银行借款": ("bs-bank-borrowings", "资产负债表"),
            "股东权益总额": ("bs-equity-total", "资产负债表"),
            "经营活动现金净额": ("cf-operating-net-cash", "现金流量表"),
            "Net cash from operating activities經營業務所產生之現金淨額":
                ("cf-operating-net-cash", "现金流量表"),
        }
        for label, (concept_id, statement) in cases.items():
            with self.subTest(label=label):
                matched_id, _name, _basis, reasons = _match_concept(
                    store, label, statement, "保险",
                )
                self.assertEqual(concept_id, matched_id)
                self.assertEqual([], reasons)
        for concept_id in ("pl-basic-eps", "pl-diluted-eps"):
            term = next(item for item in store.entries if item["id"] == concept_id)
            self.assertEqual("per_share", term["value_type"])
        financial_terms = {
            item["id"]: item["parent_id"]
            for item in store.entries
            if item["id"] in {
                "bs-financial-investments-amortised-cost",
                "bs-trading-financial-assets",
                "bs-other-debt-investments",
                "bs-other-equity-investments",
                "equity-reserves",
            }
        }
        self.assertEqual(
            {
                "bs-financial-investments-amortised-cost": "bs-financial-investments",
                "bs-trading-financial-assets": "bs-financial-investments",
                "bs-other-debt-investments": "bs-financial-investments",
                "bs-other-equity-investments": "bs-financial-investments",
                "equity-reserves": "bs-equity-total",
            },
            financial_terms,
        )

    def test_a4_cash_flow_first_batch_concepts(self):
        store = TerminologyStore.load(DEFAULT, Path("/nonexistent/terminology.overrides.json"))
        cases = {
            "物业及设备折旧": "cf-depreciation-property-equipment",
            "无形资产摊销": "cf-amortization-intangible-assets",
            "使用权资产折旧": "cf-depreciation-right-of-use-assets",
            "投资性房地产重估亏损": "cf-investment-property-revaluation-loss",
            "股利收入": "cf-dividend-income",
            "营运资本变动前经营亏损": "cf-operating-loss-before-working-capital",
            "保险合同资产负债净变动": "cf-change-insurance-contract-assets-liabilities",
            "其他资产净变动": "cf-change-other-assets",
            "金融租赁应收款净变动": "cf-change-finance-lease-receivables",
            "再保险合同资产负债净变动": "cf-change-reinsurance-contract-assets-liabilities",
            "投资合同负债净变动": "cf-change-investment-contract-liabilities",
            "其他应付款及预提费用净变动": "cf-change-other-payables-accruals",
            "经营业务所得现金": "cf-cash-generated-from-operations",
            "支付的所得税": "cf-income-tax-paid",
        }
        for label, concept_id in cases.items():
            with self.subTest(label=label):
                matched_id, _name, _basis, reasons = _match_concept(
                    store, label, "现金流量表", "保险",
                )
                self.assertEqual(concept_id, matched_id)
                self.assertEqual([], reasons)
        delayed = {
            "cf-gain-disposal-associates", "cf-impairment-property-equipment",
            "cf-dividend-paid",
        }
        self.assertFalse(delayed & {item["id"] for item in store.entries})

    def test_export_records_task_vocabulary_and_coverage_explanation(self):
        task = {
            "id": "task-id",
            "terminology_version": 1,
            "terminology_digest": "abc123",
            "warnings": ["configuration warning"],
            "files": [{
                "id": "file-id", "name": "sample.pdf", "status": "failed", "error": "unreadable",
                "result_envelope": UnifiedResultEnvelope(
                    source={"id": "file-id", "name": "sample.pdf", "status": "failed", "error": "unreadable"},
                    metadata={"producer": "data_organizer"},
                ).to_dict(),
            }],
        }
        workbook = load_workbook(BytesIO(app.EXPORT_SERVICE.export_xlsx(task, "full", {})), read_only=True, data_only=True)
        intro = list(workbook["使用说明"].values)
        coverage = list(workbook["覆盖边界"].values)
        self.assertIn(("术语配置版本", 1), intro)
        self.assertIn(("术语配置 SHA-256", "abc123"), intro)
        self.assertEqual("unreadable", coverage[1][4])

    def test_diagnostic_log_lists_generated_checks_without_source_text(self):
        task = {
            "id": "task-id",
            "created": "2026-11-22T10:00:00+08:00",
            "status": "complete",
            "terminology_version": 1,
            "terminology_digest": "abc123",
            "diagnostic_runtime": {"application_version": "1.0.7", "tesseract": {"chi_sim_available": False}},
            "files": [{
                "name": "annual.pdf",
                "status": "done",
                "company": "友邦保险",
                "year": "2025",
                "diagnostics": {"input": {"sha256": "filehash", "page_count": 1, "page_extraction": [{"page": 1, "method": "pdf-text", "text_characters": 120}]}},
                "result_envelope": UnifiedResultEnvelope(
                    source={"id": "source", "name": "annual.pdf", "status": "done"},
                    catalog=[{"name": "资产负债表", "years": ["2025"], "scopes": ["合并"]}],
                    checks=[CheckResult(
                        key="source:BS01-合并2025", kind="numeric_reconciliation",
                        source_id="source", source_name="annual.pdf",
                        category="资产负债表", scope="合并 2025", period="2025",
                        title="BS01", conclusion="一致", confidence=0.9,
                        evidence=[{"page": 1, "text": "客户年报敏感原文"}],
                        display_id="BS01-合并2025",
                    )],
                ).to_dict(),
            }],
        }
        log = diagnostic_log(task, current_version=app.APP_VERSION, generated_at="test")
        self.assertIn("BS01-合并2025", log)
        self.assertIn("chi_sim_available", log)
        self.assertNotIn("客户年报敏感原文", log)

    def test_diagnostic_download_endpoint_serves_task_log(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "TASKS", Path(folder)):
            task_id = "a" * 32
            app.save_task({
                "id": task_id,
                "created": "2026-11-22T10:00:00+08:00",
                "status": "complete",
                "files": [{
                    "name": "annual.pdf", "status": "done",
                    "result_envelope": UnifiedResultEnvelope(
                        source={"id": "source", "name": "annual.pdf", "status": "done"},
                        checks=[CheckResult(
                            key="source:BS01-合并2025", kind="numeric_reconciliation",
                            source_id="source", source_name="annual.pdf", title="BS01",
                            conclusion="一致", display_id="BS01-合并2025",
                        )],
                    ).to_dict(),
                }],
            })
            server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/tasks/{task_id}/diagnostics") as response:
                    payload = response.read().decode("utf-8")
                    self.assertEqual("text/plain; charset=utf-8", response.headers["Content-Type"])
                    self.assertIn("BS01-合并2025", payload)
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
