#!/usr/bin/env python3
"""Batch extraction acceptance CLI.

The tool intentionally depends only on ``application.audit_api``.  All
directory scanning beyond the optional local --limit helper, processing,
metrics, rules and report generation live behind that frozen facade.
"""
from __future__ import annotations

import argparse
import faulthandler
import fnmatch
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from application import audit_api


def _timestamp_run_dir() -> str:
    return str(Path("产出") / "验收" / datetime.now().astimezone().strftime("%Y%m%d-%H%M%S"))


def _progress_printer(verbose: bool):
    def on_progress(event) -> None:
        if not verbose and event.stage not in {"done", "failed", "inventory"}:
            return
        prefix = f"[{event.file_index}/{event.file_total}]" if event.file_total else "[0/0]"
        path = f" {event.relative_path}" if event.relative_path else ""
        message = f" {event.message}" if event.message else ""
        print(f"{prefix}{path} ... {event.stage} {event.percent}%{message}", flush=True)
    return on_progress


def _first_paths_for_limit(input_dir: str, include: Iterable[str],
                           exclude: Iterable[str], limit: int) -> list[str]:
    """Resolve only the first N paths for the CLI --limit convenience.

    The facade performs authoritative filtering, hashing and de-duplication.
    This helper avoids scanning the whole directory twice when the caller only
    wants a small smoke subset.
    """
    root = Path(input_dir)
    if not root.is_dir() or limit <= 0:
        return []
    include_patterns = tuple(include) or ("*.pdf", "*.docx", "*.doc")
    exclude_patterns = tuple(exclude)
    paths: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if path.name.startswith("~$") or any(path.name.casefold().endswith(suffix) for suffix in (
            ".tmp", ".temp", ".part", ".crdownload",
        )):
            continue
        text = relative.as_posix()
        if not any(fnmatch.fnmatchcase(text, pattern) or fnmatch.fnmatchcase(path.name, pattern)
                   for pattern in include_patterns):
            continue
        if any(fnmatch.fnmatchcase(text, pattern) or fnmatch.fnmatchcase(path.name, pattern)
               for pattern in exclude_patterns):
            continue
        paths.append(str(path))
        if len(paths) >= limit:
            break
    return paths


def _run_request(args) -> audit_api.ReconciliationRunRequest:
    files = tuple(args.file or ())
    input_dir = None if files else args.input_dir
    if not files and args.limit:
        selected = _first_paths_for_limit(
            args.input_dir, args.include or (), args.exclude or (), args.limit,
        )
        files = tuple(selected)
        input_dir = None
    return audit_api.ReconciliationRunRequest(
        input_paths=files,
        input_dir=input_dir,
        include_patterns=tuple(args.include or ("*.pdf", "*.docx", "*.doc")),
        exclude_patterns=tuple(args.exclude or ()),
        output_dir=args.output_dir,
        mode=args.mode,
        execution=audit_api.ExecutionOptions(
            workers=args.workers,
            timeout_seconds=args.timeout_seconds,
            fail_fast=args.fail_fast,
            resume=args.resume,
            force=args.force,
            keep_workdir=args.keep_workdir,
            ocr_enabled=not args.no_ocr,
        ),
        acceptance=audit_api.AcceptanceOptions(
            profile=args.profile,
            rules_path=args.acceptance,
            baseline_path=args.baseline,
            golden_dir=args.golden_dir,
        ),
        terminology_overlay_path=args.terminology_overlay,
    )


def _export_formats(
    result: audit_api.ReconciliationRunResult,
    output_dir: str,
    formats: Iterable[str],
    *,
    include_facts: bool = True,
    full_details: bool = False,
) -> list[audit_api.ExportArtifact]:
    artifacts = []
    for format_name in formats:
        artifacts.append(audit_api.export_reconciliation_result(
            result,
            audit_api.ExportRequest(
                format=format_name,
                output_path=str(Path(output_dir) / "reports"),
                include_facts=include_facts,
                detail_mode="full" if full_details else "summary",
            ),
        ))
    return artifacts


def _batch_exit_code(result: audit_api.ReconciliationRunResult) -> int:
    if result.status == "cancelled":
        return 3
    if result.acceptance.status == "fail":
        return 1
    if result.status == "failed":
        return 3
    return 0


def _print_run_summary(result: audit_api.ReconciliationRunResult,
                       artifacts: Iterable[audit_api.ExportArtifact]) -> None:
    completed = sum(item.status == "done" for item in result.files)
    failed = sum(item.status == "failed" for item in result.files)
    print(
        f"batch: {len(result.files)} files, {completed} done, {failed} failed",
        flush=True,
    )
    print(f"acceptance: {result.acceptance.status.upper()}", flush=True)
    print(
        f"failures: {len(result.acceptance.failures)}, "
        f"warnings: {len(result.acceptance.warnings)}",
        flush=True,
    )
    if not result.acceptance.accuracy_evaluated:
        print(f"accuracy: not evaluated - {result.acceptance.accuracy_reason}", flush=True)
    report_paths = [
        artifact.path for artifact in artifacts
        if artifact.format in {"xlsx", "markdown", "json"}
    ]
    for path in report_paths:
        print(f"report: {path}", flush=True)


