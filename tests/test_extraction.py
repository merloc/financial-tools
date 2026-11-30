import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app
import pymupdf as fitz
from migration import legacy_baseline
from presentation.extraction_export import export_task_extraction
from docx import Document
from audit_core import TerminologyStore
from audit_core.extraction.amounts import parse_amount
from audit_core.extraction.document import (
    extract_docx, extract_document, tesseract_runtime, _ocr_language, _ocr_page,
    _unique_image_regions,
)
from audit_core.extraction.pipeline import ExtractionPipeline, _note_reference_coverage
from audit_core.extraction.navigation import NavigationPolicy, locate_report, recover_target_pages, parse_toc_page
from report_profiles import detect_company, money_defaults_for_company, profile_for_company
from local_server import LocalHTTPServer
from audit_core.extraction.structure import detect_sections
from audit_core.extraction.layout import discover_candidates, region_name
from audit_core.extraction.quality import assess_candidate
from audit_core.extraction.relations import evaluate_relations
from audit_core.extraction.pipeline import extract_records


ROOT = Path(__file__).resolve().parents[1]


class ExtractionTests(unittest.TestCase):
    def test_pdf_extraction_reports_page_level_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "progress.pdf"
            document = fitz.open()
            for _ in range(3):
                page = document.new_page()
                page.insert_text((72, 72), "Annual financial table 2024 " * 8)
            document.save(path)
            document.close()
            calls = []
            pages = extract_document(path, progress_callback=lambda done, total: calls.append((done, total)))
        self.assertEqual(3, len(pages))
        self.assertEqual([(1, 3), (2, 3), (3, 3)], calls)

    def test_repeated_image_signatures_skip_duplicate_ocr_regions(self):
        candidates = [
            ("first", (100, 50, 80, 3, 8, "png")),
            ("duplicate", (100, 50, 80, 3, 8, "png")),
            ("new", (120, 60, 90, 3, 8, "jpg")),
        ]
        selected, skipped = _unique_image_regions(candidates, set())
        self.assertEqual(["first", "new"], selected)
        self.assertEqual(["duplicate"], skipped)

    def test_region_name_uses_local_caption_or_section(self):
        cases = [
            ("四、财务摘要\n(一 ) 主要 会 计数据\n单位：元", "所在小节 · 主要会计数据"),
            ("财务报表附注\n下表列明本年度营业收入情况：\n项目", "表前说明 · 下表列明本年度营业收入情况"),
            ("对于分出的保险合同，相关金额调\n节表如下：", "表前说明 · 对于分出的保险合同，相关金额调节表如下"),
            ("页次\n已审财务报表\n合并资产负债表\n合并利润表", "财务报表目录"),
            ("项目\n客户情况表\n100", "表名待确认"),
        ]
        for raw_text, expected in cases:
            with self.subTest(raw_text=raw_text):
                self.assertEqual(expected, region_name({"raw_text": raw_text}))

    def test_amount_parser_keeps_dash_and_parentheses_distinct(self):
        self.assertEqual("-12.5", str(parse_amount("(12.5)")[0]))
        self.assertEqual("dash", parse_amount("－")[1])
        self.assertEqual("missing", parse_amount("/")[1])

    def test_statement_headers_bind_scope_and_period_in_order(self):
        pages = [{
            "page": 7,
            "raw": "合并及公司资产负债表\n2024年\n2023年\n合并\n公司\n单位：百万元\n资产\n货币资金\n1\n2\n3\n4",
            "text": "合并及公司资产负债表",
            "method": "pdf-text",
            "confidence": 0.9,
        }]
        sections = detect_sections(pages)
        self.assertEqual(1, len(sections))
        self.assertEqual([("合并", "2024"), ("合并", "2023"), ("母公司", "2024"), ("母公司", "2023")], [(c["scope"], c["period"]) for c in sections[0].columns])

    def test_json_vocabulary_can_add_alias_without_python_change(self):
        with tempfile.TemporaryDirectory() as folder:
            overlay = Path(folder) / "terminology.overrides.json"
            overlay.write_text(json.dumps({
                "document_type": "terminology_overlay",
                "schema_version": 1,
                "terms": [{
                    "id": "test-cash", "standard_name": "测试现金", "category": "asset",
                    "statements": ["资产负债表"], "aliases": ["内部现金"],
                    "industries": [], "value_type": "amount", "enabled": True,
                }],
            }, ensure_ascii=False), encoding="utf-8")
            store = TerminologyStore.load(ROOT / "config" / "terminology.default.json", overlay)
            self.assertEqual("测试现金", store.match("内部现金", "资产负债表")[0]["standard_name"])

    def test_visual_candidate_survives_missing_amount_and_single_period(self):
        page = {"page": 4, "raw": "资产负债表\n2024年\n单位：元\n陌生科目\n其他科目\n更多科目\n项目说明",
                "text": "", "method": "pdf-text", "confidence": 0.9,
                "visual_tables": [{"horizontal": 5, "vertical": 3}], "width": 500, "height": 700}
        candidates = discover_candidates([page])
        self.assertEqual(1, len(candidates))
        assess_candidate(candidates[0], page)
        self.assertIn("possible_missing_numbers", candidates[0].issues)

    def test_generic_relation_requires_complete_matching_evidence(self):
        base = {"statement": "资产负债表", "period": "2024", "scope": "合并", "currency": "人民币", "unit": "元", "status": "extracted"}
        rows = [{**base, "id": concept, "standard_concept": concept, "normalized_value": value, "raw_amount": value}
                for concept, value in zip(("资产总计", "负债合计", "股东权益合计"), ("100", "60", "40"))]
        self.assertEqual("consistent", evaluate_relations(rows, [])[0]["status"])
        self.assertEqual("not_applicable", evaluate_relations(rows[:2], [rows[2]])[0]["status"])
        self.assertEqual("not_applicable", evaluate_relations([], [], [{"name": "资产负债表"}])[0]["status"])

    def test_generic_relation_result_retains_source_evidence(self):
        record = {"id": "row-1", "page": 6, "method": "pdf-text", "confidence": 0.9,
                  "standard_concept": "资产总计", "raw_amount": "100", "period": "2024",
                  "statement": "资产负债表", "evidence": {"text": "资产总计 100"}}
        relation = {"relation": "资产=负债+权益", "status": "consistent", "period": "2024",
                    "scope": "合并", "currency": "人民币", "unit": "元", "difference": "0",
                    "evidence": [{"id": "row-1"}]}
        result = legacy_baseline.generic_relation_result(relation, {"extractions": [record], "pending_items": []},
                                             {"id": "source", "name": "report.pdf"})
        self.assertEqual("一致", result["status"])
        self.assertEqual(6, result["evidence"][0]["page"])

    def test_unknown_document_keeps_unmatched_cells_without_company_or_year(self):
        pages = [{"page": 2, "raw": "项目\n新业务指标\n123\n另一个指标\n456\n第三指标\n789",
                  "text": "", "method": "pdf-text", "confidence": 0.9, "visual_tables": [{"horizontal": 4, "vertical": 2}],
                  "width": 500, "height": 700}]
        result = ExtractionPipeline(None).run(Path("unseen.docx"), {"id": "unseen", "name": "unseen.docx"}, {}, pages=pages)
        self.assertEqual(1, result["quality_report"]["candidates_found"])
        self.assertTrue(any(row["label"] == "新业务指标" for row in result["candidate_regions"][0]["table_rows"]))
        self.assertEqual([], result["relations"])

    def test_docx_keeps_paragraph_and_table_source_order(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.docx"
            document = Document()
            document.add_paragraph("报表标题")
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "新科目"
            table.cell(0, 1).text = "123"
            document.add_paragraph("表后说明")
            document.save(path)
            nodes = extract_docx(path)
        self.assertEqual(["paragraph", "table_row", "paragraph"], [node["node_type"] for node in nodes])
        self.assertEqual("table:0/row:0", nodes[1]["location"])

    def test_ocr_selects_simplified_traditional_and_mixed_models(self):
        languages = {"chi_sim", "chi_tra", "eng"}
        self.assertEqual("chi_sim+eng", _ocr_language("合并资产负债表", languages))
        self.assertEqual("chi_tra+eng", _ocr_language("合併資產負債表", languages))
        self.assertEqual("chi_sim+chi_tra+eng", _ocr_language("2025 annual report", languages))

    def test_ocr_uses_installed_tessdata_and_tsv_config(self):
        class Page:
            def get_pixmap(self, **_kwargs):
                return self

            def tobytes(self, _format):
                return b"image"

        tsv = b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t0\t0\t20\t10\t95\t\xe8\xb3\x87\xe7\x94\xa2\n"
        with patch("audit_core.extraction.document.tesseract_runtime", return_value=("tesseract.exe", "C:/tessdata", {"chi_tra", "eng"})), \
             patch("audit_core.extraction.document.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = tsv
            text, confidence, method, words = _ocr_page(Page(), hint="資產")
        self.assertEqual("資產", text)
        self.assertEqual(0.95, confidence)
        self.assertEqual("ocr", method)
        self.assertEqual(1, len(words))
        self.assertEqual(["tesseract.exe", "stdin", "stdout", "--tessdata-dir", "C:/tessdata", "-l", "chi_tra+eng", "tsv"], run.call_args.args[0])


    def test_extra_numeric_tokens_cannot_be_auto_accepted_as_amount_columns(self):
        page = {"page": 1, "raw": "财务报告\n合并资产负债表\n2024年\n2023年\n单位：元\n资产\n货币资金\n8\n54\n1\n38,461\n21,808\n34,378\n19,614",
                "text": "", "method": "pdf-text", "confidence": 0.95, "visual_tables": []}
        with tempfile.TemporaryDirectory() as folder:
            store = TerminologyStore.load(ROOT / "config" / "terminology.default.json", Path(folder) / "terms.json")
            result = ExtractionPipeline(store).run(Path("fixture.docx"), {"id": "fixture", "name": "fixture.docx"}, {}, pages=[page])
        self.assertFalse(any(record["raw_subject"] == "货币资金" for record in result["extractions"]))
        self.assertTrue(any("column_alignment_uncertain" in record["pending_reasons"] for record in result["pending_items"]))

    def test_pending_export_is_json_and_excludes_reviewed_records(self):
        task = {
            "id": "task-1",
            "files": [{"pending_items": [
                {"id": "pending", "source_id": "source-1", "status": "review_required"},
                {"id": "confirmed", "source_id": "source-1", "status": "confirmed"},
            ]}],
        }
        payload = export_task_extraction(task, "pending-json")
        exported = json.loads(payload.decode("utf-8"))
        self.assertTrue(exported["pending"])
        self.assertEqual("extraction-1", exported["pipeline_version"])
        self.assertIn("terminology", exported)
        self.assertEqual(["pending"], [record["id"] for record in exported["records"]])

    def test_xinhua_2024_integration_has_main_statements_and_evidence(self):
        path = next((ROOT / "年报").glob("新华保险*2024*.pdf"))
        with tempfile.TemporaryDirectory() as folder:
            store = TerminologyStore.load(ROOT / "config" / "terminology.default.json", Path(folder) / "terminology.json")
            result = ExtractionPipeline(store).run(path, {"id": "xinhua-2024", "name": path.name}, {"company": "新华保险", "year": "2024"})
        names = [item["name"] for item in result["catalog"]]
        self.assertTrue({"资产负债表", "利润表", "现金流量表"}.issubset(names))
        records = result["extractions"] + result["pending_items"]
        self.assertGreater(len(records), 100)
        self.assertGreater(len(result["pending_items"]), 0)
        self.assertTrue(all(record["raw_amount"] and record["evidence"]["page"] for record in records))
        balance = next(item for item in result["catalog"] if item["name"] == "资产负债表")
        self.assertEqual(["合并", "2024"], [balance["columns"][0]["scope"], balance["columns"][0]["period"]])

    def test_toc_parser_pairs_left_titles_with_right_page_numbers(self):
        page = {
            "page": 4, "width": 595, "height": 842, "method": "pdf-text", "confidence": 0.9,
            "words": [
                {"text": "目录", "bbox": [280, 145, 330, 160]},
                {"text": "财务报告", "bbox": [70, 210, 150, 226]},
                {"text": "释义", "bbox": [70, 235, 100, 250]},
            ],
            "ocr_alternative": {"confidence": 0.95, "method": "ocr", "words": [
                {"text": "119", "bbox": [518, 211, 535, 225], "line": ["1"], "confidence": 0.95},
                {"text": "5", "bbox": [518, 236, 525, 249], "line": ["2"], "confidence": 0.95},
            ]},
        }
        entries = parse_toc_page(page)
        self.assertEqual([("财务报告", 119), ("释义", 5)], [(item["title"], item["printed_page"]) for item in entries[-2:]])

    @unittest.skipUnless(tesseract_runtime()[0], "PICC navigation acceptance requires local Tesseract")
    def test_picc_toc_navigation_and_balance_ocr_recover_relations(self):
        path = next((ROOT / "年报").glob("中国人保*2025*.pdf"))
        pages = extract_document(path)
        import pymupdf as fitz
        with fitz.open(path) as document:
            navigation = locate_report(pages, document=document)
            self.assertEqual([4, 120], navigation["toc_pages"])
            self.assertEqual(4, navigation["main_toc_page"])
            self.assertEqual(120, navigation["detailed_toc_page"])
            self.assertEqual(119, navigation["financial_entry"]["printed_page"])
            ranges = {item["name"]: (item["pdf_start_page"], item["pdf_end_page"]) for item in navigation["targets"]}
            self.assertEqual({
                "资产负债表": (127, 129), "利润表": (130, 132),
                "股东权益变动表": (133, 135), "现金流量表": (136, 138),
                "附注": (139, 275), "补充资料": (276, 278),
            }, ranges)
            recovery = recover_target_pages(pages, navigation["targets"], document=document, max_attempts=3)
        self.assertEqual([127, 128, 129], recovery["attempted_pages"])
        with tempfile.TemporaryDirectory() as folder:
            store = TerminologyStore.load(ROOT / "config" / "terminology.default.json", Path(folder) / "terms.json")
            catalog, records, pending = extract_records(
                pages, {"id": "picc", "name": path.name},
                {"company": "中国人保", "year": "2025"}, store, []
            )
        relations = evaluate_relations(records, pending, catalog)
        balance = next(item for item in relations if item["rule_id"] == "BS01"
                       and item["period"] == "2025" and item["scope"] == "合并")
        self.assertEqual("consistent", balance["status"])
        self.assertEqual(3, len(balance["evidence"]))
        self.assertTrue({127, 128}.issubset({item["page"] for item in balance["evidence"]}))

    def test_generic_relations_cover_profit_and_cash_statement_and_pending_ocr(self):
        base = {"currency": "人民币", "unit": "百万元", "scope": "合并", "period": "2025", "status": "extracted", "method": "pdf-text", "confidence": 0.95}
        profit = [
            {**base, "id": "np", "statement": "利润表", "standard_concept": "五、净利润", "normalized_value": "100", "raw_amount": "100"},
            {**base, "id": "tp", "statement": "利润表", "standard_concept": "利润总额", "normalized_value": "130", "raw_amount": "130"},
            {**base, "id": "tax", "statement": "利润表", "standard_concept": "所得税费用", "normalized_value": "30", "raw_amount": "30"},
        ]
        cash = [
            {**base, "id": "end", "statement": "现金流量表", "standard_concept": "六、年末现金及现金等价物余额", "normalized_value": "120", "raw_amount": "120"},
            {**base, "id": "begin", "statement": "现金流量表", "standard_concept": "加：年初现金及现金等价物余额", "normalized_value": "100", "raw_amount": "100"},
            {**base, "id": "change", "statement": "现金流量表", "standard_concept": "五、现金及现金等价物净增加额", "normalized_value": "20", "raw_amount": "20"},
        ]
        relations = evaluate_relations(profit + cash, [], [{"name": "利润表"}, {"name": "现金流量表"}])
        self.assertEqual("consistent", next(item for item in relations if item["rule_id"] == "PL01")["status"])
        self.assertEqual("consistent", next(item for item in relations if item["rule_id"] == "CF05")["status"])
        for item in profit:
            item["method"] = "target-ocr"
        profit[2]["normalized_value"] = "-30"
        rel = next(item for item in evaluate_relations(profit, [], [{"name": "利润表"}]) if item["rule_id"] == "PL01")
        self.assertEqual("not_applicable", rel["status"])
        self.assertIn("OCR", rel["reasons"][0])

    def test_note_reference_coverage_is_explicitly_pending(self):
        coverage = _note_reference_coverage([
            {"id": "a", "statement": "资产负债表", "note_reference": "24", "page": 127},
            {"id": "b", "statement": "现金流量表", "note_reference": "24", "page": 136},
            {"id": "c", "statement": "利润表", "note_reference": "13", "page": 132},
        ], [])
        self.assertEqual(2, coverage["reference_count"])
        self.assertEqual({"pending_manual_review"}, {item["status"] for item in coverage["references"]})
        self.assertEqual(2, len(next(item for item in coverage["references"] if item["note_reference"] == "24")["record_ids"]))


    def test_navigation_policy_exposes_layout_and_ocr_budgets(self):
        policy = NavigationPolicy(toc_ocr_budget=0, target_ocr_budget=2, page_number_column_ratio=0.6)
        calls = []
        page = {"page": 1, "width": 500, "height": 700, "raw": "目录", "text": "目录",
                "words": [], "method": "pdf-text", "confidence": 0.9}
        navigation = locate_report([page], ocr_page=lambda number: calls.append(number) or ("", 0, "ocr", []), policy=policy)
        self.assertEqual([], navigation["ocr"]["toc_attempted_pages"])
        self.assertEqual([], calls)

    def test_issuer_detection_and_money_defaults_are_registry_driven(self):
        detected = detect_company("年度报告.pdf", "本公司为友邦保险控股有限公司")
        self.assertEqual("友邦保险", detected)
        profile = profile_for_company("AIA Group Limited")
        self.assertEqual("structured_adapter", profile.engine)
        self.assertEqual(("美元", "百万美元"), money_defaults_for_company("友邦保险"))
        self.assertIsNone(profile_for_company("未注册发行人"))

    def test_export_money_defaults_prefer_catalog_evidence_over_company_name(self):
        source = {"company": "未注册发行人", "catalog": [{"name": "资产负债表", "currency": "港币", "unit": "百万元"}]}
        self.assertEqual(("港币", "百万元"), legacy_baseline.source_money_defaults(source, "资产负债表"))
        source = {"company": "未注册发行人", "catalog": []}
        self.assertEqual(("", ""), legacy_baseline.source_money_defaults(source, "资产负债表"))
        source = {"company": "新华保险", "catalog": []}
        self.assertEqual(("人民币", "百万元"), legacy_baseline.source_money_defaults(source, "资产负债表"))


    def test_upload_defaults_to_reconciliation_and_allows_explicit_acquisition(self):
        self.assertEqual("reconciliation", app.upload_task_stage({}))
        self.assertEqual("reconciliation", app.upload_task_stage({"mode": ["audit"]}))
        self.assertEqual("extraction", app.upload_task_stage({"mode": ["extraction"]}))
        self.assertEqual("extraction", app.upload_task_stage({"mode": ["data-only"]}))


    def test_upload_endpoint_creates_reconciliation_task_by_default(self):
        boundary = "----audit-first-boundary"
        body = (f"--{boundary}\r\n"
                "Content-Disposition: form-data; name=\"files\"; filename=\"sample.pdf\"\r\n"
                "Content-Type: application/pdf\r\n\r\n"
                "placeholder").encode("utf-8") + f"\r\n--{boundary}--\r\n".encode("utf-8")
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(app, "FILES", Path(folder) / "files"), \
                 patch.object(app, "TASKS", Path(folder) / "tasks"), \
                 patch.object(app, "_launch_processing", lambda *args: None):
                server = LocalHTTPServer(("127.0.0.1", 0), app.Handler)
                import threading
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    request = Request(
                        f"http://127.0.0.1:{server.server_address[1]}/api/tasks",
                        data=body, method="POST",
                        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                    )
                    try:
                        with urlopen(request) as response:
                            task_id = json.loads(response.read())["id"]
                    except HTTPError as exc:
                        self.fail(exc.read().decode("utf-8"))
                    task = app.get_task(task_id)
                    self.assertEqual("reconciliation", task["stage"])
                    self.assertEqual(0, task["files"][0]["progress"]["percent"])
                    self.assertEqual("queued", task["files"][0]["progress"]["stage"])
                    extraction_request = Request(
                        f"http://127.0.0.1:{server.server_address[1]}/api/tasks?mode=extraction",
                        data=body, method="POST",
                        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                    )
                    with urlopen(extraction_request) as response:
                        extraction_id = json.loads(response.read())["id"]
                    self.assertEqual("extraction", app.get_task(extraction_id)["stage"])
                finally:
                    server.shutdown()
                    server.server_close()


if __name__ == "__main__":
    unittest.main()
