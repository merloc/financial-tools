"""Annual-report workbench HTTP composition root.

Only startup, port fallback, routing, static assets and dependency assembly live
here. Task lifecycle, document processing, result queries, review decisions,
exports and diagnostics are application/presentation services.
"""
from __future__ import annotations

import json
import hashlib
import mimetypes
import os
import sys
import threading
import traceback
import uuid
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import urlopen

from audit_core import TerminologyStore
from audit_core.extraction.document import extract_document as extract
from audit_core.extraction.layout import region_name
from audit_core.extraction.tesseract_setup import ProvisionError, ensure_tesseract
from audit_core.extractor import GenericExtractionPipeline

from application.diagnostic_service import diagnostic_log
from application.export_service import ExportService
from application.extraction_service import ExtractionService
from application.processing_service import (
    ProcessingService,
    file_diagnostics,
    metadata,
    runtime_diagnostics,
)
from application.query_service import QueryService
from application.review_service import ReviewService
from application.task_service import (
    TaskService,
    now,
    task_metadata as _task_metadata,
)
from application.task_logging import create_task_logging
from observability.resource import sample_resources
from observability.contracts import LogLevel
from local_server import LocalHTTPServer, save_port
from presentation.extraction_export import export_task_extraction
from presentation.rule_catalog import load_rules
from presentation.view_models import ReviewView

ROOT = Path(__file__).resolve().parent
try:
    APP_VERSION = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()
except OSError:
    APP_VERSION = "development"
DATA = (Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "AnnualCheckWorkbench") if getattr(sys, "frozen", False) else ROOT / "产出" / "annual_check_data"
TERMINOLOGY_OVERLAY = DATA / "config" / "terminology.overrides.json"
TERMINOLOGY = TerminologyStore.load(ROOT / "config" / "terminology.default.json", TERMINOLOGY_OVERLAY)
FILES = DATA / "files"
TASKS = DATA / "tasks"
TEMPLATE = ROOT / "样板" / "新华保险_2025年度_勾稽底稿.xlsx"
LOCK = threading.RLock()
ACTIVE_TASKS = set()
MAX_UPLOAD = 100 * 1024 * 1024
DEFAULT_TASK_STAGE = "reconciliation"
ACQUISITION_MODES = {"extraction", "data", "data-only"}
RULES = load_rules(TEMPLATE)
EXPORT_SERVICE = ExportService(
    root=ROOT,
    template=TEMPLATE,
    current_version=APP_VERSION,
    now=now,
    rules=RULES,
)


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


def _task_service():
    """Assemble the task service with the application's configured paths."""
    service = TaskService(TASKS, current_version=APP_VERSION, lock=LOCK)
    service.terminology_loader = lambda: TerminologyStore.load(
        ROOT / "config" / "terminology.default.json", TERMINOLOGY_OVERLAY
    )
    return service


def save_task(task):
    return _task_service().save(task)


def get_task(task_id):
    return _task_service().get(task_id)


def get_view_task(task_id):
    return _task_service().get_view(task_id)


def task_list_summaries():
    return _task_service().list_summaries()


def set_task_closed(task_id, closed):
    return _task_service().set_closed(task_id, closed)


def task_metadata(task):
    return _task_metadata(task, APP_VERSION)




def delete_tasks(task_ids):
    with LOCK:
        active = set(ACTIVE_TASKS)
    return _task_service().delete(task_ids, active_task_ids=active)


def _processing_service(terminology=None, log=None):
    """Assemble the processing service from runtime dependencies."""
    return ProcessingService(
        task_service=_task_service(),
        files_dir=FILES,
        root=ROOT,
        data_dir=DATA,
        application_version=APP_VERSION,
        terminology=terminology or TERMINOLOGY,
        extract_fn=extract,
        file_diagnostics_fn=file_diagnostics,
        metadata_fn=metadata,
        runtime_diagnostics_fn=lambda: runtime_diagnostics(APP_VERSION),
        now_fn=now,
        log=log,
    )


def _launch_processing(task_id, terminology):
    with LOCK:
        ACTIVE_TASKS.add(task_id)
    threading.Thread(target=_run_processing, args=(task_id, terminology), daemon=True).start()


