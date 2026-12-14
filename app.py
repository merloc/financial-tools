"""Annual-report workbench HTTP composition root.

Only startup, port fallback, routing, static assets and dependency assembly live
here. Task lifecycle, document processing, result queries, review decisions,
exports and diagnostics are application/presentation services.
"""
from __future__ import annotations

import json
import hashlib
import copy
import mimetypes
import os
import sys
import threading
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
from audit_core.extraction.tesseract_setup import ProvisionError, ensure_tesseract
from audit_core.extractor import GenericExtractionPipeline

from application.diagnostic_service import diagnostic_log
from application.processing_service import (
    file_diagnostics,
    metadata,
)
from application.task_service import (
    now,
    task_metadata as _task_metadata,
)
from application.task_runner import run_task
from application.processing_scheduler import (
    ProcessingScheduler,
    SchedulerQueueFull,
)
from application.task_actions import (
    decorate_export_regions, save_extraction_confirmation, save_review, source_file,
)
from application.bootstrap import assemble_web
from local_server import LocalHTTPServer, save_port
from application.extraction_export_service import export_task_extraction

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
SCHEDULER = None
MAX_UPLOAD = 100 * 1024 * 1024
DEFAULT_TASK_STAGE = "reconciliation"
ACQUISITION_MODES = {"extraction", "data", "data-only"}
def _assemble_services():
    return assemble_web(
        root=ROOT, data_dir=DATA, files_dir=FILES, tasks_dir=TASKS,
        template=TEMPLATE, version=APP_VERSION, terminology=TERMINOLOGY,
        terminology_overlay=TERMINOLOGY_OVERLAY, lock=LOCK,
        extract_fn=extract, file_diagnostics_fn=file_diagnostics,
        metadata_fn=metadata, now_fn=now)


WEB_SERVICES = _assemble_services()
RULES = WEB_SERVICES.rules
EXPORT_SERVICE = WEB_SERVICES.export


def _web_services():
    if WEB_SERVICES.task.tasks_dir == TASKS and WEB_SERVICES.processing.files_dir == FILES:
        return WEB_SERVICES
    return _assemble_services()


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
    return _web_services().task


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
    requested = task_ids if isinstance(task_ids, list) else []
    if SCHEDULER is not None:
        active = SCHEDULER.active_ids()
        queued = set(SCHEDULER.queued_ids())
        cancelled = [
            task_id for task_id in requested
            if task_id in queued and SCHEDULER.cancel(task_id)
        ]
    else:
        with LOCK:
            active = set(ACTIVE_TASKS)
        cancelled = []
    report = _task_service().delete(task_ids, active_task_ids=active)
    if SCHEDULER is not None and cancelled:
        failed_ids = {
            str(item.get("id") or "")
            for key in ("skipped", "failed")
            for item in report[key]
            if isinstance(item, dict)
        }
        for task_id in cancelled:
            task_path = TASKS / f"{task_id}.json"
            if task_id in failed_ids and task_path.is_file():
                try:
                    SCHEDULER.submit(task_id, _load_terminology())
                except Exception:
                    pass
    return report


def _processing_service(terminology=None, log=None):
    """Assemble the processing service from runtime dependencies."""
    service = copy.copy(_web_services().processing)
    service.log = log
    service.terminology = terminology or TERMINOLOGY
    return service


def _launch_processing(task_id, terminology):
    config = _web_services().scheduler_config
    if not config.enabled:
        with LOCK:
            ACTIVE_TASKS.add(task_id)
        def run_direct():
            try:
                _run_processing(task_id, terminology)
            finally:
                with LOCK:
                    ACTIVE_TASKS.discard(task_id)
        threading.Thread(target=run_direct, daemon=True).start()
        return
    _scheduler().submit(task_id, terminology)


def _run_processing(task_id, terminology):
    try:
        run_task(task_id=task_id, terminology=terminology, tasks_dir=TASKS,
                 version=APP_VERSION, logging_factory=_web_services().logging,
                 processing_service=_processing_service, get_task=get_task,
                 save_task=save_task, now=now)
    finally:
        with LOCK:
            ACTIVE_TASKS.discard(task_id)


def _load_terminology():
    return TerminologyStore.load(
        ROOT / "config" / "terminology.default.json", TERMINOLOGY_OVERLAY
    )


def _scheduler():
    global SCHEDULER
    if SCHEDULER is None:
        services = _web_services()
        SCHEDULER = ProcessingScheduler(
            task_service=services.task,
            tasks_dir=TASKS,
            run_item=_run_processing,
            terminology_loader=_load_terminology,
            config=services.scheduler_config,
            process_budget=services.process_budget,
            backpressure=services.backpressure,
            now_fn=now,
        )
        SCHEDULER.start()
    return SCHEDULER


