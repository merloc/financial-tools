import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pymupdf as fitz
from docx import Document

import app
from audit_core import TerminologyStore
from audit_core.contracts.results import UnifiedResultEnvelope
from audit_core.extraction.amounts import parse_amount
from audit_core.extraction.document import (
    extract_docx, extract_document, tesseract_runtime, _ocr_language, _ocr_page,
    _unique_image_regions,
)
from audit_core.extraction.layout import region_name
from audit_core.extraction.navigation import NavigationPolicy, locate_report, parse_toc_page
from audit_core.extraction.structure import detect_sections
from local_server import LocalHTTPServer
from application.extraction_export_service import export_task_extraction
from report_profiles import detect_company, money_defaults_for_company, profile_for_company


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
        self.assertEqual(
            [("合并", "2024"), ("合并", "2023"), ("母公司", "2024"), ("母公司", "2023")],
            [(column["scope"], column["period"]) for column in sections[0].columns],
        )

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

        tsv = (
            b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            b"5\t1\t1\t1\t1\t1\t0\t0\t20\t10\t95\t\xe8\xb3\x87\xe7\x94\xa2\n"
        )
        with patch(
            "audit_core.extraction.document.tesseract_runtime",
            return_value=("tesseract.exe", "C:/tessdata", {"chi_tra", "eng"}),
        ), patch("audit_core.extraction.document.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = tsv
            text, confidence, method, words = _ocr_page(Page(), hint="資產")
        self.assertEqual("資產", text)
        self.assertEqual(0.95, confidence)
        self.assertEqual("ocr", method)
        self.assertEqual(1, len(words))
        self.assertEqual(
            ["tesseract.exe", "stdin", "stdout", "--tessdata-dir", "C:/tessdata", "-l", "chi_tra+eng", "tsv"],
            run.call_args.args[0],
        )

    def test_pending_export_is_json_and_excludes_reviewed_records(self):
        task = {
            "id": "task-1",
            "files": [{
                "id": "source-1", "name": "sample.pdf", "status": "done",
                "result_envelope": UnifiedResultEnvelope(
                    source={"id": "source-1", "name": "sample.pdf", "status": "done"},
                ).to_dict(),
                "pending_items": [
                    {"id": "pending", "source_id": "source-1", "status": "review_required"},
                    {"id": "confirmed", "source_id": "source-1", "status": "confirmed"},
                ],
            }],
        }
        payload = export_task_extraction(task, "pending-json")
        exported = json.loads(payload.decode("utf-8"))
        self.assertTrue(exported["pending"])
        self.assertEqual("extraction-1", exported["pipeline_version"])
        self.assertIn("terminology", exported)
        self.assertEqual(["pending"], [record["id"] for record in exported["records"]])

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
        self.assertEqual(
            [("财务报告", 119), ("释义", 5)],
            [(item["title"], item["printed_page"]) for item in entries[-2:]],
        )

    def test_navigation_policy_exposes_layout_and_ocr_budgets(self):
        policy = NavigationPolicy(toc_ocr_budget=0, target_ocr_budget=2, page_number_column_ratio=0.6)
        calls = []
        page = {
            "page": 1, "width": 500, "height": 700, "raw": "目录", "text": "目录",
            "words": [], "method": "pdf-text", "confidence": 0.9,
        }
        navigation = locate_report(
            [page],
            ocr_page=lambda number: calls.append(number) or ("", 0, "ocr", []),
            policy=policy,
        )
        self.assertEqual([], navigation["ocr"]["toc_attempted_pages"])
        self.assertEqual([], calls)

    def test_issuer_detection_and_money_defaults_are_registry_driven(self):
        detected = detect_company("年度报告.pdf", "本公司为友邦保险控股有限公司")
        self.assertEqual("友邦保险", detected)
        profile = profile_for_company("AIA Group Limited")
        self.assertIsNotNone(profile)
        self.assertEqual(("美元", "百万美元"), money_defaults_for_company("友邦保险"))
        self.assertIsNone(profile_for_company("未注册发行人"))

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
