"""Canonical envelope and compact diagnostics persistence."""
from __future__ import annotations

import hashlib
import json
from typing import Any
from pathlib import Path

from audit_core.contracts.results import UnifiedResultEnvelope


def persist_envelope(source: dict[str, Any], envelope: UnifiedResultEnvelope,
                     *, generated_version: str = "") -> None:
    source["result_envelope"] = envelope.to_dict()
    source["review_decisions"] = [review.to_dict() for review in envelope.reviews]
    if generated_version:
        source["generated_version"] = generated_version


class ResultPersistenceStage:
    def __init__(self, task_service: Any, application_version: str) -> None:
        self.task_service = task_service
        self.application_version = application_version

    def envelope(self, source: dict[str, Any], envelope: UnifiedResultEnvelope) -> None:
        full_ledger = getattr(envelope, "_full_rule_ledger", None)
        if full_ledger:
            task_id = str(source.get("task_id") or "task")
            source_id = str(source.get("id") or "source")
            path = self.task_service.tasks_dir / "rule_ledgers" / f"{task_id}-{source_id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(full_ledger, ensure_ascii=False, indent=2) + "\n"
            temp = path.with_suffix(path.suffix + ".tmp")
            temp.write_text(payload, encoding="utf-8")
            temp.replace(path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            source.setdefault("artifacts", {})["rule_ledger"] = str(path)
            envelope.coverage["reconciliation_ledger_ref"] = str(path)
            envelope.coverage["reconciliation_ledger_sha256"] = digest
            organizer = dict(envelope.diagnostics.get("organizer") or {})
            organizer["rule_ledger_ref"] = str(path)
            organizer["rule_ledger_sha256"] = digest
            envelope.diagnostics["organizer"] = organizer
            delattr(envelope, "_full_rule_ledger")
        persist_envelope(source, envelope, generated_version=self.application_version)

    def save(self, task: dict[str, Any]) -> None:
        self.task_service.save(task)

    def diagnostics(self, source: dict[str, Any], envelope: UnifiedResultEnvelope,
                    timings: dict[str, float]) -> None:
        source["diagnostics"]["recognized_statements"] = [
            {key: item.get(key) for key in (
                "name", "pages", "years", "periods", "scopes", "currency",
                "unit", "facts_count", "auto")}
            for item in envelope.catalog
        ]
        source["diagnostics"]["quality_report"] = source.get("quality_report", {})
        navigation = source.get("navigation") or {}
        source["diagnostics"]["navigation"] = {
            "status": navigation.get("status"),
            "toc_pages": list(navigation.get("toc_pages") or []),
            "targets": [{key: target.get(key) for key in (
                "name", "pdf_start_page", "pdf_end_page", "status", "mapping_method")}
                for target in navigation.get("targets", [])],
            "ocr": dict(navigation.get("ocr") or {}),
            "note_coverage": envelope.coverage.get("note_coverage", {}),
        }
        source["diagnostics"]["organizer"] = envelope.diagnostics.get("organizer", {})
        source["diagnostics"]["timings"] = timings
