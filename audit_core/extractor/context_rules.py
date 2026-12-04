"""Declarative context-rule interpretation for generic extraction."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from audit_core.config import load_config


def _normalize(value: Any) -> str:
    text = re.sub(r"\s+", "", str(value or ""))
    text = text.replace("（", "(").replace("）", ")").replace("：", ":")
    return text.strip(" |:：-—_")


@dataclass(frozen=True)
class ContextBinding:
    concept_id: str
    concept_name: str
    basis: str
    concept_kind: str = "contextual_role"
    rule_id: str = ""


class ContextRuleEngine:
    def __init__(self, payload: dict[str, Any]):
        if payload.get("schema_version") != 1 or not isinstance(payload.get("rules"), list):
            raise ValueError("context_rules schema_version 必须为 1，且 rules 必须是列表")
        self.payload = payload
        self.version = str(payload.get("rules_version") or "")
        self.non_concept_patterns = [
            re.compile(str(pattern))
            for pattern in payload.get("non_concept_patterns") or []
        ]
        self.rules = sorted(
            (dict(item) for item in payload.get("rules") or [] if item.get("enabled", True)),
            key=lambda item: (-int(item.get("priority") or 0), str(item.get("id") or "")),
        )
        ids = [str(item.get("id") or "") for item in self.rules]
        if not all(ids) or len(ids) != len(set(ids)):
            raise ValueError("context_rules 规则 ID 为空或重复")

    @classmethod
    def load(cls, manifest_path: str | None = None) -> "ContextRuleEngine":
        artifact = load_config("context_rules", manifest_path=manifest_path)
        return cls(artifact.payload)

    def is_non_concept_label(self, label: Any) -> bool:
        normalized = _normalize(label)
        return any(pattern.fullmatch(normalized) for pattern in self.non_concept_patterns)

    def binding(self, table: Any, row: Any, duplicate_labels: set[str],
                parent_label: str = "") -> ContextBinding | None:
        label = str(getattr(row, "label", "") or "")
        normalized = _normalize(label)
        if not normalized or self.is_non_concept_label(label):
            return None
        duplicate = label in duplicate_labels
        for rule in self.rules:
            when = dict(rule.get("when") or {})
            if when.get("statement_types") and table.statement_type not in when["statement_types"]:
                continue
            if when.get("label_present") and not normalized:
                continue
            if when.get("label_has_cjk_or_ascii") and not re.search(
                r"[\u3400-\u9fffA-Za-z]", normalized
            ):
                continue
            action = dict(rule.get("action") or {})
            if action.get("kind") != "contextual_role":
                continue
            basis = action.get("basis_duplicate") if duplicate else action.get("basis_unique")
            context_fields = list(action.get("context_fields") or []) if duplicate else []
            context_parts = []
            row_data = {
                "parent_label": _normalize(parent_label),
                "role": str(getattr(row, "role", "") or ""),
                "level": str(getattr(row, "level", 0)),
                "index": str(getattr(row, "index", 0)),
            }
            for field in context_fields:
                context_parts.append(row_data.get(str(field), ""))
            digest = hashlib.sha256(
                "|".join([
                    str(rule.get("id") or ""),
                    str(getattr(table, "id", "") or ""),
                    str(getattr(table, "title", "") or ""),
                    normalized,
                    *context_parts,
                ]).encode("utf-8")
            ).hexdigest()[:16]
            return ContextBinding(
                concept_id=f"{action.get('id_prefix') or 'context-'}{digest}",
                concept_name=label.strip(),
                basis=str(basis or "contextual_rule"),
                concept_kind="contextual_role",
                rule_id=str(rule.get("id") or ""),
            )
        return None

    def infer_statement(self, table: Any, terminology: Any, industry: str = "") -> dict[str, Any] | None:
        if terminology is None or table.statement_type != "未知表格":
            return None
        if not str(getattr(table, "title", "") or "").strip():
            return None
        policy = dict(self.payload.get("statement_inference") or {})
        min_rows = int(policy.get("min_matched_rows") or 2)
        min_score = float(policy.get("min_exact_score") or 0.98)
        min_dominance = float(policy.get("min_dominance") or 0.7)
        min_margin = int(policy.get("min_margin") or 2)
        statement_types = {
            "资产负债表", "利润表", "现金流量表", "收入表", "全面收入表", "股东权益变动表",
        }
        votes: dict[str, int] = {}
        matched_rows = 0
        evidence = []
        seen = set()
        for row in table.rows:
            label = _normalize(row.label)
            if not label or label in seen:
                continue
            seen.add(label)
            try:
                candidates = terminology.match(label, None, industry or None)
            except (AttributeError, TypeError, ValueError):
                candidates = []
            exact = [
                item for item in candidates
                if float(item.get("match_score") or 0) >= min_score
            ]
            available = {
                statement
                for item in exact
                for statement in item.get("statements") or ()
                if statement in statement_types
            }
            if len(available) != 1:
                continue
            statement = next(iter(available))
            votes[statement] = votes.get(statement, 0) + 1
            matched_rows += 1
            evidence.append({
                "label": row.label,
                "statement": statement,
                "concept_id": str(exact[0].get("id") or ""),
            })
        if matched_rows < min_rows or not votes:
            return None
        ordered = sorted(votes.items(), key=lambda item: (-item[1], item[0]))
        statement, count = ordered[0]
        next_count = ordered[1][1] if len(ordered) > 1 else 0
        dominance = count / matched_rows
        if dominance < min_dominance or count < min_rows or count - next_count < min_margin:
            return None
        return {
            "statement_type": statement,
            "basis": "repeated_exact_row_semantics",
            "matched_rows": matched_rows,
            "dominant_matches": count,
            "dominance": round(dominance, 3),
            "rows": evidence[:8],
        }


_DEFAULT_ENGINE: ContextRuleEngine | None = None


def default_context_engine() -> ContextRuleEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        _DEFAULT_ENGINE = ContextRuleEngine.load()
    return _DEFAULT_ENGINE


__all__ = ["ContextBinding", "ContextRuleEngine", "default_context_engine"]
