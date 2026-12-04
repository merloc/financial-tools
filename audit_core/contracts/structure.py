"""Document structure contracts shared by extraction and organization stages."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


STRUCTURE_SCHEMA_VERSION = 1

STRUCTURE_NODE_KINDS = frozenset({
    "document",
    "report_section",
    "main_statement",
    "note_section",
    "note_heading",
    "note_continuation",
    "table",
    "continuation_table",
    "unknown_table",
    "management_section",
})

STRUCTURE_STATUSES = frozenset({"provisional", "final", "failed"})
SCAN_RUN_STATUSES = frozenset({"candidate", "confirmed", "filling", "filled", "failed"})


def _page_span(value: Any) -> list[int]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("page span must be a list or tuple")
    span = [int(item) for item in value]
    if len(span) not in (0, 2):
        raise ValueError("page span must contain zero or two pages")
    if len(span) == 2 and span[0] > span[1]:
        raise ValueError("page span start must not exceed end")
    return span


def _context(value: Any) -> dict[str, Any]:
    return dict(value or {})


@dataclass
class StructureNode:
    node_id: str
    kind: str
    title: str = ""
    page: int | None = None
    parent_id: str = ""
    children: list[str] = field(default_factory=list)
    span: list[int] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.0
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_id = str(self.node_id or "").strip()
        self.kind = str(self.kind or "").strip()
        self.parent_id = str(self.parent_id or "").strip()
        self.children = list(dict.fromkeys(str(item) for item in self.children if str(item)))
        self.span = _page_span(self.span)
        self.context = _context(self.context)
        self.evidence = [dict(item) for item in self.evidence if isinstance(item, dict)]
        self.confidence = round(float(self.confidence or 0), 4)
        if not self.node_id:
            raise ValueError("node_id is required")
        if self.kind not in STRUCTURE_NODE_KINDS:
            raise ValueError(f"unsupported structure node kind: {self.kind}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StructureNode":
        return cls(
            node_id=str(data.get("node_id") or ""),
            kind=str(data.get("kind") or ""),
            title=str(data.get("title") or ""),
            page=data.get("page"),
            parent_id=str(data.get("parent_id") or ""),
            children=list(data.get("children") or []),
            span=_page_span(data.get("span")),
            context=_context(data.get("context")),
            confidence=float(data.get("confidence") or 0),
            evidence=list(data.get("evidence") or []),
        )


@dataclass
class TableContext:
    context_kind: str = "unknown"
    statement_type: str = ""
    note_reference: str = ""
    note_title: str = ""
    parent_table_id: str = ""
    context_path: list[str] = field(default_factory=list)
    scope: str = "unknown"
    period: str = ""
    currency: str = ""
    unit: str = ""
    inheritance_basis: str = ""

    def __post_init__(self) -> None:
        self.context_kind = str(self.context_kind or "unknown")
        self.context_path = [str(item) for item in self.context_path if str(item)]
        self.scope = str(self.scope or "unknown")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TableContext":
        data = data or {}
        return cls(
            context_kind=str(data.get("context_kind") or "unknown"),
            statement_type=str(data.get("statement_type") or ""),
            note_reference=str(data.get("note_reference") or ""),
            note_title=str(data.get("note_title") or ""),
            parent_table_id=str(data.get("parent_table_id") or ""),
            context_path=[str(item) for item in data.get("context_path") or []],
            scope=str(data.get("scope") or "unknown"),
            period=str(data.get("period") or ""),
            currency=str(data.get("currency") or ""),
            unit=str(data.get("unit") or ""),
            inheritance_basis=str(data.get("inheritance_basis") or ""),
        )


@dataclass
class ScanRun:
    run_id: str
    start_page: int
    end_page: int
    section: str = ""
    status: str = "candidate"
    source: str = ""
    confidence: float = 0.0
    probe_pages: list[int] = field(default_factory=list)
    native_boundary_before: int | None = None
    native_boundary_after: int | None = None
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.run_id = str(self.run_id or "").strip()
        self.start_page = int(self.start_page)
        self.end_page = int(self.end_page)
        self.status = str(self.status or "candidate")
        self.probe_pages = sorted({int(item) for item in self.probe_pages if item is not None})
        self.evidence = [dict(item) for item in self.evidence if isinstance(item, dict)]
        self.confidence = round(float(self.confidence or 0), 4)
        if not self.run_id:
            raise ValueError("run_id is required")
        if self.start_page < 1 or self.end_page < self.start_page:
            raise ValueError("scan run page range is invalid")
        if self.status not in SCAN_RUN_STATUSES:
            raise ValueError(f"unsupported scan run status: {self.status}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScanRun":
        return cls(
            run_id=str(data.get("run_id") or ""),
            start_page=int(data.get("start_page") or 0),
            end_page=int(data.get("end_page") or 0),
            section=str(data.get("section") or ""),
            status=str(data.get("status") or "candidate"),
            source=str(data.get("source") or ""),
            confidence=float(data.get("confidence") or 0),
            probe_pages=list(data.get("probe_pages") or []),
            native_boundary_before=data.get("native_boundary_before"),
            native_boundary_after=data.get("native_boundary_after"),
            evidence=list(data.get("evidence") or []),
        )


@dataclass
class DocumentStructure:
    document_id: str
    document_sha256: str = ""
    nodes: list[StructureNode] = field(default_factory=list)
    root_node_ids: list[str] = field(default_factory=list)
    scan_runs: list[ScanRun] = field(default_factory=list)
    status: str = "provisional"
    structure_version: int = STRUCTURE_SCHEMA_VERSION
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.document_id = str(self.document_id or "").strip()
        self.nodes = [
            item if isinstance(item, StructureNode) else StructureNode.from_dict(item)
            for item in self.nodes
        ]
        self.scan_runs = [
            item if isinstance(item, ScanRun) else ScanRun.from_dict(item)
            for item in self.scan_runs
        ]
        self.root_node_ids = list(dict.fromkeys(
            str(item) for item in self.root_node_ids if str(item)
        ))
        self.status = str(self.status or "provisional")
        self.evidence = [dict(item) for item in self.evidence if isinstance(item, dict)]
        if not self.document_id:
            raise ValueError("document_id is required")
        if self.status not in STRUCTURE_STATUSES:
            raise ValueError(f"unsupported document structure status: {self.status}")
        if int(self.structure_version) != STRUCTURE_SCHEMA_VERSION:
            raise ValueError(f"unsupported structure schema version: {self.structure_version}")
        self.structure_version = int(self.structure_version)
        if not self.root_node_ids:
            self.root_node_ids = [
                node.node_id for node in self.nodes if not node.parent_id
            ]

    @property
    def node_by_id(self) -> dict[str, StructureNode]:
        return {node.node_id: node for node in self.nodes}

    def validate(self) -> list[str]:
        issues: list[str] = []
        node_by_id: dict[str, StructureNode] = {}
        for node in self.nodes:
            if node.node_id in node_by_id:
                issues.append(f"duplicate_node_id:{node.node_id}")
            node_by_id[node.node_id] = node
        for root_id in self.root_node_ids:
            if root_id not in node_by_id:
                issues.append(f"missing_root_node:{root_id}")
            elif node_by_id[root_id].parent_id:
                issues.append(f"root_node_has_parent:{root_id}")
        for node in self.nodes:
            if node.parent_id:
                parent = node_by_id.get(node.parent_id)
                if parent is None:
                    issues.append(f"missing_parent:{node.node_id}->{node.parent_id}")
                elif node.node_id not in parent.children:
                    issues.append(f"parent_children_mismatch:{parent.node_id}->{node.node_id}")
            for child_id in node.children:
                child = node_by_id.get(child_id)
                if child is None:
                    issues.append(f"missing_child:{node.node_id}->{child_id}")
                elif child.parent_id != node.node_id:
                    issues.append(f"child_parent_mismatch:{child_id}->{node.node_id}")
        for run in self.scan_runs:
            if run.run_id in {item.run_id for item in self.scan_runs if item is not run}:
                issues.append(f"duplicate_scan_run_id:{run.run_id}")
            if run.native_boundary_before is not None and run.native_boundary_before >= run.start_page:
                issues.append(f"invalid_boundary_before:{run.run_id}")
            if run.native_boundary_after is not None and run.native_boundary_after <= run.end_page:
                issues.append(f"invalid_boundary_after:{run.run_id}")
        return issues

    def require_valid(self) -> "DocumentStructure":
        issues = self.validate()
        if issues:
            raise ValueError("invalid document structure: " + ", ".join(issues))
        return self

    def with_status(self, status: str) -> "DocumentStructure":
        return DocumentStructure(
            document_id=self.document_id,
            document_sha256=self.document_sha256,
            nodes=list(self.nodes),
            root_node_ids=list(self.root_node_ids),
            scan_runs=list(self.scan_runs),
            status=status,
            structure_version=self.structure_version,
            evidence=list(self.evidence),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "document_sha256": self.document_sha256,
            "structure_version": self.structure_version,
            "status": self.status,
            "nodes": [node.to_dict() for node in self.nodes],
            "root_node_ids": list(self.root_node_ids),
            "scan_runs": [run.to_dict() for run in self.scan_runs],
            "evidence": list(self.evidence),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DocumentStructure":
        return cls(
            document_id=str(data.get("document_id") or ""),
            document_sha256=str(data.get("document_sha256") or ""),
            nodes=list(data.get("nodes") or []),
            root_node_ids=list(data.get("root_node_ids") or []),
            scan_runs=list(data.get("scan_runs") or []),
            status=str(data.get("status") or "provisional"),
            structure_version=int(data.get("structure_version") or STRUCTURE_SCHEMA_VERSION),
            evidence=list(data.get("evidence") or []),
        )


__all__ = [
    "DocumentStructure",
    "SCAN_RUN_STATUSES",
    "STRUCTURE_NODE_KINDS",
    "STRUCTURE_SCHEMA_VERSION",
    "STRUCTURE_STATUSES",
    "ScanRun",
    "StructureNode",
    "TableContext",
]
