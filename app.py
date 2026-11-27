"""Local annual-report reconciliation workbench. No external API calls."""
from __future__ import annotations

import ast
import hashlib
import io
import json
import mimetypes
import os
import platform
import re
import subprocess
import sys
import threading
import uuid
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from importlib.metadata import PackageNotFoundError, version as package_version
from urllib.parse import parse_qs, unquote, urlparse
from urllib.error import URLError
from urllib.request import urlopen

import pymupdf as fitz
from analysis_engine import analyze
from report_adapters import MOVEMENT_ENGINE, analyze as analyze_adapted
from note_reconciliation import analyze as analyze_notes
from report_profiles import analyzer_for_company, detect_company, money_defaults_for_company, profile_for_company
from audit_core.note_resolution import load_rules as load_note_rules
from audit_core.task_diff import compare_tasks
from audit_core.presentation_rules import load_presentation_rules
from audit_core.facts import AmountFact, CandidateDecision
from audit_core.extraction.models import Table
from audit_core.extraction.note_tree import NoteNode
from audit_core.reconciliation import build_acquisition_result, build_reconciliation_result
from local_server import LocalHTTPServer, save_port
from audit_core import TerminologyStore
from audit_core.extraction import ExtractionPipeline
from audit_core.extraction.layout import region_name
from audit_core.extraction.document import extract_document, tesseract_runtime
from audit_core.extraction.methods import OCR_METHODS
from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parent
try:
    APP_VERSION = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
except OSError:
    APP_VERSION = "development"
DATA = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "AnnualCheckWorkbench") if getattr(sys, "frozen", False) else ROOT / "产出" / "annual_check_data"
TERMINOLOGY = TerminologyStore.load(ROOT / "config" / "terminology.default.json", DATA / "config" / "terminology.json")
FILES = DATA / "files"
TASKS = DATA / "tasks"
TEMPLATE = ROOT / "样板" / "新华保险_2025年度_勾稽底稿.xlsx"
LOCK = threading.RLock()
MAX_UPLOAD = 100 * 1024 * 1024
DEFAULT_TASK_STAGE = "reconciliation"
ACQUISITION_MODES = {"extraction", "data", "data-only"}


def existing_workbench(port, expected_version=None):
    """Return whether a workbench service is already listening on the port."""
    if not port:
        return False
    try:
        with urlopen(f"http://127.0.0.1:{int(port)}/api/health", timeout=1) as response:
            data = json.load(response)
        matches = data.get("application") == "annual-check-workbench" and data.get("status") == "ready"
        return bool(matches and (expected_version is None or data.get("version") == expected_version))
    except (URLError, TimeoutError, OSError, ValueError):
        return False


def create_local_server(requested_port):
    """Create the HTTP server, reporting reuse or falling back to a free port."""
    if requested_port and existing_workbench(requested_port, APP_VERSION):
        return None, int(requested_port), "already_running"
    try:
        server = LocalHTTPServer(("127.0.0.1", int(requested_port)), Handler)
        return server, int(server.server_address[1]), "started"
    except OSError:
        server = LocalHTTPServer(("127.0.0.1", 0), Handler)
        return server, int(server.server_address[1]), "fallback"


def upload_task_stage(query):
    """Default every upload to reconciliation; extraction is advanced-only."""
    mode = query.get("mode", [DEFAULT_TASK_STAGE])[0]
    return "extraction" if mode in ACQUISITION_MODES else DEFAULT_TASK_STAGE


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_task(task):
    TASKS.mkdir(parents=True, exist_ok=True)
    path = TASKS / (task["id"] + ".json")
    temp = path.with_suffix(".tmp")
    with LOCK:
        temp.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)


def get_task(task_id):
    if not re.fullmatch(r"[0-9a-f]{32}", task_id):
        raise ValueError("无效任务编号")
    path = TASKS / (task_id + ".json")
    if not path.exists():
        raise FileNotFoundError("任务不存在")
    with LOCK:
        return read_json(path)


def set_task_closed(task_id, closed):
    task = get_task(task_id)
    if closed and task.get("status") == "processing":
        raise ValueError("分析仍在处理中，完成后再关闭")
    task["closed"] = bool(closed)
    task["updated"] = now()
    save_task(task)
    return task


def task_metadata(task):
    return {"generated_version": task.get("generated_version") or "未知",
            "current_version": APP_VERSION, "created": task.get("created"),
            "historical": bool(task.get("generated_version") and task["generated_version"] != APP_VERSION),
            "parent_task_id": task.get("parent_task_id")}


def delete_tasks(task_ids):
    """Delete only completed task JSON files; never touch uploaded sources."""
    if not isinstance(task_ids, list) or len(task_ids) > 10000 or any(not isinstance(i, str) for i in task_ids):
        raise ValueError("任务编号列表无效")
    report = {"deleted": [], "skipped": [], "failed": []}
    with LOCK:
        for task_id in dict.fromkeys(task_ids):
            if not re.fullmatch(r"[0-9a-f]{32}", task_id):
                report["failed"].append({"id": task_id, "reason": "无效任务编号"})
                continue
            path = TASKS / (task_id + ".json")
            try:
                if not path.is_file():
                    report["skipped"].append({"id": task_id, "reason": "任务不存在"})
                    continue
                task = read_json(path)
                if task.get("status") in ("queued", "processing") or any(
                        source.get("status") in ("queued", "processing") for source in task.get("files", [])):
                    report["skipped"].append({"id": task_id, "reason": "任务仍在处理"})
                    continue
                path.unlink()
                report["deleted"].append(task_id)
            except OSError as exc:
                report["failed"].append({"id": task_id, "reason": str(exc)})
    return report


def domain_objects(source):
    """Hydrate explicit domain objects persisted with a task."""
    facts = [AmountFact.from_dict(item) for item in source.get("amount_facts", source.get("facts", []))]
    decisions = []
    for item in source.get("candidate_decisions", []):
        if "fact_id" in item:
            decisions.append(CandidateDecision.from_dict(item))
        else:
            decisions.append(CandidateDecision(
                str(item.get("candidate_id") or item.get("fact_id") or ""),
                dict(item.get("constraints") or {}), tuple(item.get("reasons") or ()),
                bool(item.get("selected") or item.get("status") == "complete")))
    nodes = [NoteNode.from_dict(item) for item in source.get("note_tree", [])]
    tables = [Table.from_dict(item) for item in source.get("note_tables", [])]
    return facts, decisions, nodes, tables


def attach_reconciliation_result(source, checks, *, acquisition=False):
    facts, decisions, nodes, tables = domain_objects(source)
    if acquisition:
        result = build_acquisition_result(source, facts=facts, candidate_decisions=decisions,
                                          note_nodes=nodes, tables=tables, generated_version=APP_VERSION)
    else:
        result = build_reconciliation_result(source, checks, facts=facts, candidate_decisions=decisions,
                                             note_nodes=nodes, tables=tables, generated_version=APP_VERSION)
    source["reconciliation_result"] = result.to_dict()
    return result


