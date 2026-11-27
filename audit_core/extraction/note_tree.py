"""Serializable note hierarchy assembled from recognized note headings."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from typing import Any, Iterator


@dataclass(frozen=True)
class NoteNode:
    """One explicit node in a financial-note hierarchy."""

    id: str
    namespace: str
    path: list[str]
    parent_path: list[str]
    scope: str
    scope_basis: str
    title: str
    page: int | None
    start_line: int
    end_line: int
    heading_bbox: Any = None
    continuation: bool = False
    parent_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NoteNode":
        return cls(
            id=str(data.get("id") or ""),
            namespace=str(data.get("namespace") or "financial_items"),
            path=list(data.get("path") or []),
            parent_path=list(data.get("parent_path") or []),
            scope=str(data.get("scope") or "unknown"),
            scope_basis=str(data.get("scope_basis") or "legacy_default"),
            title=str(data.get("title") or ""),
            page=data.get("page"),
            start_line=int(data.get("start_line") or 0),
            end_line=int(data.get("end_line") or 0),
            heading_bbox=data.get("heading_bbox"),
            continuation=bool(data.get("continuation")),
            parent_id=data.get("parent_id"),
        )

    def __getitem__(self, key: str) -> Any:
        """Keep compatibility with the earlier dict-shaped note tree API."""
        values = self.to_dict()
        if key not in values:
            raise KeyError(key)
        return values[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)

    def keys(self) -> Iterator[str]:
        return iter(self.to_dict())

    def __iter__(self) -> Iterator[str]:
        return self.keys()

    def __len__(self) -> int:
        return len(self.to_dict())


def build_note_tree(heads) -> list[NoteNode]:
    """Build stable note nodes and parent IDs from recognized headings."""
    nodes: list[NoteNode] = []
    by_scope_path: dict[tuple[str, tuple[str, ...]], str] = {}
    for head in heads:
        parent, child = head["ref"]
        path = [str(parent)] + ([str(child)] if child is not None else [])
        node_id = hashlib.sha256(
            f"{head['scope']}:{'/'.join(path)}:{head['page_number']}:{head['start']}".encode("utf-8")
        ).hexdigest()[:16]
        parent_path = path[:-1]
        nodes.append(NoteNode(
            id=node_id,
            namespace=head.get("namespace", "financial_items"),
            path=path,
            parent_path=parent_path,
            scope=head["scope"],
            scope_basis=head.get("scope_basis", "legacy_default"),
            title=head["title"],
            page=head["page_number"],
            start_line=head["start"],
            end_line=head["end"],
            heading_bbox=head.get("heading_bbox"),
            continuation=bool(head.get("continuation")),
            parent_id=by_scope_path.get((head["scope"], tuple(parent_path))),
        ))
        by_scope_path[(head["scope"], tuple(path))] = node_id
    return nodes
