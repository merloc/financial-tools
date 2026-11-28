import copy
import io
import json
import tempfile
import threading
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from openpyxl import load_workbook

import app
from analysis_engine import analyze
from report_adapters import analyze as analyze_adapted
from migration import legacy_baseline
import launcher
from local_server import LocalHTTPServer, save_port, saved_port
from report_adapters import analyze as analyze_adapted, movement_checks
from note_reconciliation import analyze as analyze_notes


REPORTS = Path(__file__).resolve().parents[1] / "年报"


def sample(pattern, engine):
    path = next(REPORTS.glob(pattern))
    pages = app.extract(path)
    source = {"id": path.stem, "name": path.name}
    return engine(pages, source, app.metadata(path.name, pages)), pages, source


class ReportAdapterTests(unittest.TestCase):
    def test_equal_amounts_at_different_locations_remain_candidates(self):
        import note_reconciliation as notes

        def page(number, raw):
            return {"page": number, "raw": raw, "method": "pdf-text", "confidence": 0.9}

        main = page(1, "货币资金\n8\n140\n120")
        note = "8. 货币资金\n2024年12月31日\n2023年12月31日\n合计\n140\n120"
        section = {"name": "资产负债表", "years": ["2024", "2023"], "scopes": ["合并"], "pages": [main]}
        with patch.object(notes.analysis_engine, "discover", return_value=[section]):
            _, (result,) = analyze_notes([main, page(2, note), page(3, note)],
                                         {"id": "s", "name": "sample.pdf"}, {"company": "新华保险"})
        self.assertEqual("MULTIPLE_AMOUNT_CANDIDATES", result["reason_code"])
        self.assertEqual("NOT_RUN", result["reconciliation_status"])
        self.assertEqual({(2, "140"), (2, "120"), (3, "140"), (3, "120")},
                         {(c["page"], c["value"]) for c in result["candidates"]})
        task = {"id": "sample", "files": [{"name": "sample.pdf", "status": "done", "results": [result]}]}
        book = load_workbook(io.BytesIO(app.EXPORT_SERVICE.export_xlsx(task, "full", {})))
        self.assertEqual(1, book["数字核对"].max_row)
        self.assertEqual(2, book["解析诊断"].max_row)
        self.assertEqual(5, book["候选金额"].max_row)

    def test_comparative_loan_uses_restated_net_balance(self):
        _, results = sample("中国人寿*2024*.pdf", analyze_notes)[0]
        loans = [r for r in results if r["id"].startswith("NOTE-LINK-10-0-") and
                 r["evidence"][0]["label"] == "贷款"]
        self.assertEqual({("合并 2023", "333153", 187), ("公司 2023", "316364", 238)},
                         {(r["scope"], r["calculated"], r["evidence"][1]["page"]) for r in loans})
        self.assertTrue(all(r["evidence"][1]["restated"] and r["evidence"][1]["label"] == "净值" for r in loans))

    def test_xinhua_2025_oci_separates_balance_and_retained_earnings_transfer(self):
        _, results = sample("新华保险*2025*.pdf", analyze_notes)[0]
        oci = [r for r in results if r["id"].startswith("NOTE-LINK-36-0-合并-2025")]
        self.assertEqual({("其他综合收益", "-94260"), ("六、其他综合收益的税后净额", "-12592")},
                         {(r["evidence"][0]["label"], r["calculated"]) for r in oci})
        self.assertTrue(all(r["reconciliation_status"] == "MATCHED" for r in oci))

    def test_an_unadapted_report_has_an_explicit_coverage_status(self):
        catalog, (diagnostic,) = analyze_notes([], {"id": "s", "name": "sample.pdf"}, {"company": "中国人保"})
        self.assertFalse(catalog)
        self.assertEqual("NOT_SUPPORTED_PROFILE", diagnostic["reason_code"])
        self.assertEqual("NOT_RUN", diagnostic["reconciliation_status"])

    def test_note_matching_keeps_real_variance_and_does_not_use_value_to_break_ties(self):
        from note_reconciliation import analysis_engine

        def page(number, raw):
            return {"page": number, "raw": raw, "method": "pdf-text", "confidence": 0.9}

        main = page(1, "货币资金\n8\n140\n120")
        primary = page(2, "8. 货币资金\n2023年12月31日\n2024年12月31日\n合计\n120\n130")
        conflicting = page(3, "8. 货币资金\n2024年12月31日\n2023年12月31日\n合计\n140\n120")
        section = {"name": "资产负债表", "years": ["2024", "2023"], "scopes": ["合并"], "pages": [main]}
        with patch.object(analysis_engine, "discover", return_value=[section]):
            _, linked = analyze_notes([main, primary], {"id": "s", "name": "s.pdf"}, {"company": "新华保险"})
            _, pending = analyze_notes([main, primary, conflicting], {"id": "s", "name": "s.pdf"}, {"company": "新华保险"})
        self.assertEqual([("合并 2024", "130", "不一致"), ("合并 2023", "120", "一致")],
                         [(r["scope"], r["calculated"], r["status"]) for r in linked])
        self.assertEqual(1, len(pending))
        self.assertIn("多个", pending[0]["template_note"])
        self.assertIsNone(pending[0]["calculated"])

    def test_xinhua_2024_note_links_use_net_columns_and_split_company_heading(self):
        _, results = sample("新华保险*2024*.pdf", analyze_notes)[0]
        expected = {
            (54, 1, "公司"): (253, ("34378", "19614")),
            (54, 2, "公司"): (254, ("6014", "12974")),
            (9, 0, "合并"): (189, ("8844", "13529")),
            (10, 0, "合并"): (192, ("282458", "255984")),
        }
        for (note, child, scope), (page, values) in expected.items():
            with self.subTest(note=note, child=child, scope=scope):
                links = [r for r in results if r["id"].startswith(f"NOTE-LINK-{note}-{child}-{scope}-") and r["evidence"][0]["page"] == 117]
                self.assertEqual(
                    [(f"{scope} {year}", value, value, "一致", page) for year, value in zip(("2024", "2023"), values)],
                    [(r["scope"], r["calculated"], r["disclosed"], r["status"], r["evidence"][1]["page"]) for r in links],
                )
                self.assertFalse(any(r["id"].startswith(f"NOTE-PENDING-{note}-{child}-{scope}-117-") for r in results))

    def test_xinhua_2024_note_amount_coverage_and_source_columns(self):
        _, results = sample("新华保险*2024*.pdf", analyze_notes)[0]
        links = [r for r in results if r["id"].startswith("NOTE-LINK-")]
        self.assertEqual(124, len(links))
        self.assertFalse([r for r in results if r["id"].startswith("NOTE-PENDING-")])
        # A wrong column or a fallback attributed to the cited note can return
        # the right status accidentally. Check the actual values and PDF pages.
        cases = {
            ("合并", "保险合同负债"): ((197, "1366090"), (198, "1146497")),
            ("合并", "分出再保险合同资产"): ((203, "10812"), (204, "9802")),
            ("合并", "存出资本保证金"): ((214, "1807"), (214, "1784")),
            ("合并", "固定资产"): ((217, "15651"), (218, "15979")),
            ("合并", "在建工程"): ((219, "2339"), (219, "2039")),
            ("合并", "递延所得税资产"): ((223, "19678"), (223, "10709")),
            ("合并", "递延所得税负债"): ((223, "-200"), (223, "-56")),
            ("合并", "应付职工薪酬"): ((229, "5315"), (230, "3915")),
            ("合并", "其他综合收益"): ((235, "-81803"), (236, "-51093")),
            ("合并", "六、其他综合收益的税后净额"): ((235, "-30710"), (236, "-14575")),
            ("合并", "盈余公积"): ((121, "25039"), (122, "21721")),
            ("合并", "未分配利润"): ((121, "108176"), (122, "92124")),
            ("合并", "其中：对 联营企业和合营企业的投资收益"): ((238, "528"), (238, "-639")),
            ("合并", "承保财务损失"): ((251, "-61185"), (252, "-26800")),
            ("合并", "经营活动产生的现金流量净额"): ((247, "96290"), (247, "91548")),
            ("公司", "五、现金及现金等价物净增加额"): ((257, "14764"), (257, "4588")),
        }
        indexed = {(r["scope"], r["evidence"][0]["label"]): r for r in links}
        for (scope, label), expected in cases.items():
            with self.subTest(scope=scope, label=label):
                actual = [indexed[(f"{scope} {year}", label)] for year in ("2024", "2023")]
                self.assertEqual(expected, tuple((r["evidence"][1]["page"], r["calculated"]) for r in actual))
        fallback = [r for r in links if "改用" in r["template_note"]]
        self.assertEqual(8, len(fallback))
        self.assertEqual({"合并股东权益变动表", "分部信息"}, {r["evidence"][1]["table"] for r in fallback})

    def test_company_detection_uses_document_text_and_unknowns_do_not_use_xinhua_rules(self):
        pages = [{"page": 1, "text": "友邦保险控股有限公司\n2025年年度报告", "raw": "", "confidence": 0.9, "method": "ocr"}]
        meta = app.metadata("annual-report.pdf", pages)
        self.assertEqual("友邦保险", meta["company"])
        self.assertEqual("2025", meta["year"])
        self.assertIs(analyze_adapted, legacy_baseline.engine_for_company(meta["company"]))
        self.assertIsNone(legacy_baseline.engine_for_company("Example Holdings"))

    def test_ocr_text_is_used_when_pdf_raw_text_is_empty(self):
        pages = [{"page": 1, "text": "合并及公司资产负债表\n2025年\n2024年", "raw": "", "confidence": 0.9, "method": "ocr"}]
        self.assertEqual(["资产负债表"], [section["name"] for section in analyze(pages, {"id": "x", "name": "x.pdf"}, {"company": "新华保险"})[0]])

    def test_note_links_and_internal_totals_for_three_report_formats(self):
        cases = (
            ("新华保险*2025*.pdf", "新华保险", "42923", "附注8"),
            ("中国人寿*2025*.pdf", "中国人寿", "143319", "附注1"),
            ("友邦保险*2025*.pdf", "友邦保险", "9609", "附注22"),
        )
        for pattern, company, expected, note_id in cases:
            with self.subTest(company=company):
                path = next(REPORTS.glob(pattern))
                pages = app.extract(path)
                source = {"id": path.stem, "name": path.name}
                catalog, results = analyze_notes(pages, source, app.metadata(path.name, pages))
                linked = [r for r in results if r["engine"] == "附注主表核对" and note_id in r["description"] and expected in (r["calculated"], r["disclosed"])]
                self.assertTrue(linked, [(r["description"], r["calculated"], r["disclosed"]) for r in results])
                self.assertTrue(all(r["status"] == "一致" for r in linked))
                self.assertTrue(any(note_id in item["name"] for item in catalog))

        path = next(REPORTS.glob("新华保险*2025*.pdf"))
        pages = app.extract(path)
        _, results = analyze_notes(pages, {"id": "xinhua", "name": path.name}, app.metadata(path.name, pages))
        xinhua_sums = [r for r in results if r["engine"] == "附注内部勾稽" and r["id"].startswith(("NOTE-SUM-8-", "NOTE-SUM-56-1-"))]
        self.assertEqual({"42923", "38461", "39397", "34378"}, {r["calculated"] for r in xinhua_sums})
        self.assertTrue(all(r["status"] == "一致" for r in xinhua_sums))

    def test_existing_service_must_match_application_version(self):
        response = {"application": "annual-check-workbench", "status": "ready", "version": "1.0.2"}
        with patch.object(launcher.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(response).encode())):
            self.assertTrue(launcher.existing_workbench(1234, "1.0.2"))
        with patch.object(launcher.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(response).encode())):
            self.assertFalse(launcher.existing_workbench(1234, "1.0.1"))

    def test_local_servers_cannot_share_a_port(self):
        server = LocalHTTPServer(("127.0.0.1", 0), app.Handler)
        try:
            with self.assertRaises(OSError):
                LocalHTTPServer(("127.0.0.1", server.server_address[1]), app.Handler)
        finally:
            server.server_close()

    def test_saved_service_port_is_scoped_by_version(self):
        with tempfile.TemporaryDirectory() as directory:
            save_port("1.0.2", 8766, Path(directory))
            self.assertEqual(8766, saved_port("1.0.2", Path(directory)))
            self.assertIsNone(saved_port("1.0.1", Path(directory)))

    def test_analysis_can_be_closed_and_reopened_without_deleting_results(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "TASKS", Path(directory)):
            task = {"id": "a" * 32, "created": "2026-11-21T10:00:00", "updated": "2026-11-21T10:00:00", "status": "complete", "files": [{"id": "f", "name": "report.pdf", "status": "done", "results": [{"id": "r", "status": "一致"}]}]}
            app.save_task(task)
            processing = dict(task, id="b" * 32, status="processing")
            app.save_task(processing)
            with self.assertRaises(ValueError):
                app.set_task_closed(processing["id"], True)
            server = LocalHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                request = Request(base + "/api/tasks/" + task["id"] + "/close", data=b"", method="POST")
                with urlopen(request) as response:
                    self.assertTrue(json.load(response)["closed"])
                with urlopen(base + "/api/tasks") as response:
                    listed = {item["id"]: item for item in json.load(response)}
                    self.assertTrue(listed[task["id"]]["closed"])
                request = Request(base + "/api/tasks/" + task["id"] + "/reopen", data=b"", method="POST")
                with urlopen(request) as response:
                    self.assertFalse(json.load(response)["closed"])
                restored = app.get_task(task["id"])
                self.assertEqual("r", restored["files"][0]["results"][0]["id"])
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)

    def test_xinhua_comparative_columns(self):
        for year, expected in (("2024", {"2024", "2023"}), ("2025", {"2025", "2024"})):
            with self.subTest(year=year):
                (catalog, results), _, _ = sample(f"新华保险*{year}*.pdf", analyze)
                core = [result for result in results if result["engine"] == "自动筛查"]
                legacy = [result for result in core if not result["id"].startswith(("BS06", "PL06", "PL07"))]
                movement = [result for result in results if result["engine"] == "同比变动筛查"]
                self.assertEqual(40, len(legacy))
                equity = [result for result in core if result["id"].startswith("BS06")]
                self.assertTrue(equity)
                self.assertTrue(all(result["status"] == "一致" for result in equity), [(r["id"], r["arithmetic_difference"]) for r in equity])
                self.assertTrue(movement)
                self.assertTrue(all(result["status"] == "待人工复核" for result in movement))
                self.assertEqual(expected, set(catalog[0]["years"]))
                self.assertTrue(all(result["status"] == "一致" for result in legacy))

    def test_china_life_separate_scopes_and_restated_opening(self):
        for year, expected_count in (("2024", 56), ("2025", 34)):
            with self.subTest(year=year):
                (catalog, results), _, _ = sample(f"中国人寿*{year}*.pdf", analyze_adapted)
                core = [result for result in results if result["engine"] == "自动筛查"]
                legacy = [result for result in core if not result["id"].startswith(("BS06", "PL06", "PL07"))]
                movement = [result for result in results if result["engine"] == "同比变动筛查"]
                self.assertEqual(expected_count, len(legacy))
                equity = [result for result in core if result["id"].startswith("BS06")]
                self.assertTrue(equity)
                self.assertTrue(all(result["status"] == "一致" for result in equity), [(r["id"], r["arithmetic_difference"]) for r in equity])
                self.assertTrue(movement)
                self.assertTrue(all(result["status"] == "待人工复核" for result in movement))
                self.assertEqual({"合并", "公司"}, {c["scopes"][0] for c in catalog})
                self.assertTrue(all(result["status"] == "一致" for result in legacy))
                if year == "2024":
                    self.assertIn("2022年初", catalog[0]["years"])

    def test_aia_main_statements_and_evidence(self):
        (catalog, results), pages, _ = sample("友邦保险*.pdf", analyze_adapted)
        core = [result for result in results if result["engine"] == "自动筛查"]
        legacy = [result for result in core if not result["id"].startswith(("BS06", "PL06", "PL07"))]
        movement = [result for result in results if result["engine"] == "同比变动筛查"]
        self.assertEqual(28, len(legacy))
        self.assertTrue(movement)
        self.assertEqual([64, 65, 66, 68, 70, 72], [item["pages"][0] for item in catalog])
        self.assertEqual({"2025", "2024"}, set(catalog[0]["years"]))
        self.assertTrue(all(result["status"] == "一致" for result in legacy))
        self.assertTrue(all(result["status"] == "待人工复核" for result in movement))
        self.assertTrue(all(result["currency"] == "美元" for result in results))
        by_category = {item["name"]: set(item["pages"]) for item in catalog}
        for result in results:
            self.assertTrue(all(hit["page"] in by_category[result["category"]] for hit in result["evidence"]))
        self.assertEqual(271, len(pages))

        _, note_results = analyze_notes(pages, {"id": "aia-notes", "name": "aia.pdf"}, {"company": "友邦保险"})
        note_links = [result for result in note_results if result["engine"] == "附注主表核对"]
        pending = [result for result in note_results if result["engine"] == "附注配对待确认"]
        self.assertTrue(note_links)
        for result in note_links:
            main, note = result["evidence"]
            self.assertGreater(note["page"], main["page"])
        cash_links = [r for r in note_links if r["id"].startswith("NOTE-LINK-22-0-") and r["evidence"][0]["page"] == 66]
        self.assertEqual({("9609", "9609", 154), ("8101", "8101", 154)},
                         {(r["calculated"], r["disclosed"], r["evidence"][1]["page"]) for r in cash_links})
        self.assertGreater(len(pending), 0)
        for statement in ("资产负债表", "收入表", "现金流量表"):
            with self.subTest(statement=statement):
                represented = [result for result in (*note_links, *pending) if any(hit.get("table") == statement for hit in result["evidence"])]
                self.assertTrue(represented)
        self.assertEqual(len(note_results), len({result["id"] for result in note_results}))

    def test_changed_disclosure_is_reported(self):
        (catalog, results), pages, source = sample("友邦保险*.pdf", analyze_adapted)
        changed = copy.deepcopy(pages)
        statement = changed[66]
        statement["raw"] = statement["raw"].replace("總負債及權益\n345,423", "總負債及權益\n345,400")
        _, changed_results = analyze_adapted(changed, source, app.metadata(source["name"], changed))
        before = next(result for result in results if result["id"] == "BS02-合并2025")
        after = next(result for result in changed_results if result["id"] == "BS02-合并2025")
        self.assertEqual("一致", before["status"])
        self.assertEqual("不一致", after["status"])
        self.assertEqual("-23", after["arithmetic_difference"])

    def test_movement_screen_requires_more_than_one_hundred_percent(self):
        columns = [{"scope": "合并", "period": "2025"}, {"scope": "合并", "period": "2024"}]
        for current, expected in ((200, 0), (201, 1)):
            with self.subTest(current=current):
                section = {"name": "利润表", "pages": [{"page": 1, "raw": f"营业收入\n{current}\n100", "text": "", "confidence": 0.9, "method": "pdf-text"}]}
                results = movement_checks(section, {"id": "test", "name": "test.pdf"}, columns)
                self.assertEqual(expected, len(results))
                if results:
                    self.assertEqual("待人工复核", results[0]["status"])
                    self.assertEqual("101.0%", results[0]["calculated"])
                    self.assertIn("超过 100%", results[0]["description"])
                    self.assertEqual(["201", "100"], [item["value"] for item in results[0]["evidence"]])

    def test_reasonableness_keeps_comparable_pairs_and_exports_separately(self):
        columns = [
            {"scope": "合并", "period": "2024"}, {"scope": "合并", "period": "2025"},
            {"scope": "公司", "period": "2025"}, {"scope": "公司", "period": "2024"},
        ]
        page = {
            "page": 1, "raw": "无变动\n90\n90\n90\n90\n投资收益\n41/56(5)\n100\n(101)\n不适用\n50\n零基数\n0\n201\n0\n0",
            "confidence": 0.95, "method": "pdf-text",
        }
        source = {"id": "test", "name": "test.pdf", "status": "done"}
        movement, = movement_checks({"name": "利润表", "pages": [page]}, source, columns)
        self.assertEqual("-201.0%", movement["calculated"])
        self.assertEqual(["投资收益", "投资收益"], [hit["label"] for hit in movement["evidence"]])
        self.assertEqual(["2025", "2024"], [hit["period"] for hit in movement["evidence"]])
        number = {**movement, "id": "PL01", "engine": "自动筛查", "description": "利润合计"}
        task = {"id": "test", "files": [{**source, "results": [number, movement]}]}
        full = load_workbook(io.BytesIO(app.EXPORT_SERVICE.export_xlsx(task, "full", {})))
        self.assertEqual(["PL01"], [row[1] for row in list(full["数字核对"].values)[1:]])
        self.assertEqual(("2025", "(101)", "2024", "100", "-201.0%"), list(full["合理性分析"].values)[1][7:12])
        for section, expected, absent in (
            ("reasonableness", "合理性分析", "数字核对"), ("reconciliation", "数字核对", "合理性分析"),
        ):
            with self.subTest(section=section):
                query = {"section": [section]}
                self.assertEqual(1, len(legacy_baseline.filtered(task, query)))
                workbook = load_workbook(io.BytesIO(app.EXPORT_SERVICE.export_xlsx(task, "filtered", query)))
                self.assertIn(expected, workbook.sheetnames)
                self.assertNotIn(absent, workbook.sheetnames)

    def test_profit_statement_split_and_other_comprehensive_income(self):
        page = {
            "page": 1,
            "raw": "2025年度合并利润表\n2025年\n2024年\n五、净利润\n100\n80\n持续经营净利润\n70\n60\n终止经营净利润\n30\n20\n七、其他综合收益的税后净额\n15\n12\n以后将重分类进损益的其他综合收益\n10\n8\n以后不能重分类进损益的其他综合收益\n5\n4",
            "text": "",
            "confidence": 0.95,
            "method": "pdf-text",
        }
        catalog, results = analyze_adapted([page], {"id": "synthetic", "name": "中国人寿2025.pdf"}, {"company": "中国人寿"})
        by_id = {result["id"]: result for result in results}
        self.assertIn("PL06-合并2025", by_id, f"catalog: {catalog}; generated ids: {list(by_id)}")
        self.assertEqual("一致", by_id["PL06-合并2025"]["status"])
        self.assertEqual("一致", by_id["PL07-合并2025"]["status"])


if __name__ == "__main__":
    unittest.main()