def number(value):
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("，", "").replace(" ", "")
    if text in ("", "—", "-", "–", "不适用"):
        return None
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def arithmetic(expression):
    """Only evaluate a literal numeric expression, never spreadsheet text or names."""
    text = str(expression or "").replace("，", ",").replace("−", "-").strip()
    text = re.sub(r"(?<![\d.])\((\d[\d,]*(?:\.\d+)?)\)", r"(-\1)", text)
    text = text.replace(",", "")
    if not re.fullmatch(r"[\d\s.()+\-*/]+", text) or not text:
        return None
    try:
        tree = ast.parse(text, mode="eval")

        def calc(node):
            if isinstance(node, ast.Expression):
                return calc(node.body)
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                return Decimal(str(node.value))
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                value = calc(node.operand)
                return value if isinstance(node.op, ast.UAdd) else -value
            if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                left, right = calc(node.left), calc(node.right)
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                return left / right
            raise ValueError("unsupported expression")

        return calc(tree)
    except (SyntaxError, ValueError, ZeroDivisionError, InvalidOperation):
        return None


def rules():
    ws = load_workbook(TEMPLATE, read_only=True, data_only=True).worksheets[0]
    result = []
    for row in list(ws.values)[1:]:
        if not row[0]:
            continue
        result.append(dict(zip(
            ("id", "category", "scope", "description", "formula", "expected_calculated", "expected_disclosed", "expected_difference", "expected_status", "severity", "note"),
            (str(x) if x is not None else "" for x in row[:11]),
        )))
    return result


RULES = rules()


def extract(path):
    """Backward-compatible entry point for the shared document extractor."""
    return extract_document(Path(path))


def runtime_diagnostics():
    packages = {}
    for name in ("PyMuPDF", "python-docx", "openpyxl"):
        try:
            packages[name] = package_version(name)
        except PackageNotFoundError:
            packages[name] = "unknown"
    tesseract, tessdata_dir, available_languages = tesseract_runtime()
    languages = []
    tesseract_version = "not installed"
    if tesseract:
        try:
            probe = subprocess.run([tesseract, "--list-langs", "--tessdata-dir", tessdata_dir], capture_output=True, timeout=8)
            output = (probe.stdout + probe.stderr).decode("utf-8", errors="replace")
            languages = [line.strip() for line in output.splitlines() if line.strip() and not line.lower().startswith("list of available")]
            version_probe = subprocess.run([tesseract, "--version"], capture_output=True, timeout=8)
            tesseract_version = (version_probe.stdout + version_probe.stderr).decode("utf-8", errors="replace").splitlines()[0]
        except (OSError, subprocess.TimeoutExpired, IndexError):
            tesseract_version = "installed, probe failed"
    languages = languages or sorted(available_languages)
    return {
        "application_version": APP_VERSION,
        "python_version": platform.python_version(),
        "operating_system": platform.system() + " " + platform.release(),
        "architecture": platform.machine(),
        "packaged": bool(getattr(sys, "frozen", False)),
        "libraries": packages,
        "tesseract": {"installed": bool(tesseract), "version": tesseract_version, "data_dir": tessdata_dir,
                      "languages": languages, "chi_sim_available": "chi_sim" in languages,
                      "chi_tra_available": "chi_tra" in languages,
                      "chi_sim_eng_available": {"chi_sim", "eng"}.issubset(languages),
                      "chi_tra_eng_available": {"chi_tra", "eng"}.issubset(languages)},
    }