def _run_processing(task_id, terminology):
    """Run processing and guarantee that startup failures leave a terminal state."""
    logging = create_task_logging(TASKS, task_id, APP_VERSION)
    log = logging.session
    log.emit("run.started")
    log.flush()
    stop_sampling = threading.Event()

    def sample_loop():
        while not stop_sampling.is_set():
            log.emit("resource.sample", data={**sample_resources(TASKS), **log.status})
            log.flush()
            stop_sampling.wait(5)

    sampler = threading.Thread(target=sample_loop, daemon=True, name="task-resource-sampler")
    sampler.start()
    try:
        try:
            _processing_service(terminology, log=log).process(task_id)
            task = get_task(task_id)
            log.emit("run.finished", data={"status": task.get("status", "")})
        except Exception as exc:
            log.error(exc, code="TASK_FAILED")
            log.flush()
            task = get_task(task_id)
            message = str(exc)[:500]
            for source in task.get("files", []):
                if source.get("status") in ("queued", "processing"):
                    source["status"] = "failed"
                    source["error"] = message
                    source.setdefault("diagnostics", {})["error"] = message
                    source["progress"] = {
                        "percent": 100,
                        "stage": "failed",
                        "label": "解析失败",
                        "updated": now(),
                    }
            task["status"] = "partial"
            task["updated"] = now()
            save_task(task)
            log.emit("run.finished", level=LogLevel.ERROR, data={"status": task["status"]})
    finally:
        stop_sampling.set()
        sampler.join(timeout=1)
        log.close()
        with LOCK:
            ACTIVE_TASKS.discard(task_id)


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
            web_root = (ROOT / "web").resolve()
            static_path = (web_root / parsed.path.lstrip("/")).resolve()
            if (
                parsed.path.endswith((".js", ".css"))
                and static_path.is_relative_to(web_root)
                and static_path.is_file()
            ):
                content_type = mimetypes.guess_type(static_path.name)[0] or "application/octet-stream"
                if content_type.startswith("text/") or content_type in ("application/javascript", "text/javascript"):
                    content_type += "; charset=utf-8"
                return self.respond(200, static_path.read_bytes(), content_type)
            if parts == ["api", "rules"]:
                return self.respond(200, RULES)
            if parts == ["api", "health"]:
                return self.respond(200, {"application": "annual-check-workbench", "status": "ready", "version": APP_VERSION, "packaged": bool(getattr(sys, "frozen", False))})
            if parts == ["api", "terminology"]:
                return self.respond(200, {
                    "path": TERMINOLOGY.path,
                    "base_path": TERMINOLOGY.base_path,
                    "overlay_path": TERMINOLOGY.overlay_path,
                    "schema_version": TERMINOLOGY.schema_version,
                    "vocabulary_version": TERMINOLOGY.vocabulary_version,
                    "sha256": TERMINOLOGY.digest,
                    "warning": TERMINOLOGY.warning,
                    "term_count": len(TERMINOLOGY.entries),
                })
            if parts == ["api", "tasks"]:
                tasks = task_list_summaries()
                return self.respond(200, [
                    {**task, **task_metadata(task)}
                    for task in sorted(tasks, key=lambda item: item.get("created") or "", reverse=True)
                ])
            if len(parts) >= 3 and parts[:2] == ["api", "tasks"]:
                if len(parts) == 3:
                    return self.respond(404, {"error": "接口不存在"})
                use_view_snapshot = (
                    parts[3] == "view"
                    and not (len(parts) > 4 and parts[4] == "extractions")
                )
                task = get_view_task(parts[2]) if use_view_snapshot else get_task(parts[2])
                if parts[3] == "export":
                    for source in task.get("files", []):
                        for region in source.get("candidate_regions", []):
                            if "display_name" not in region:
                                region["display_name"] = region_name(region)
                if parts[3] == "view":
                    service = QueryService(current_version=APP_VERSION)
                    if len(parts) == 4:
                        return self.respond(200, service.task_view(task).to_dict())
                    if len(parts) == 5 and parts[4] == "results":
                        return self.respond(200, service.result_list(task, query).to_dict())
                    if len(parts) == 5 and parts[4] == "coverage":
                        return self.respond(200, [item.to_dict() for item in service.coverage(task)])
                    if len(parts) == 5 and parts[4] == "reviews":
                        return self.respond(200, service.reviews(task))
                    if len(parts) == 5 and parts[4] == "extractions":
                        extraction_service = ExtractionService(current_version=APP_VERSION)
                        return self.respond(200, extraction_service.task_view(task).to_dict())
                    if len(parts) == 6 and parts[4] == "results":
                        return self.respond(200, service.detail(task, parts[5]).to_dict())
                    if len(parts) == 6 and parts[4] == "extractions":
                        extraction_service = ExtractionService(current_version=APP_VERSION)
                        return self.respond(200, extraction_service.detail(task, parts[5]))
                    raise FileNotFoundError("视图接口不存在")
                if parts[3] == "diagnostics":
                    body = diagnostic_log(task, current_version=APP_VERSION, generated_at=now(),
                                          tasks_dir=TASKS).encode("utf-8")
                    return self.respond(200, body, "text/plain; charset=utf-8", "annual_report_diagnostics.txt")
                if parts[3] == "export":
                    mode = query.get("mode", ["full"])[0]
                    if task.get("stage", "reconciliation") == "reconciliation" and query.get("format") == ["json"]:
                        view = QueryService(current_version=APP_VERSION).task_view(task)
                        return self.respond(200, export_task_view(view), "application/json; charset=utf-8", "annual_check.json")
                    if mode in ("structured", "pending", "filtered") and task.get("stage") == "extraction":
                        output_format = query.get("format", ["xlsx"])[0]
                        if output_format not in ("xlsx", "json"):
                            raise ValueError("无效导出格式")
                        body = export_task_extraction(task, ("pending-json" if mode == "pending" else "json") if output_format == "json" else mode, query, current_version=APP_VERSION)
                        content_type = "application/json; charset=utf-8" if output_format == "json" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        extension = "json" if output_format == "json" else "xlsx"
                        return self.respond(200, body, content_type, "annual_extraction_" + mode + "." + extension)
                    if mode not in ("full", "filtered", "batch"):
                        raise ValueError("无效导出模式")
                    return self.respond(200, EXPORT_SERVICE.export_xlsx(task, mode, query), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "annual_check_" + mode + ".xlsx")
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
                task = _task_service().create_rerun(original, stage="reconciliation")
                terminology = TerminologyStore.load(
                    ROOT / "config" / "terminology.default.json", TERMINOLOGY_OVERLAY
                )
                _launch_processing(task["id"], terminology)
                return self.respond(201, {"id": task["id"]})
            if len(parts) == 4 and parts[:2] == ["api", "tasks"] and parts[3] == "reextract":
                original = get_task(parts[2])
                if original["status"] == "processing":
                    raise ValueError("请等原任务处理完成后再重新提取")
                task = _task_service().create_rerun(
                    original,
                    stage="extraction",
                    pipeline_version=GenericExtractionPipeline.version,
                )
                terminology = TerminologyStore.load(
                    ROOT / "config" / "terminology.default.json", TERMINOLOGY_OVERLAY
                )
                _launch_processing(task["id"], terminology)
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
                    payload = item.get_payload(decode=True)
                    (FILES / stored).write_bytes(payload)
                    files.append({"id": file_id, "name": name, "stored": stored, "status": "queued",
                                  "sha256": hashlib.sha256(payload).hexdigest()})
                if not files:
                    raise ValueError("请选择 PDF、DOCX 或 DOC 文件")
                terminology = TerminologyStore.load(
                    ROOT / "config" / "terminology.default.json", TERMINOLOGY_OVERLAY
                )
                task = _task_service().create(
                    files,
                    stage=upload_task_stage(query),
                    terminology=terminology,
                    pipeline_version=GenericExtractionPipeline.version,
                )
                _launch_processing(task["id"], terminology)
                return self.respond(201, {"id": task["id"]})
            if len(parts) == 6 and parts[:2] == ["api", "tasks"] and parts[3] == "extractions" and parts[5] == "confirm":
                task = get_task(parts[2])
                request = json.loads(body)
                allowed = ("standard_concept", "period", "scope", "currency", "unit")
                changes = {key: str(request[key]).strip() for key in allowed if key in request}
                extraction_service = ExtractionService(
                    current_version=APP_VERSION, timestamp=now()
                )
                for source in task.get("files", []):
                    try:
                        record = extraction_service.save_confirmation(
                            source,
                            record_id=parts[4],
                            decision=request.get("decision", "confirmed"),
                            reviewer=request.get("reviewer", ""),
                            reason=request.get("reason", ""),
                            changes=changes,
                        )
                    except FileNotFoundError:
                        continue
                    task["updated"] = now()
                    save_task(task)
                    return self.respond(200, record)
                raise FileNotFoundError("提取记录不存在")
            if (len(parts) == 7 and parts[:2] == ["api", "tasks"] and parts[3] == "view"
                    and parts[4] == "results" and parts[6] == "review"):
                task = get_task(parts[2])
                request = json.loads(body)
                for source in task.get("files", []):
                    try:
                        _, review = ReviewService(timestamp=now()).save(
                            source,
                            key=parts[5],
                            decision=request.get("decision", ""),
                            reviewer=request.get("reviewer", ""),
                            reason=request.get("reason", ""),
                            candidate_id=request.get("candidate_id"),
                        )
                    except KeyError:
                        continue
                    task["updated"] = now()
                    save_task(task)
                    return self.respond(200, ReviewView.from_decision(review).to_dict())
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
    try:
        ensure_tesseract(progress=lambda message: print(message, flush=True))
    except (ProvisionError, OSError) as exc:
        print("OCR runtime is unavailable; text PDF workflows remain available: " + str(exc), flush=True)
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