def _queue_created_task(task, terminology, *, cleanup_uploads=False):
    try:
        _launch_processing(task["id"], terminology)
    except SchedulerQueueFull:
        _task_service().delete([task["id"]], active_task_ids=set())
        if cleanup_uploads:
            for source in task.get("files") or []:
                try:
                    (FILES / str(source.get("stored") or "")).unlink(missing_ok=True)
                except OSError:
                    pass
        raise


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
            if parts == ["api", "scheduler"]:
                return self.respond(200, _scheduler().snapshot().to_dict())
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
                    decorate_export_regions(task)
                if parts[3] == "view":
                    service = _web_services().query
                    if len(parts) == 4:
                        return self.respond(200, service.task_view(task).to_dict())
                    if len(parts) == 5 and parts[4] == "results":
                        return self.respond(200, service.result_list(task, query).to_dict())
                    if len(parts) == 5 and parts[4] == "coverage":
                        return self.respond(200, [item.to_dict() for item in service.coverage(task)])
                    if len(parts) == 5 and parts[4] == "reviews":
                        return self.respond(200, service.reviews(task))
                    if len(parts) == 5 and parts[4] == "extractions":
                        extraction_service = _web_services().extraction
                        return self.respond(200, extraction_service.task_view(task).to_dict())
                    if len(parts) == 6 and parts[4] == "results":
                        return self.respond(200, service.detail(task, parts[5]).to_dict())
                    if len(parts) == 6 and parts[4] == "extractions":
                        extraction_service = _web_services().extraction
                        return self.respond(200, extraction_service.detail(task, parts[5]))
                    raise FileNotFoundError("视图接口不存在")
                if parts[3] == "diagnostics":
                    body = diagnostic_log(task, current_version=APP_VERSION, generated_at=now(),
                                          tasks_dir=TASKS).encode("utf-8")
                    return self.respond(200, body, "text/plain; charset=utf-8", "annual_report_diagnostics.txt")
                if parts[3] == "export":
                    mode = query.get("mode", ["full"])[0]
                    if task.get("stage", "reconciliation") == "reconciliation" and query.get("format") == ["json"]:
                        view = _web_services().query.task_view(task)
                        return self.respond(200, export_task_view(view), "application/json; charset=utf-8", "annual_check.json")
                    if mode in ("structured", "pending", "filtered") and task.get("stage") == "extraction":
                        output_format = query.get("format", ["xlsx"])[0]
                        if output_format not in ("xlsx", "json"):
                            raise ValueError("无效导出格式")
                        body = export_task_extraction(task, ("pending-json" if mode == "pending" else "json") if output_format == "json" else mode, query, current_version=APP_VERSION, service=_web_services().extraction)
                        content_type = "application/json; charset=utf-8" if output_format == "json" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                        extension = "json" if output_format == "json" else "xlsx"
                        return self.respond(200, body, content_type, "annual_extraction_" + mode + "." + extension)
                    if mode not in ("full", "filtered", "batch"):
                        raise ValueError("无效导出模式")
                    return self.respond(200, EXPORT_SERVICE.export_xlsx(task, mode, query), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "annual_check_" + mode + ".xlsx")
                if parts[3] == "source" and len(parts) == 5:
                    path, name = source_file(task, parts[4], FILES)
                    typ = mimetypes.guess_type(name)[0] or "application/octet-stream"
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
                if original["status"] in ("queued", "processing"):
                    raise ValueError("请等原任务处理完成后再运行附注核对")
                task = _task_service().create_rerun(
                    original, stage="reconciliation", initial_status="queued",
                )
                terminology = TerminologyStore.load(
                    ROOT / "config" / "terminology.default.json", TERMINOLOGY_OVERLAY
                )
                _queue_created_task(task, terminology)
                return self.respond(201, {"id": task["id"]})
            if len(parts) == 4 and parts[:2] == ["api", "tasks"] and parts[3] == "reextract":
                original = get_task(parts[2])
                if original["status"] in ("queued", "processing"):
                    raise ValueError("请等原任务处理完成后再重新提取")
                task = _task_service().create_rerun(
                    original,
                    stage="extraction",
                    pipeline_version=GenericExtractionPipeline.version,
                    initial_status="queued",
                )
                terminology = TerminologyStore.load(
                    ROOT / "config" / "terminology.default.json", TERMINOLOGY_OVERLAY
                )
                _queue_created_task(task, terminology)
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
                    initial_status="queued",
                )
                _queue_created_task(task, terminology, cleanup_uploads=True)
                return self.respond(201, {"id": task["id"]})
            if len(parts) == 6 and parts[:2] == ["api", "tasks"] and parts[3] == "extractions" and parts[5] == "confirm":
                task = get_task(parts[2])
                request = json.loads(body)
                allowed = ("standard_concept", "period", "scope", "currency", "unit")
                changes = {key: str(request[key]).strip() for key in allowed if key in request}
                extraction_service = _web_services().extraction
                record = save_extraction_confirmation(
                    task, extraction_service, record_id=parts[4], request=request,
                    changes=changes, save=save_task, now=now)
                return self.respond(200, record)
            if (len(parts) == 7 and parts[:2] == ["api", "tasks"] and parts[3] == "view"
                    and parts[4] == "results" and parts[6] == "review"):
                task = get_task(parts[2])
                request = json.loads(body)
                review = save_review(task, _web_services().review, key=parts[5],
                                     request=request, save=save_task, now=now)
                return self.respond(200, review)
            self.respond(404, {"error": "接口不存在"})
        except (ValueError, FileNotFoundError, KeyError, json.JSONDecodeError) as exc:
            self.respond(400, {"error": str(exc)})
        except SchedulerQueueFull as exc:
            self.respond(429, {"error": str(exc)})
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
        scheduler = _scheduler()
        scheduler.recover()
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
            scheduler.stop(wait=False)