def file_diagnostics(path, pages=None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    info = {"extension": path.suffix.lower(), "size_bytes": path.stat().st_size, "sha256": digest.hexdigest()}
    if pages is not None:
        info["page_count"] = len(pages)
        info["page_extraction"] = [
            {
                "page": page.get("page"),
                "method": page.get("method"),
                "confidence": page.get("confidence"),
                "text_characters": len(page.get("text", "")),
                "raw_text_characters": len(page.get("raw", "")),
                "cjk_characters": len(re.findall(r"[\u3400-\u9fff]", page.get("text", ""))),
                "replacement_characters": page.get("text", "").count("\ufffd"),
            }
            for page in pages
        ]
        info["extraction_methods"] = dict(Counter(page.get("method", "unknown") for page in pages))
    return info


def diagnostic_log(task):
    files = []
    for source in task.get("files", []):
        diagnostic = source.get("diagnostics")
        files.append({
            "file_name": source.get("name"),
            "processing_status": source.get("status"),
            "error": source.get("error"),
            "company": source.get("company"),
            "report_year": source.get("year"),
            "input": diagnostic.get("input") if diagnostic else None,
            "page_extraction": diagnostic.get("page_extraction") if diagnostic else None,
            "recognized_statements": diagnostic.get("recognized_statements", []) if diagnostic else [],
            "analysis_warning": source.get("analysis_warning"),
            "result_count": len(source.get("results", [])),
            "results_by_engine": dict(Counter(result.get("engine", "unspecified") for result in source.get("results", []))),
            "results_by_category": dict(Counter(result.get("category", "unspecified") for result in source.get("results", []))),
            "results_by_status": dict(Counter(result.get("status", "unspecified") for result in source.get("results", []))),
            "extraction_stats": source.get("stats", {}),
            "navigation": diagnostic.get("navigation") if diagnostic else source.get("navigation", {}),
            "quality_report": diagnostic.get("quality_report") if diagnostic else source.get("quality_report", {}),
            "pending_count": len(source.get("pending_items", [])),
            "pipeline_version": source.get("pipeline_version"),
            "generated_checks": [
                {
                    "id": result.get("id"),
                    "engine": result.get("engine"),
                    "category": result.get("category"),
                    "scope_period": result.get("scope"),
                    "status": result.get("status"),
                    "confidence": result.get("confidence"),
                    "evidence_count": result.get("evidence_count"),
                    "evidence_pages": sorted({hit.get("page") for hit in result.get("evidence", []) if hit.get("page") is not None}),
                }
                for result in source.get("results", [])
            ],
        })
    details = {
        "task_id": task.get("id"),
        "created": task.get("created"),
        "status": task.get("status"),
        "diagnostic_generated": now(),
        "terminology_schema_version": task.get("terminology_version"),
        "terminology_sha256": task.get("terminology_digest"),
        "task_warnings": task.get("warnings", []),
        "runtime": task.get("diagnostic_runtime"),
        "files": files,
        "privacy_note": "此日志不包含年报全文或提取的原文段落。文件名、文件 SHA-256、页级提取统计和检查编号用于比较两台设备的处理差异。",
    }
    return "年报勾稽工作台诊断日志\n请将此文件交给技术支持进行排查。\n\n" + json.dumps(details, ensure_ascii=False, indent=2)


def evidence_index(pages):
    index = defaultdict(list)
    pattern = re.compile(r"(?<![\d.])\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?|(?<![\d.])-?\d+(?:\.\d+)?")
    for page in pages:
        for line in page["text"].splitlines():
            line = line.strip()
            if not line:
                continue
            for match in pattern.finditer(line):
                value = number(match.group())
                if value is not None:
                    key = str(value.normalize())
                    if len(index[key]) < 30:
                        index[key].append({"page": page["page"], "text": line[:300], "value": match.group(), "confidence": page["confidence"], "method": page["method"]})
    return index


def metadata(filename, pages):
    identification_text = filename + "\n" + "\n".join((page.get("text") or page.get("raw") or "") for page in pages[:8])
    year = re.search(r"20\d{2}", filename) or re.search(r"20\d{2}", identification_text)
    company = detect_company(filename, identification_text)
    currency, unit = money_defaults_for_company(company)
    return {
        "company": company, "year": year.group() if year else "", "pages": len(pages),
        "ocr_pages": sum(p["method"] in OCR_METHODS for p in pages),
        "unreadable_pages": sum(p["method"] == "unreadable" for p in pages),
        "profile_currency": currency, "profile_unit": unit,
    }


def engine_for_company(company):
    return analyzer_for_company(company)


def evaluate(rule, index, source, meta):
    expected = number(rule["expected_disclosed"])
    calculated = arithmetic(rule["formula"])
    expected_calc = number(rule["expected_calculated"])
    arithmetic_difference = str(calculated - expected_calc) if calculated is not None and expected_calc is not None else None
    hits = index.get(str(expected.normalize()), []) if expected is not None else []
    # A numeric hit alone does not establish the correct statement, period or scope.
    confidence = max((h["confidence"] for h in hits), default=0)
    status = "待人工复核" if hits else "无法提取"
    profile = profile_for_company(meta.get("company", ""))
    rule_years = re.findall(r"20\d{2}", str(rule.get("scope", "")))
    if not profile or profile.engine != "xinhua_legacy":
        status = "不适用"
    elif rule_years and meta.get("year") and meta["year"] not in rule_years:
        status = "不适用"
    return {"id": rule["id"], "category": rule["category"], "scope": rule["scope"], "description": rule["description"], "formula": rule["formula"], "template_calculated": rule["expected_calculated"], "template_disclosed": rule["expected_disclosed"], "template_status": rule["expected_status"], "template_note": rule["note"], "severity": rule["severity"], "calculated": str(calculated) if calculated is not None else None, "arithmetic_difference": arithmetic_difference, "status": status, "source_id": source["id"], "source_name": source["name"], "evidence": hits[:5], "evidence_count": len(hits), "confidence": confidence, "review": None}


def process(task_id, terminology=None):
    task = get_task(task_id)
    terminology = terminology or TERMINOLOGY
    task["diagnostic_runtime"] = runtime_diagnostics()
    extraction_mode = task.get("stage", "reconciliation") == "extraction"
    extraction_pipeline = ExtractionPipeline(terminology) if extraction_mode else None
    note_rules = None if extraction_mode else load_note_rules(ROOT / "config", DATA / "config" / "note_aliases.json")
    presentation_rules = None if extraction_mode else load_presentation_rules(ROOT / "config" / "presentation_rules.json")
    if note_rules:
        task["note_rules"] = note_rules[1]
        task["presentation_rules"] = presentation_rules[1]
    for source in task["files"]:
        if source["status"] != "queued":
            continue
        source["status"] = "processing"
        task["updated"] = now()
        save_task(task)
        source["diagnostics"] = {"input": {"extension": Path(source["stored"]).suffix.lower()}}
        try:
            input_path = FILES / source["stored"]
            source["diagnostics"]["input"]["size_bytes"] = input_path.stat().st_size
            pages = extract(input_path)
            source["diagnostics"]["input"] = file_diagnostics(input_path, pages)
            source["sha256"] = source["diagnostics"]["input"].get("sha256")
            meta = metadata(source["name"], pages)
            source.update(meta)
            if extraction_mode:
                extracted = extraction_pipeline.run(input_path, source, meta, pages=pages)
                source["status"] = "done"
                source["catalog"] = extracted["catalog"]
                source["candidate_regions"] = extracted["candidate_regions"]
                source["quality_report"] = extracted["quality_report"]
                source["extractions"] = extracted["extractions"]
                source["pending_items"] = extracted["pending_items"]
                source["relations"] = extracted["relations"]
                source["navigation"] = extracted["navigation"]
                source["pipeline_version"] = extracted["pipeline_version"]
                source["stats"] = extracted["stats"]
                source["amount_facts"] = [fact.to_dict() for fact in extracted.get("facts", [])]
                source["candidate_decisions"] = []
                source["results"] = []
                source["diagnostics"]["recognized_statements"] = [
                    {key: item.get(key) for key in ("name", "pages", "periods", "scopes", "currency", "unit", "confidence")}
                    for item in source["catalog"]
                ]
                source["diagnostics"]["extraction_stats"] = extracted["stats"]
                source["diagnostics"]["quality_report"] = extracted["quality_report"]
                source["diagnostics"]["navigation"] = {
                    "status": extracted["navigation"].get("status"),
                    "toc_pages": extracted["navigation"].get("toc_pages", []),
                    "targets": [{key: target.get(key) for key in ("name", "pdf_start_page", "pdf_end_page", "status", "mapping_method")}
                                for target in extracted["navigation"].get("targets", [])],
                    "ocr": extracted["navigation"].get("ocr", {}),
                }
                source["diagnostics"]["input"] = file_diagnostics(input_path, extracted["pages"])
                attach_reconciliation_result(source, [], acquisition=True)
                task["updated"] = now()
                save_task(task)
                continue
            previous = {r["id"]: r.get("review") for r in source.get("results", []) if r.get("review")}
            engine = engine_for_company(meta["company"])
            if engine is None:
                generic = ExtractionPipeline(terminology).run(input_path, source, meta, pages=pages)
                source["catalog"] = generic["catalog"]
                source["candidate_regions"] = generic["candidate_regions"]
                source["quality_report"] = generic["quality_report"]
                source["extractions"] = generic["extractions"]
                source["pending_items"] = generic["pending_items"]
                source["relations"] = generic["relations"]
                source["navigation"] = generic["navigation"]
                _, note_results = analyze_notes(pages, source, meta, terminology, note_rules, presentation_rules)
                source["amount_facts"] = ([fact.to_dict() for fact in generic.get("facts", [])]
                                          + source.get("amount_facts", []))
                source["results"] = [generic_relation_result(item, generic, source) for item in generic["relations"]] + note_results
                source["status"] = "done" if any(item["status"] in ("consistent", "inconsistent") for item in generic["relations"]) else "unsupported"
                source["error"] = "公司专属附注规则未配置；通用关系仅在提取证据齐全时执行。"
            else:
                source["status"] = "done"
                source["catalog"], source["results"] = engine(pages, source, meta, terminology)
                note_catalog, note_results = analyze_notes(pages, source, meta, terminology, note_rules, presentation_rules)
                source["catalog"].extend(note_catalog)
                source["results"].extend(note_results)
                if not source["results"]:
                    source["analysis_warning"] = "文件可读取，但没有足够证据将报表科目、期间和口径配对到已验证规则；未生成自动结论。"
            source["diagnostics"]["recognized_statements"] = [
                {key: item.get(key) for key in ("name", "pages", "years", "scopes", "currency", "unit", "auto")}
                for item in source.get("catalog", [])
            ]
            source["diagnostics"]["quality_report"] = source.get("quality_report", {})
            if source.get("navigation"):
                source["diagnostics"]["navigation"] = {
                    "status": source["navigation"].get("status"),
                    "toc_pages": source["navigation"].get("toc_pages", []),
                    "targets": [{key: target.get(key) for key in ("name", "pdf_start_page", "pdf_end_page", "status", "mapping_method")}
                                for target in source["navigation"].get("targets", [])],
                    "ocr": source["navigation"].get("ocr", {}),
                    "note_coverage": source["navigation"].get("note_coverage", {}),
                }
            for result in source["results"]:
                if result["id"] in previous:
                    result["review"] = previous[result["id"]]
                    result["status"] = previous[result["id"]]["decision"]
            attach_reconciliation_result(source, source["results"])
        except Exception as exc:
            source["status"] = "failed"
            source["error"] = str(exc)[:500]
            source["diagnostics"]["error"] = source["error"]
            attach_reconciliation_result(source, [])
            if "page_extraction" not in source["diagnostics"].get("input", {}):
                try:
                    source["diagnostics"]["input"] = file_diagnostics(FILES / source["stored"])
                except OSError:
                    pass
        task["updated"] = now()
        save_task(task)
    task["status"] = "complete" if all(f["status"] == "done" for f in task["files"]) else "partial"
    if extraction_mode:
        task["extraction_stats"] = {
            "records": sum(len(f.get("extractions", [])) for f in task["files"]),
            "pending": sum(len(f.get("pending_items", [])) for f in task["files"]),
            "files": len(task["files"]),
            "navigation": {
                "toc_pages": [page for f in task["files"] for page in f.get("navigation", {}).get("toc_pages", [])],
                "targets_located": sum(target.get("status") != "not_found"
                                       for f in task["files"] for target in f.get("navigation", {}).get("targets", [])),
                "target_ocr_pages": sum(len(f.get("navigation", {}).get("ocr", {}).get("attempted_pages", []))
                                        for f in task["files"]),
            },
        }
    task["warnings"] = [terminology.warning] if terminology.warning else []
    if note_rules and note_rules[1]["warning"]:
        task["warnings"].append(note_rules[1]["warning"])
    task["updated"] = now()
    save_task(task)


def analysis_section(result):
    return "reasonableness" if result.get("engine") == MOVEMENT_ENGINE else "reconciliation"


def source_money_defaults(source, category=""):
    """Resolve currency/unit from catalog evidence, then issuer profile metadata."""
    items = source.get("catalog", [])
    matching = [item for item in items if not category or item.get("name") == category]
    for item in matching + [item for item in items if item not in matching]:
        currency = item.get("currency") or ""
        unit = item.get("unit") or ""
        if currency or unit:
            profile_currency, profile_unit = money_defaults_for_company(source.get("company", ""))
            return currency or profile_currency, unit or profile_unit
    return money_defaults_for_company(source.get("company", ""))


def generic_relation_result(relation, extracted, source):
    by_id = {record["id"]: record for record in extracted["extractions"] + extracted["pending_items"]}
    evidence = []
    for item in relation.get("evidence", []):
        record = by_id.get(item["id"])
        if record:
            evidence.append({"page": record.get("page"), "text": record.get("evidence", {}).get("text", ""),
                             "method": record.get("method", ""), "confidence": record.get("confidence", 0),
                             "label": record.get("standard_concept", ""), "value": record.get("raw_amount", ""),
                             "period": record.get("period", ""), "table": record.get("statement", "")})
    status = {"consistent": "一致", "inconsistent": "不一致", "not_applicable": "无法提取"}.get(relation["status"], "待人工复核")
    rule_id = relation.get("rule_id") or "GEN-BALANCE"
    return {"id": rule_id + "-" + "-".join(str(relation.get(key) or "unknown") for key in ("period", "scope", "currency", "unit")),
            "engine": "通用结构关系", "category": relation.get("category", "资产负债表"), "scope": relation.get("scope", ""),
            "description": relation["relation"], "formula": relation.get("formula", "资产总计 - 负债合计 - 股东权益合计"),
            "calculated": relation.get("difference"), "disclosed": "0" if relation.get("difference") is not None else None,
            "arithmetic_difference": relation.get("difference"),
            "template_calculated": None, "template_disclosed": None, "template_status": "",
            "template_note": "；".join(relation.get("reasons", [])) or ("容差：" + str(relation.get("tolerance", "")) if relation.get("tolerance") else ""),
            "status": status, "severity": "中" if status == "不一致" else "—",
            "source_id": source["id"], "source_name": source["name"],
            "currency": relation.get("currency", ""), "unit": relation.get("unit", ""),
            "period": relation.get("period", ""), "evidence": evidence, "evidence_count": len(evidence),
            "review": None}


def filtered(task, query):
    results = [r for f in task["files"] for r in f.get("results", [])]
    section = query.get("section", [""])[0]
    if section:
        results = [r for r in results if analysis_section(r) == section]
    for field in ("status", "category", "severity", "source_id", "scope"):
        selected = query.get(field, [""])[0]
        if selected:
            results = [r for r in results if str(r.get(field, "")) == selected]
    search = query.get("q", [""])[0].strip().lower()
    if search:
        results = [r for r in results if search in " ".join(str(r.get(k, "")) for k in ("id", "description", "scope", "source_name", "template_note")).lower()]
    return results


def extraction_records(task, pending=False):
    key = "pending_items" if pending else "extractions"
    records = [record for source in task.get("files", []) for record in source.get(key, [])]
    if pending:
        records = [record for record in records if record.get("status") in ("review_required", "待确认")]
    return records


def extraction_filtered(task, query, pending=False):
    records = extraction_records(task, pending)
    for field in ("status", "statement", "period", "scope", "method", "source_id"):
        selected = query.get(field, [""])[0]
        if selected:
            records = [record for record in records if str(record.get(field, "")) == selected]
    search = query.get("q", [""])[0].strip().lower()
    if search:
        records = [record for record in records if search in " ".join(str(record.get(key, "")) for key in ("id", "raw_subject", "standard_concept", "raw_amount", "statement", "source_name", "location")).lower()]
    return records


def extraction_export(task, mode="structured", query=None):
    query = query or {}
    pending = mode in ("pending", "pending-json")
    records = extraction_filtered(task, query, pending) if mode == "filtered" else extraction_records(task, pending)
    if mode in ("json", "pending-json"):
        return json.dumps({
            "schema_version": 2,
            "task_id": task["id"],
            "stage": task.get("stage", "extraction"),
            "pipeline_version": task.get("pipeline_version", "extraction-1"),
            "pending": pending,
            "terminology": {
                "path": task.get("terminology_path"),
                "schema_version": task.get("terminology_schema_version", task.get("terminology_version")),
                "vocabulary_version": task.get("vocabulary_version"),
                "sha256": task.get("terminology_digest"),
            },
            "sources": [{**{key: source.get(key) for key in ("id", "name", "company", "year", "status", "pages")},
                         "quality_report": source.get("quality_report", {}),
                         "candidate_regions": source.get("candidate_regions", []),
                         "navigation": source.get("navigation", {}),
                         "relations": source.get("relations", [])} for source in task.get("files", [])],
            "records": records,
        }, ensure_ascii=False, indent=2).encode("utf-8")
    wb = Workbook()
    intro = wb.active
    intro.title = "使用说明"
    intro.append(["年报结构化提取结果", task["id"]])
    intro.append(["阶段", "第一阶段：仅提取文字、表格、金额和原文证据，不生成勾稽结论"])
    intro.append(["术语 schema", task.get("terminology_schema_version", task.get("terminology_version", "未知"))])
    intro.append(["术语版本", task.get("vocabulary_version", "未知")])
    intro.append(["术语 SHA-256", task.get("terminology_digest", "未知")])
    intro.append(["流水线版本", task.get("pipeline_version", "extraction-1")])
    intro.append(["配置警告", "；".join(task.get("warnings", []))])

    def sheet(name, headers, rows):
        ws = wb.create_sheet(name)
        ws.append(headers)
        for row in rows:
            ws.append(["" if value is None else str(value) for value in row])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]:
            cell.fill = PatternFill("solid", fgColor="17343B")
            cell.font = Font(color="FFFFFF", bold=True)
        return ws

    sheet("文件概览", ["文件", "公司", "年度", "状态", "页数", "记录数", "待确认数", "解析方法"], [
        (source.get("name"), source.get("company"), source.get("year"), source.get("status"), source.get("pages"), len(source.get("extractions", [])), len(source.get("pending_items", [])), json.dumps(source.get("stats", {}).get("methods", {}), ensure_ascii=False))
        for source in task.get("files", [])
    ])
    sheet("报表目录", ["文件", "报表", "原始标题", "PDF页码/位置", "期间", "口径", "币种", "单位", "置信度", "证据"], [
        (source.get("name"), item.get("name"), item.get("raw_title"), ",".join(str(page) for page in item.get("pages", [])), "/".join(item.get("periods", [])), "/".join(item.get("scopes", [])), item.get("currency"), item.get("unit"), item.get("confidence"), json.dumps(item.get("evidence", []), ensure_ascii=False))
        for source in task.get("files", []) for item in source.get("catalog", [])
    ])
    sheet("目录定位", ["文件", "定位状态", "目录页", "财务报告入口", "入口印刷页", "详细目录页", "页差/映射", "目录OCR页", "目标OCR页"], [
        (source.get("name"), source.get("navigation", {}).get("status"),
         ",".join(str(page) for page in source.get("navigation", {}).get("toc_pages", [])),
         (source.get("navigation", {}).get("financial_entry") or {}).get("raw_title"),
         (source.get("navigation", {}).get("financial_entry") or {}).get("printed_page"),
         source.get("navigation", {}).get("detailed_toc_page"),
         (source.get("navigation", {}).get("mapping") or {}).get("base_offset"),
         ",".join(str(page) for page in source.get("navigation", {}).get("ocr", {}).get("toc_attempted_pages", [])),
         ",".join(str(page) for page in source.get("navigation", {}).get("ocr", {}).get("attempted_pages", [])))
        for source in task.get("files", [])
    ])
    sheet("目录目标与边界", ["文件", "目标", "目录原词", "目录页码", "PDF起页", "PDF止页", "页数", "定位状态", "映射方法", "正文标题已核实页", "OCR问题"], [
        (source.get("name"), target.get("name"), target.get("entry_title"), target.get("printed_start_page"),
         target.get("pdf_start_page"), target.get("pdf_end_page"), len(target.get("pages", [])), target.get("status"),
         target.get("mapping_method"), ",".join(str(page) for page in target.get("verified_title_pages", [])),
         json.dumps(target.get("ocr_issues", []), ensure_ascii=False))
        for source in task.get("files", []) for target in source.get("navigation", {}).get("targets", [])
    ])
    sheet("附注引用覆盖", ["文件", "附注编号", "处理状态", "说明", "主表页码", "主表记录数"], [
        (source.get("name"), reference.get("note_reference"), reference.get("status"), reference.get("reason"),
         ",".join(str(page) for page in reference.get("pages", [])), len(reference.get("record_ids", [])))
        for source in task.get("files", [])
        for reference in source.get("navigation", {}).get("note_coverage", {}).get("references", [])
    ])
    sheet("候选区域与质量", ["文件", "区域ID", "页码", "位置", "表题或原文线索", "状态", "发现依据", "读取缺陷", "补救方式", "补救结果", "行数"], [
        (source.get("name"), region.get("id"), region.get("page"), region.get("location"),
         region.get("display_name") or region_name(region), region.get("status"), ";".join(region.get("signals", [])),
         ";".join(region.get("issues", [])), region.get("recovery", {}).get("method"),
         region.get("recovery", {}).get("accepted"), len(region.get("table_rows", [])))
        for source in task.get("files", []) for region in source.get("candidate_regions", [])
    ])
    sheet("候选表格单元格", ["文件", "区域ID", "页码", "行", "列", "原始文本", "规范化值", "状态", "待确认原因", "位置", "方式"], [
        (source.get("name"), region.get("id"), cell.get("page"), cell.get("row"), cell.get("column"),
         cell.get("raw_text"), cell.get("normalized_value"), cell.get("status"),
         ";".join(cell.get("pending_reasons", [])), cell.get("location"), cell.get("method"))
        for source in task.get("files", []) for region in source.get("candidate_regions", [])
        for row in region.get("table_rows", []) for cell in row.get("cells", [])
    ])
    sheet("通用关系", ["文件", "关系", "期间", "口径", "币种", "单位", "状态", "差异", "容差", "不适用原因", "证据"], [
        (source.get("name"), result.get("relation"), result.get("period"), result.get("scope"),
         result.get("currency"), result.get("unit"), result.get("status"), result.get("difference"),
         result.get("tolerance"), ";".join(result.get("reasons", [])),
         json.dumps(result.get("evidence", []), ensure_ascii=False))
        for source in task.get("files", []) for result in source.get("relations", [])
    ])
    headers = ["文件", "记录ID", "原始科目", "标准概念", "候选", "原始金额", "规范化值", "报表", "期间", "口径", "币种", "单位", "附注引用", "页码", "位置", "方法", "置信度", "状态", "匹配依据", "待确认原因", "证据"]
    sheet("待确认清单" if pending else "结构化提取", headers, [
        (r.get("source_name"), r.get("id"), r.get("raw_subject"), r.get("standard_concept"), json.dumps(r.get("concept_candidates", []), ensure_ascii=False), r.get("raw_amount"), r.get("normalized_value"), r.get("statement"), r.get("period"), r.get("scope"), r.get("currency"), r.get("unit"), r.get("note_reference"), r.get("page"), r.get("location"), r.get("method"), r.get("confidence"), r.get("status"), r.get("match_basis"), ";".join(r.get("pending_reasons", [])), json.dumps(r.get("evidence", {}), ensure_ascii=False))
        for r in records
    ])
    sheet("覆盖边界", ["文件", "已识别报表", "提取记录", "待确认", "说明"], [
        (source.get("name"), ", ".join(item.get("name", "") for item in source.get("catalog", [])) or "未识别", len(source.get("extractions", [])), len(source.get("pending_items", [])), source.get("error") or "第一阶段不生成勾稽结论；未识别报表与未支持结构分别记录在目录和诊断中")
        for source in task.get("files", [])
    ])
    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def export(task, mode, query):
    all_results = [r for f in task["files"] for r in f.get("results", [])]
    rows = filtered(task, query) if mode == "filtered" else all_results
    selected_section = query.get("section", [""])[0] if mode == "filtered" else ""
    numbers = [r for r in rows if analysis_section(r) == "reconciliation" and r.get("resolution_status") != "UNRESOLVED"]
    movements = [r for r in rows if analysis_section(r) == "reasonableness"]
    section_names = {"reconciliation": "数字核对", "reasonableness": "合理性分析"}
    wb = Workbook()
    intro = wb.active
    intro.title = "使用说明"
    intro.append(["年报勾稽复核工作簿", task["id"]])
    intro.append(["说明", "自动结论基于同一报表、同一口径和年度列的原文数值；请复核异常和低置信度项目。范表仅供规则参考。"])
    intro.append(["导出时间", now()])
    intro.append(["模式", mode])
    intro.append(["术语配置版本", task.get("terminology_version") or "未知"])
    intro.append(["术语配置 SHA-256", task.get("terminology_digest") or "未知"])
    intro.append(["附注规则 SHA-256", (task.get("note_rules") or {}).get("sha256") or "未知"])
    intro.append(["配置警告", "；".join(task.get("warnings", []))])

    def sheet(name, headers, data):
        ws = wb.create_sheet(name)
        ws.append(headers)
        for values in data:
            ws.append([str(x) if x is not None else "" for x in values])
            for cell in ws[ws.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]:
            cell.fill = PatternFill("solid", fgColor="17343B")
            cell.font = Font(color="FFFFFF", bold=True)
        for col in ws.columns:
            letter = col[0].column_letter
            ws.column_dimensions[letter].width = min(54, max(14, max(len(str(c.value or "")) for c in list(col)[:100]) + 2))
        return ws

    source_by_id = {source.get("id"): source for source in task.get("files", []) if source.get("id")}

    def result_money_defaults(result):
        source = source_by_id.get(result.get("source_id"), {})
        return source_money_defaults(source, result.get("category", ""))

    counts = Counter((section_names[analysis_section(r)], r["status"]) for r in rows)
    sheet("检查汇总", ["分析部分", "结论", "数量"], [(*key, count) for key, count in counts.items()])
    sheet("批次汇总", ["文件", "公司", "年度", "状态", "页数", "OCR页数", "失败原因"], [(f["name"], f.get("company"), f.get("year"), f["status"], f.get("pages"), f.get("ocr_pages"), f.get("error")) for f in task["files"]])
    catalog_rows = []
    for source in task["files"]:
        profile_currency, profile_unit = money_defaults_for_company(source.get("company", ""))
        for item in source.get("catalog", []):
            catalog_rows.append((
                source["name"], item["name"], "/".join(item.get("scopes", [])),
                "/".join(item.get("years", [])), item.get("currency") or profile_currency,
                item.get("unit") or profile_unit, ",".join(str(page) for page in item.get("pages", [])),
                "是" if item.get("auto") else "否",
            ))
    sheet("扫描目录", ["文件", "类目", "口径", "期间", "币种", "金额单位", "PDF页码", "自动检查"], catalog_rows)
    coverage = []
    for source in task["files"]:
        source_results = source.get("results", [])
        checked = sum(r.get("engine") in ("自动筛查", "附注主表核对", "附注内部勾稽") for r in source_results)
        pending = sum(r.get("status") in ("待人工复核", "已解释/待确认") for r in source_results)
        uncovered = [c["name"] for c in source.get("catalog", []) if not c.get("auto")]
        reason = source.get("error") or ("未发现可执行规则的报表、期间或科目组合" if not checked else "只对成功识别且证据充分的项目运行规则")
        coverage.append((source["name"], checked, pending, ", ".join(uncovered), reason))
    sheet("覆盖边界", ["文件", "已检查关系", "待确认候选", "未覆盖报表", "未生成结论的说明"], coverage)
    if mode == "batch":
        output = io.BytesIO()
        wb.save(output)
        return output.getvalue()
    if selected_section != "reasonableness":
        note_rows = [r for r in rows if r.get("resolution_status")]
        if note_rows:
            sheet("解析诊断", ["文件", "编号", "检查内容", "口径期间", "解析状态", "原因代码", "勾稽结论", "说明", "建议操作", "复核选中候选"],
                  [(r["source_name"], r["id"], r["description"], r["scope"], r["resolution_status"],
                    r.get("reason_code"), r.get("reconciliation_status"), r.get("template_note"),
                    r.get("suggested_action"), (r.get("review") or {}).get("candidate_id")) for r in note_rows])
            sheet("候选金额", ["文件", "编号", "候选编号", "PDF页码", "表名", "原始科目", "原文金额", "规范值",
                             "期间", "口径", "币种", "单位", "金额列", "列含义", "表头", "表头页",
                             "金额坐标", "来源类型", "匹配依据", "排除原因"],
                  [(r["source_name"], r["id"], c["id"], c["page"], c["table"], c["label"], c["raw_amount"],
                    c["value"], c["period"], c["scope"], c["currency"], c["unit"], c["column"],
                    c["column_semantics"], " / ".join(c["headers"]), c["header_page"], c["bbox"],
                    c["source_type"], c["match_basis"], c["rejection"])
                   for r in note_rows for c in r.get("candidates", [])])
        sheet("数字核对", ["文件", "规则", "类别", "口径期间", "币种", "金额单位", "检查内容", "计算公式", "计算值", "披露值", "差异", "结论", "严重度", "证据数", "复核结论", "复核原因", "复核人", "复核时间"], [
            (r["source_name"], r["id"], r["category"], r["scope"], r.get("currency") or result_money_defaults(r)[0], r.get("unit") or result_money_defaults(r)[1], r["description"], r["formula"], r["calculated"], r.get("disclosed"), r["arithmetic_difference"], r["status"], r["severity"], r["evidence_count"], (r["review"] or {}).get("decision"), (r["review"] or {}).get("reason"), (r["review"] or {}).get("reviewer"), (r["review"] or {}).get("time")) for r in numbers])
        sheet("异常清单", ["文件", "规则", "结论", "描述", "复核意见"], [(r["source_name"], r["id"], r["status"], r["description"], (r["review"] or {}).get("reason")) for r in numbers if r["status"] != "一致"])
    if selected_section != "reconciliation":
        movement_rows = []
        for result in movements:
            current, prior = (result["evidence"] + [{}, {}])[:2]
            review = result["review"] or {}
            movement_rows.append((
                result["source_name"], result["id"], result["category"], current.get("label") or result["description"],
                result["scope"], result.get("currency"), result.get("unit"), current.get("period"),
                current.get("value", result.get("disclosed")), prior.get("period"), prior.get("value"),
                result["calculated"], result["formula"], current.get("page"), result["status"],
                review.get("reason"), review.get("reviewer"), review.get("time"),
            ))
        sheet("合理性分析", ["文件", "规则", "报表", "科目", "口径期间", "币种", "金额单位", "本期", "本期金额",
                         "上期", "上期金额", "同比变动率", "计算公式", "PDF页码", "结论", "复核原因", "复核人", "复核时间"], movement_rows)
    sheet("数据提取明细", ["文件", "规则", "表名", "科目", "口径期间", "原文值", "PDF页码", "原文", "方法", "置信度"], [(r["source_name"], r["id"], h.get("table"), h.get("label"), h.get("period", r["scope"]), h["value"], h["page"], h["text"], h["method"], h["confidence"]) for r in rows for h in r["evidence"]])
    applied = {(r["source_name"], r["id"].split("-")[0], r["category"], r["description"], r["formula"]) for r in rows}
    sheet("自动规则", ["文件", "编号", "类别", "检查内容", "参与项目"], sorted(applied))
    sheet("新华范表参考", ["编号", "类别", "口径期间", "检查内容", "范表公式", "预期状态", "说明"], [(r["id"], r["category"], r["scope"], r["description"], r["formula"], r["expected_status"], r["note"]) for r in RULES])
    sheet("来源定位", ["文件", "规则", "页码", "原文"], [(r["source_name"], r["id"], h["page"], h["text"]) for r in rows for h in r["evidence"]])
    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def respond(self, status, body, content_type="application/json; charset=utf-8", filename=None):
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if isinstance(body, (dict, list)) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", "attachment; filename=" + filename)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        parsed = urlparse(self.path)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        query = parse_qs(parsed.query)
        try:
            if parsed.path in ("/", "/index.html"):
                return self.respond(200, (ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
            if parsed.path in ("/app.js", "/app_ext.js", "/config_status.js", "/style.css", "/catalog.css", "/config.css"):
                typ = "text/javascript; charset=utf-8" if parsed.path.endswith(".js") else "text/css; charset=utf-8"
                return self.respond(200, (ROOT / "web" / parsed.path[1:]).read_bytes(), typ)
            if parts == ["api", "rules"]:
                return self.respond(200, RULES)
            if parts == ["api", "health"]:
                return self.respond(200, {"application": "annual-check-workbench", "status": "ready", "version": APP_VERSION, "packaged": bool(getattr(sys, "frozen", False))})
            if parts == ["api", "terminology"]:
                return self.respond(200, {"path": TERMINOLOGY.path, "schema_version": TERMINOLOGY.schema_version, "vocabulary_version": TERMINOLOGY.vocabulary_version, "sha256": TERMINOLOGY.digest, "warning": TERMINOLOGY.warning, "term_count": len(TERMINOLOGY.entries)})
            if parts == ["api", "tasks"]:
                tasks = [read_json(p) for p in TASKS.glob("*.json")]
                return self.respond(200, [{k: t[k] for k in ("id", "created", "updated", "status", "files")} | {"closed": bool(t.get("closed")), "warnings": t.get("warnings", []), "terminology_version": t.get("terminology_version"), "has_reviews": any(r.get("review") for f in t["files"] for r in [*f.get("results", []), *f.get("extractions", []), *f.get("pending_items", [])]), "files": [{k: f.get(k) for k in ("id", "name", "status", "company", "year", "error")} for f in t["files"]], **task_metadata(t)} for t in sorted(tasks, key=lambda t: t["created"], reverse=True)])
            if len(parts) >= 3 and parts[:2] == ["api", "tasks"]:
                task = get_task(parts[2])
                if len(parts) == 3 or parts[3] == "export":
                    for source in task.get("files", []):
                        for region in source.get("candidate_regions", []):
                            if "display_name" not in region:
                                region["display_name"] = region_name(region)
                if len(parts) == 3:
                    task.setdefault("terminology_version", None)
                    task.setdefault("terminology_digest", None)
                    task.update(task_metadata(task))
                    return self.respond(200, task)
                if parts[3] == "extractions":
                    return self.respond(200, extraction_records(task))
                if parts[3] == "pending":
                    return self.respond(200, extraction_records(task, pending=True))
                if parts[3] == "diagnostics":
                    body = diagnostic_log(task).encode("utf-8")
                    return self.respond(200, body, "text/plain; charset=utf-8", "annual_report_diagnostics.txt")
                if parts[3] == "note-tree":
                    return self.respond(200, {"task_id": task["id"], "generated_version": task.get("generated_version"),
                                              "sources": [{"source_id": source["id"], "source_name": source["name"],
                                                           "sha256": source.get("sha256"),
                                                           "regions": source.get("note_regions", []),
                                                           "nodes": source.get("note_tree", []),
                                                           "tables": source.get("note_tables", [])}
                                                          for source in task["files"]]},
                                        "application/json; charset=utf-8", "annual_note_tree.json")
                if parts[3] == "comparison":
                    parent = task.get("parent_task_id")
                    if not parent:
                        raise ValueError("任务没有来源任务")
                    try:
                        earlier = get_task(parent)
                    except FileNotFoundError:
                        return self.respond(200, {"old_task_id": parent, "new_task_id": task["id"],
                                                  "status": "parent_deleted"})
                    return self.respond(200, compare_tasks(earlier, task),
                                        "application/json; charset=utf-8", "annual_task_comparison.json")
                if parts[3] == "export":
                    mode = query.get("mode", ["full"])[0]
                    if task.get("stage", "reconciliation") == "reconciliation" and query.get("format") == ["json"]:
                        return self.respond(200, task, "application/json; charset=utf-8", "annual_check.json")
                    if mode in ("structured", "pending", "filtered") and task.get("stage") == "extraction":
                        output_format = query.get("format", ["xlsx"])[0]
                        if output_format not in ("xlsx", "json"):
                            raise ValueError("无效导出格式")
                        body = extraction_export(task, ("pending-json" if mode == "pending" else "json") if output_format == "json" else mode, query)
                        content_type = "application/json; charset=utf-8" if output_format == "json" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        extension = "json" if output_format == "json" else "xlsx"
                        return self.respond(200, body, content_type, "annual_extraction_" + mode + "." + extension)
                    if mode not in ("full", "filtered", "batch"):
                        raise ValueError("无效导出模式")
                    return self.respond(200, export(task, mode, query), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "annual_check_" + mode + ".xlsx")
                if parts[3] == "source" and len(parts) == 5:
                    source = next((f for f in task["files"] if f["id"] == parts[4]), None)
                    if not source:
                        raise FileNotFoundError("来源不存在")
                    path = FILES / source["stored"]
                    typ = mimetypes.guess_type(source["name"])[0] or "application/octet-stream"
                    return self.respond(200, path.read_bytes(), typ)
            self.respond(404, {"error": "接口不存在"})
        except (ValueError, FileNotFoundError) as exc:
            self.respond(404 if isinstance(exc, FileNotFoundError) else 400, {"error": str(exc)})
        except Exception as exc:
            self.respond(500, {"error": str(exc)})

    def do_POST(self):
        parsed = urlparse(self.path)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        query = parse_qs(parsed.query)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > MAX_UPLOAD:
                return self.respond(413, {"error": "单次上传上限 100 MB"})
            body = self.rfile.read(length)
            if parts == ["api", "tasks", "cleanup"]:
                request = json.loads(body or b"{}")
                ids = request.get("ids")
                if request.get("all"):
                    with LOCK:
                        ids = [path.stem for path in TASKS.glob("*.json")]
                return self.respond(200, delete_tasks(ids))
            if len(parts) == 4 and parts[:2] == ["api", "tasks"] and parts[3] in ("close", "reopen"):
                task = set_task_closed(parts[2], parts[3] == "close")
                return self.respond(200, {"id": task["id"], "closed": task["closed"]})
            if len(parts) == 4 and parts[:2] == ["api", "tasks"] and parts[3] == "rerun":
                original = get_task(parts[2])
                if original["status"] == "processing":
                    raise ValueError("请等原任务处理完成后再运行附注核对")
                files = [
                    {"id": source["id"], "name": source["name"], "stored": source["stored"],
                     "status": "queued", "results": [], "sha256": source.get("sha256") or source.get("diagnostics", {}).get("input", {}).get("sha256")}
                    for source in original["files"]
                ]
                terminology = TerminologyStore.load(ROOT / "config" / "terminology.default.json", DATA / "config" / "terminology.json")
                timestamp = now()
                task = {
                    "id": uuid.uuid4().hex, "created": timestamp, "updated": timestamp,
                    "status": "processing", "stage": "reconciliation", "files": files,
                    "generated_version": APP_VERSION, "parent_task_id": original["id"],
                    "terminology_version": terminology.schema_version,
                    "vocabulary_version": terminology.vocabulary_version,
                    "terminology_digest": terminology.digest, "terminology_path": terminology.path,
                    "warnings": [terminology.warning] if terminology.warning else [],
                }
                save_task(task)
                threading.Thread(target=process, args=(task["id"], terminology), daemon=True).start()
                return self.respond(201, {"id": task["id"]})
            if len(parts) == 4 and parts[:2] == ["api", "tasks"] and parts[3] == "reextract":
                original = get_task(parts[2])
                if original["status"] == "processing":
                    raise ValueError("请等原任务处理完成后再重新提取")
                files = [{"id": source["id"], "name": source["name"], "stored": source["stored"],
                          "status": "queued", "results": [], "sha256": source.get("sha256") or source.get("diagnostics", {}).get("input", {}).get("sha256")} for source in original["files"]]
                terminology = TerminologyStore.load(ROOT / "config" / "terminology.default.json", DATA / "config" / "terminology.json")
                timestamp = now()
                task = {"id": uuid.uuid4().hex, "created": timestamp, "updated": timestamp,
                        "status": "processing", "stage": "extraction", "files": files,
                        "generated_version": APP_VERSION, "parent_task_id": original["id"],
                        "terminology_version": terminology.schema_version,
                        "vocabulary_version": terminology.vocabulary_version,
                        "terminology_digest": terminology.digest, "terminology_path": terminology.path,
                        "pipeline_version": ExtractionPipeline.version,
                        "previous_task_id": original["id"],
                        "warnings": [terminology.warning] if terminology.warning else []}
                save_task(task)
                threading.Thread(target=process, args=(task["id"], terminology), daemon=True).start()
                return self.respond(201, {"id": task["id"]})
            if parts == ["api", "tasks"]:
                message = BytesParser(policy=default).parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
                files = []
                FILES.mkdir(parents=True, exist_ok=True)
                for item in message.iter_parts():
                    name = Path(item.get_filename() or "").name
                    if not name or Path(name).suffix.lower() not in (".pdf", ".docx", ".doc"):
                        continue
                    file_id = uuid.uuid4().hex
                    stored = file_id + Path(name).suffix.lower()
                    (FILES / stored).write_bytes(item.get_payload(decode=True))
                    files.append({"id": file_id, "name": name, "stored": stored, "status": "queued", "results": []})
                if not files:
                    raise ValueError("请选择 PDF、DOCX 或 DOC 文件")
                terminology = TerminologyStore.load(ROOT / "config" / "terminology.default.json", DATA / "config" / "terminology.json")
                stage = upload_task_stage(query)
                task = {"id": uuid.uuid4().hex, "created": now(), "updated": now(), "status": "processing", "stage": stage, "files": files, "generated_version": APP_VERSION, "terminology_version": terminology.schema_version, "terminology_schema_version": terminology.schema_version, "vocabulary_version": terminology.vocabulary_version, "terminology_digest": terminology.digest, "terminology_path": terminology.path, "pipeline_version": ExtractionPipeline.version, "warnings": [terminology.warning] if terminology.warning else []}
                save_task(task)
                threading.Thread(target=process, args=(task["id"], terminology), daemon=True).start()
                return self.respond(201, {"id": task["id"]})
            if len(parts) == 6 and parts[:2] == ["api", "tasks"] and parts[3] == "extractions" and parts[5] == "confirm":
                task = get_task(parts[2])
                request = json.loads(body)
                decision = request.get("decision", "confirmed")
                if decision not in ("confirmed", "rejected"):
                    raise ValueError("确认决定必须为 confirmed 或 rejected")
                reviewer = str(request.get("reviewer", "")).strip()
                reason = str(request.get("reason", "")).strip()
                if not reviewer or not reason:
                    raise ValueError("复核人和原因不能为空")
                allowed = ("standard_concept", "period", "scope", "currency", "unit")
                changes = {key: str(request[key]).strip() for key in allowed if key in request}
                for source in task.get("files", []):
                    for collection in (source.get("extractions", []), source.get("pending_items", [])):
                        for record in collection:
                            if record.get("id") != parts[4]:
                                continue
                            before = {key: record.get(key) for key in changes}
                            record["review"] = {"decision": decision, "before": before, "after": changes, "reason": reason, "reviewer": reviewer, "time": now()}
                            record["status"] = decision
                            record["pending_reasons"] = record.get("pending_reasons", [])
                            task["extraction_stats"] = {
                                "records": sum(len(item.get("extractions", [])) for item in task.get("files", [])),
                                "pending": sum(len(extraction_records({"files": [item]}, pending=True)) for item in task.get("files", [])),
                                "files": len(task.get("files", [])),
                            }
                            task["updated"] = now()
                            save_task(task)
                            return self.respond(200, record)
                raise FileNotFoundError("提取记录不存在")
            if len(parts) == 6 and parts[:2] == ["api", "tasks"] and parts[3] == "results" and parts[5] == "review":
                task = get_task(parts[2])
                request = json.loads(body)
                decision = request.get("decision", "")
                if decision not in ("一致", "不一致", "已解释/待确认", "待人工复核"):
                    raise ValueError("无效复核结论")
                if not request.get("reviewer", "").strip() or not request.get("reason", "").strip():
                    raise ValueError("复核人和原因不能为空")
                for source in task["files"]:
                    for result in source.get("results", []):
                        if source["id"] + ":" + result["id"] == parts[4]:
                            candidate_id = request.get("candidate_id")
                            if candidate_id and not any(c["id"] == candidate_id for c in result.get("candidates", [])):
                                raise ValueError("候选金额不属于当前记录")
                            if result.get("resolution_status") == "UNRESOLVED" and decision in ("一致", "不一致"):
                                raise ValueError("请记录复核意见和候选来源。未绑定金额不能直接标为一致或不一致。")
                            result["review"] = {"decision": decision, "reason": request["reason"].strip(), "reviewer": request["reviewer"].strip(), "time": now()}
                            if candidate_id:
                                result["review"]["candidate_id"] = candidate_id
                            result["status"] = decision
                            task["updated"] = now()
                            save_task(task)
                            return self.respond(200, result)
                raise FileNotFoundError("检查项不存在")
            self.respond(404, {"error": "接口不存在"})
        except (ValueError, FileNotFoundError, KeyError, json.JSONDecodeError) as exc:
            self.respond(400, {"error": str(exc)})
        except Exception as exc:
            self.respond(500, {"error": str(exc)})


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    DATA.mkdir(parents=True, exist_ok=True)
    server, actual_port, state = create_local_server(args.port)
    if server is None:
        print(f"Workbench is already running: http://127.0.0.1:{actual_port}", flush=True)
    else:
        save_port(APP_VERSION, actual_port)
        if state == "fallback":
            print(f"Port {args.port} is unavailable; using {actual_port} instead.", flush=True)
        print(f"Open http://127.0.0.1:{actual_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
