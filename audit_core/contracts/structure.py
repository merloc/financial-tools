"""Document structure and table-context contracts."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


STRUCTURE_SCHEMA_VERSION = 1
STRUCTURE_NODE_KINDS = {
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
}


@dataclass
class StructureNode:
    node_id: str
    kind: str
    title: str = ""
    page: int | None = None
    parent_id: str | None = None
    children: list[str] = field(default_factory=list)
    span: list[int] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.0
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StructureNode":
        return cls(
            node_id=str(data.get("node_id") or ""),
            kind=str(data.get("kind") or "unknown_table"),
            title=str(data.get("title") or ""),
            page=data.get("page"),
            parent_id=data.get("parent_id"),
            children=[str(value) for value in data.get("children") or []],
            span=[int(value) for value in data.get("span") or []],
            context=dict(data.get("context") or {}),
            confidence=float(data.get("confidence") or 0),
            evidence=list(data.get("evidence") or []),
        )


@dataclass
class DocumentStructure:
    document_sha256: str = ""
    nodes: list[StructureNode] = field(default_factory=list)
    root_node_ids: list[str] = field(default_factory=list)
    schema_version: int = STRUCTURE_SCHEMA_VERSION

    def add_node(self, node: StructureNode) -> StructureNode:
        if any(item.node_id == node.node_id for item in self.nodes):
            raise ValueError(f"structure node_id 重复：{node.node_id}")
        if not node.node_id:
            raise ValueError("structure node_id 不能为空")
        if node.kind not in STRUCTURE_NODE_KINDS:
            raise ValueError(f"不支持的 structure node kind：{node.kind}")
        if node.parent_id:
            parent = self.get(node.parent_id)
            if parent is None:
                raise ValueError(f"structure parent 不存在：{node.parent_id}")
        self.nodes.append(node)
        if node.parent_id:
            parent = self.get(node.parent_id)
            parent.children.append(node.node_id)
        else:
            self.root_node_ids.append(node.node_id)
        return node

    def get(self, node_id: str | None) -> StructureNode | None:
        if not node_id:
            return None
        return next((item for item in self.nodes if item.node_id == node_id), None)

    def children(self, node_id: str) -> list[StructureNode]:
        node = self.get(node_id)
        if node is None:
            return []
        return [item for child_id in node.children if (item := self.get(child_id)) is not None]

    def context_path(self, node_id: str | None) -> list[str]:
        path = []
        node = self.get(node_id)
        seen = set()
        while node is not None and node.node_id not in seen:
            seen.add(node.node_id)
            if node.title:
                path.append(node.title)
            node = self.get(node.parent_id)
        return list(reversed(path))

    def of_kind(self, *kinds: str) -> list[StructureNode]:
        selected = set(kinds)
        return [item for item in self.nodes if item.kind in selected]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "document_sha256": self.document_sha256,
            "nodes": [item.to_dict() for item in self.nodes],
            "root_node_ids": list(self.root_node_ids),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "DocumentStructure":
        data = dict(data or {})
        structure = cls(
            schema_version=int(data.get("schema_version") or STRUCTURE_SCHEMA_VERSION),
            document_sha256=str(data.get("document_sha256") or ""),
            nodes=[StructureNode.from_dict(item) for item in data.get("nodes") or []],
            root_node_ids=[str(value) for value in data.get("root_node_ids") or []],
        )
        structure.validate()
        return structure

    def validate(self) -> None:
        by_id = {node.node_id: node for node in self.nodes}
        if len(by_id) != len(self.nodes):
            raise ValueError("structure node_id 重复")
        missing = {
            node.parent_id for node in self.nodes
            if node.parent_id and node.parent_id not in by_id
        }
        if missing:
            raise ValueError(f"structure parent 不存在：{sorted(missing)[0]}")
        invalid = {node.kind for node in self.nodes if node.kind not in STRUCTURE_NODE_KINDS}
        if invalid:
            raise ValueError(f"不支持的 structure node kind：{sorted(invalid)[0]}")
        if not all(node.node_id for node in self.nodes):
            raise ValueError("structure node_id 不能为空")
        expected_roots = {node.node_id for node in self.nodes if not node.parent_id}
        if set(self.root_node_ids) != expected_roots:
            raise ValueError("structure root_node_ids 与节点父子关系不一致")
        for parent in self.nodes:
            for child_id in parent.children:
                child = by_id.get(child_id)
                if child is None or child.parent_id != parent.node_id:
                    raise ValueError(f"structure children 与节点父子关系不一致：{parent.node_id}")


__all__ = [
    "DocumentStructure",
    "STRUCTURE_NODE_KINDS",
    "STRUCTURE_SCHEMA_VERSION",
    "StructureNode",
]