def _common_inventory_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input-dir", default="年报")
    parser.add_argument("--file", action="append", default=[])
    parser.add_argument("--include", action="append", default=[])
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--output-dir")


def _run_parser(parser: argparse.ArgumentParser) -> None:
    _common_inventory_args(parser)
    parser.add_argument("--mode", choices=("reconciliation", "extraction"), default="reconciliation")
    parser.add_argument("--profile", choices=("report", "smoke", "regression", "strict"),
                        default="report")
    parser.add_argument("--acceptance")
    parser.add_argument("--baseline")
    parser.add_argument("--golden-dir")
    parser.add_argument("--terminology-overlay")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--fail-fast", action="store_true")
    parser.add_argument("--timeout-seconds", type=int)
    parser.add_argument("--keep-workdir", action="store_true")
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--no-facts-csv", action="store_true")
    parser.add_argument("--full-details", action="store_true",
                        help="在 JSON 报告中显式内嵌完整 facts/checks/pending")
    parser.add_argument("--format", action="append", choices=("json", "csv", "xlsx", "markdown"),
                        default=[])
    parser.add_argument("--verbose", action="store_true")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="年报批量抽取验收工具")
    subparsers = parser.add_subparsers(dest="command", required=True)
    inventory = subparsers.add_parser("inventory", help="扫描、哈希并输出去重清单")
    _common_inventory_args(inventory)
    inventory.add_argument("--verbose", action="store_true")
    run = subparsers.add_parser("run", help="运行批量抽取和验收")
    _run_parser(run)
    compare = subparsers.add_parser("compare", help="比较基线与候选结果")
    compare.add_argument("--baseline", required=True)
    compare.add_argument("--candidate", required=True)
    compare.add_argument("--output-dir", required=True)
    compare.add_argument("--format", action="append", choices=("json", "csv", "xlsx", "markdown"),
                         default=[])
    compare.add_argument("--full-details", action="store_true",
                         help="在 JSON 报告中显式内嵌完整 facts/checks/pending")
    compare.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    try:
        capabilities = audit_api.inspect_capabilities()
        if getattr(args, "verbose", False):
            print(
                f"api={capabilities.api_version} app={capabilities.app_version} "
                f"pipeline={capabilities.pipeline_version} ocr={capabilities.ocr_available}",
                flush=True,
            )
        if args.command == "inventory":
            output_dir = args.output_dir or _timestamp_run_dir()
            request = audit_api.ReconciliationRunRequest(
                input_paths=tuple(args.file or ()),
                input_dir=None if args.file else args.input_dir,
                include_patterns=tuple(args.include or ("*.pdf", "*.docx", "*.doc")),
                exclude_patterns=tuple(args.exclude or ()),
                output_dir=output_dir,
                mode="inventory",
                acceptance=audit_api.AcceptanceOptions(profile="report"),
            )
            result = audit_api.run_reconciliation(request, progress=_progress_printer(False))
            audit_api.export_reconciliation_result(
                result,
                audit_api.ExportRequest(
                    format="json", output_path=str(Path(output_dir) / "reports"),
                ),
            )
            print(f"inventory: {len(result.files)} unique files", flush=True)
            print(f"manifest: {Path(output_dir) / 'inventory.json'}", flush=True)
            return 0

        if args.command == "run":
            if not args.output_dir:
                args.output_dir = _timestamp_run_dir()
            request = _run_request(args)
            fault_stream = None
            try:
                fault_path = Path(args.output_dir) / "logs" / "process_fault.log"
                fault_path.parent.mkdir(parents=True, exist_ok=True)
                fault_stream = fault_path.open("a", encoding="utf-8")
                faulthandler.enable(file=fault_stream)
            except OSError:
                fault_stream = None
            try:
                result = audit_api.run_reconciliation(
                    request, progress=_progress_printer(args.verbose),
                )
            finally:
                if fault_stream is not None:
                    faulthandler.disable()
                    fault_stream.close()
            formats = args.format or ["json", "csv", "xlsx", "markdown"]
            artifacts = _export_formats(
                result, args.output_dir, formats,
                include_facts=not args.no_facts_csv,
                full_details=args.full_details,
            )
            _print_run_summary(result, artifacts)
            return _batch_exit_code(result)

        baseline = audit_api.load_reconciliation_result(args.baseline)
        candidate = audit_api.load_reconciliation_result(args.candidate)
        comparison = audit_api.compare_reconciliation_results(baseline, candidate)
        candidate.comparison = comparison
        formats = args.format or ["json", "csv", "xlsx", "markdown"]
        artifacts = _export_formats(
            candidate, args.output_dir, formats, full_details=args.full_details,
        )
        print(
            f"compare: added={len(comparison.added_files)} "
            f"removed={len(comparison.removed_files)} "
            f"changed={len(comparison.changed_files)} "
            f"regressions={len(comparison.regressions)} "
            f"improvements={len(comparison.improvements)}",
            flush=True,
        )
        for artifact in artifacts:
            if artifact.format in {"xlsx", "json", "markdown"}:
                print(f"report: {artifact.path}", flush=True)
        return 1 if comparison.new_failures or comparison.regressions else 0
    except audit_api.AuditApiError as exc:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr, flush=True)
        if exc.details:
            print(f"details: {exc.details}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:
        print("cancelled", file=sys.stderr, flush=True)
        return 3
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr, flush=True)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
