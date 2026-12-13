"""ViewModel-only Excel and JSON export assembly."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from audit_core.extraction.document import extract_document
from presentation.export_factory import (
    LegacyExportFactory,
    VerificationExportFactory,
)
from presentation.json_export import export_task_view
from presentation.rule_catalog import load_rules
from report_profiles import money_defaults_for_company

from .query_service import QueryService


class ExportService:
    def __init__(
        self,
        *,
        root: Path,
        template: Path,
        current_version: str,
        now: Callable[[], str],
        rules: list[dict[str, Any]] | None = None,
    ) -> None:
        self.root = Path(root)
        self.template = Path(template)
        self.current_version = current_version
        self.now = now
        self.rules = rules if rules is not None else load_rules(self.template)

    def export_xlsx(self, task: dict[str, Any], mode: str, query: dict[str, Any]) -> bytes:
        service = QueryService(current_version=self.current_version)
        view = service.task_view(task)
        details = service.details(task)
        selected_keys = None
        if mode == "filtered":
            selected_keys = {item.key for item in service.result_list(task, query).items}
        defaults = {
            source.get("id"): money_defaults_for_company(source.get("company", ""))
            for source in task.get("files", [])
            if source.get("id")
        }
        factory = (
            VerificationExportFactory()
            if view.executionProfile == "achieve"
            else LegacyExportFactory()
        )
        return factory.build(
            task,
            view,
            details,
            mode=mode,
            query=query,
            rules=self.rules,
            defaults=defaults,
            selected_keys=selected_keys,
            now=self.now,
        )

    def export_json(self, task: dict[str, Any]) -> bytes:
        view = QueryService(current_version=self.current_version).task_view(task)
        return export_task_view(view)


__all__ = ["ExportService"]
