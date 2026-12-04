"""Validated terminology knowledge base with an explicit user overlay.

The bundled JSON file is the canonical terminology knowledge base.  An optional
user overlay may add aliases, disable a bundled term, or declare a new term,
but it never replaces the bundled snapshot and is never rewritten by loading.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from copy import deepcopy
from difflib import SequenceMatcher
from pathlib import Path

SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = {1, 2}
OVERLAY_DOCUMENT_TYPE = "terminology_overlay"
REQUIRED = {"id", "standard_name", "category", "statements", "aliases", "industries", "value_type", "enabled"}
FUZZY_MIN_SCORE = 0.72
AUTO_BIND_MIN_SCORE = 0.94
CHINESE_COMPAT = str.maketrans({
    "資": "资", "產": "产", "負": "负", "債": "债", "權": "权", "現": "现",
    "損": "损", "營": "营", "總": "总", "額": "额", "應": "应", "證": "证",
    "單": "单", "報": "报", "預": "预", "錄": "录", "國": "国", "餘": "余",
    "賬": "账", "淨": "净", "萬": "万", "億": "亿", "貨": "货", "幣": "币",
})


class TerminologyStore:
    def __init__(self, entries, version, digest, warning=None, vocabulary_version="unknown", path=None,
                 base_path=None, overlay_path=None):
        self.entries = entries
        self.version = version
        self.schema_version = version
        self.vocabulary_version = vocabulary_version
        self.digest = digest
        self.warning = warning
        self.path = str(path) if path else ""
        self.base_path = str(base_path) if base_path else ""
        self.overlay_path = str(overlay_path) if overlay_path else ""
        self._match_cache: dict[tuple[str, str, str], tuple[dict, ...]] = {}

    @classmethod
    def load(cls, default_path: Path, overlay_path: Path):
        """Load the bundled base and an optional explicit overlay.

        No file is created, copied or modified while loading. A full
        terminology snapshot format is ignored with a warning rather than
        merged into the current knowledge base.
        """
        default_path = Path(default_path)
        overlay_path = Path(overlay_path)
        base_data = json.loads(default_path.read_text(encoding="utf-8"))
        base_entries = cls.validate(deepcopy(base_data))
        warning = None
        effective_overlay = None
        if overlay_path.exists():
            try:
                overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
                entries = cls.apply_overlay(base_data, base_entries, overlay)
                effective_overlay = overlay
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
                entries = base_entries
                warning = (
                    "术语覆盖层无效，已使用内置知识库；用户文件保留在 "
                    f"{overlay_path}。原因：{exc}"
                )
        else:
            entries = base_entries
        digest_payload = {
            "base": base_data,
            "overlay": effective_overlay,
        }
        digest = hashlib.sha256(
            json.dumps(digest_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        effective_path = overlay_path if effective_overlay is not None else default_path
        return cls(
            entries,
            int(base_data["schema_version"]),
            digest,
            warning,
            str(base_data.get("vocabulary_version", "unknown")),
            effective_path,
            base_path=default_path,
            overlay_path=overlay_path if effective_overlay is not None else None,
        )

    @classmethod
    def apply_overlay(cls, base_data, base_entries, overlay):
        if not isinstance(overlay, dict) or overlay.get("document_type") != OVERLAY_DOCUMENT_TYPE:
            raise ValueError("术语覆盖层 document_type 必须为 terminology_overlay；完整快照格式不会自动合并")
        if type(overlay.get("schema_version")) is not int or overlay.get("schema_version") != 1:
            raise ValueError("术语覆盖层 schema_version 必须为 1")
        aliases = overlay.get("aliases", {})
        disabled = overlay.get("disabled", [])
        new_terms = overlay.get("terms", [])
        if not isinstance(aliases, dict):
            raise ValueError("术语覆盖层 aliases 必须为对象")
        if not isinstance(disabled, list) or not all(isinstance(item, str) and item.strip() for item in disabled):
            raise ValueError("术语覆盖层 disabled 必须为非空字符串数组")
        if not isinstance(new_terms, list) or not all(isinstance(item, dict) for item in new_terms):
            raise ValueError("术语覆盖层 terms 必须为对象数组")

        entries = deepcopy(base_entries)
        by_id = {entry["id"]: entry for entry in entries}
        unknown_disabled = [term_id for term_id in disabled if term_id not in by_id]
        if unknown_disabled:
            raise ValueError(f"术语覆盖层 disabled 含未知术语：{', '.join(unknown_disabled)}")
        for term_id in disabled:
            entries = [entry for entry in entries if entry["id"] != term_id]
            by_id.pop(term_id, None)

        for term_id, additions in aliases.items():
            if term_id not in by_id:
                raise ValueError(f"术语覆盖层 aliases 引用未知术语：{term_id}")
            if not isinstance(additions, list) or not all(isinstance(item, str) and item.strip() for item in additions):
                raise ValueError(f"术语 {term_id} 的覆盖别名必须为非空字符串数组")
            existing = by_id[term_id].setdefault("aliases", [])
            for alias in additions:
                if alias not in existing:
                    existing.append(alias)

        existing_ids = {entry["id"] for entry in entries}
        for term in new_terms:
            term_id = term.get("id")
            if not term_id or term_id in existing_ids:
                raise ValueError("术语覆盖层新增术语 ID 为空或与内置术语重复")
            entries.append(deepcopy(term))
            existing_ids.add(term_id)

        combined = {
            "schema_version": base_data["schema_version"],
            "vocabulary_version": base_data.get("vocabulary_version", "unknown"),
            "statements": base_data.get("statements", {}),
            "terms": entries,
        }
        return cls.validate(combined)

    @staticmethod
    def validate(data):
        if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
            raise ValueError(f"不支持的 schema_version（支持 {sorted(SUPPORTED_SCHEMA_VERSIONS)}）")
        statements = data.get("statements", {})
        if not isinstance(statements, dict):
            raise ValueError("statements 必须为对象")
        statement_names = set(statements)
        if not statement_names:
            raise ValueError("statements 必须至少声明一个报表类别")
        for name, config in statements.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(config, dict):
                raise ValueError(f"statements 中的报表类别或配置无效：{name}")
            aliases = config.get("aliases", [])
            if not isinstance(aliases, list) or not all(isinstance(value, str) and value.strip() for value in aliases):
                raise ValueError(f"报表类别 {name} 的 aliases 必须为非空字符串数组")
        vocab_version = data.get("vocabulary_version", "unknown")
        if not isinstance(vocab_version, str) or not vocab_version.strip():
            raise ValueError("vocabulary_version 必须为非空字符串")
        entries = data.get("terms")
        if not isinstance(entries, list):
            raise ValueError("terms 必须为数组")
        ids = set()
        for index, term in enumerate(entries):
            if not isinstance(term, dict) or not REQUIRED.issubset(term):
                raise ValueError(f"第 {index + 1} 条术语缺少必填字段")
            if not isinstance(term["id"], str) or not term["id"].strip() or term["id"] in ids:
                raise ValueError(f"第 {index + 1} 条术语 ID 为空或重复")
            ids.add(term["id"])
            if not isinstance(term["standard_name"], str) or not term["standard_name"].strip():
                raise ValueError(f"术语 {term['id']} 的 standard_name 无效")
            if not isinstance(term["category"], str) or not term["category"].strip() or not isinstance(term["value_type"], str) or not term["value_type"].strip():
                raise ValueError(f"术语 {term['id']} 的 category 或 value_type 无效")
            if not isinstance(term["aliases"], list) or not all(isinstance(x, str) and x.strip() for x in term["aliases"]):
                raise ValueError(f"术语 {term['id']} 的 aliases 必须为非空字符串数组")
            if not isinstance(term["statements"], list) or any(x not in statement_names for x in term["statements"]):
                raise ValueError(f"术语 {term['id']} 含未知报表类别")
            if not isinstance(term["industries"], list) or not isinstance(term["enabled"], bool):
                raise ValueError(f"术语 {term['id']} 的行业或启用状态无效")
            term.setdefault("variants", [])
            term.setdefault("level", 0)
            term.setdefault("parent_id", None)
            term.setdefault("priority", 0)
            term.setdefault("note_patterns", [])
            if not isinstance(term["variants"], list) or not all(isinstance(x, str) and x.strip() for x in term["variants"]):
                raise ValueError(f"术语 {term['id']} 的 variants 必须为非空字符串数组")
            if type(term["level"]) is not int or term["level"] < 0 or type(term["priority"]) is not int:
                raise ValueError(f"术语 {term['id']} 的 level 或 priority 无效")
            if term["parent_id"] is not None and not isinstance(term["parent_id"], str):
                raise ValueError(f"术语 {term['id']} 的 parent_id 无效")
            if not isinstance(term["note_patterns"], list) or not all(isinstance(x, str) for x in term["note_patterns"]):
                raise ValueError(f"术语 {term['id']} 的 note_patterns 必须为字符串数组")
            for pattern in term["note_patterns"]:
                if len(pattern) > 160:
                    raise ValueError(f"术语 {term['id']} 的附注匹配模式过长")
                re.compile(pattern)
        ids_to_terms = {term["id"]: term for term in entries}
        for term in entries:
            parent_id = term.get("parent_id")
            if parent_id and parent_id not in ids_to_terms:
                raise ValueError(f"术语 {term['id']} 的 parent_id 不存在")
            visited = {term["id"]}
            parent = parent_id
            while parent:
                if parent in visited:
                    raise ValueError(f"术语 {term['id']} 的 parent_id 存在循环")
                visited.add(parent)
                parent = ids_to_terms[parent].get("parent_id")
        return entries

    def aliases_for(self, standard_name, statement=None, industry=None):
        aliases = []
        for term in self.entries:
            if not term["enabled"] or term["standard_name"] != standard_name:
                continue
            if statement and term["statements"] and statement not in term["statements"]:
                continue
            if industry and term["industries"] and industry not in term["industries"]:
                continue
            aliases.extend(term["aliases"])
        return tuple(dict.fromkeys(aliases))

    @staticmethod
    def normalize_label(value):
        text = unicodedata.normalize("NFKC", str(value or "")).translate(CHINESE_COMPAT)
        text = re.sub(r"\s+", "", text).casefold()
        text = text.replace("（", "(").replace("）", ")").replace("：", ":")
        text = re.sub(r"[\(\[（【].*?[\)\]）】]", "", text)
        return re.sub(r"[^0-9a-z\u3400-\u9fff]", "", text)

    @staticmethod
    def _similarity(left, right):
        if not left or not right:
            return 0.0
        sequence = SequenceMatcher(None, left, right).ratio()
        character_sets = set(left), set(right)
        jaccard = len(character_sets[0] & character_sets[1]) / len(character_sets[0] | character_sets[1])
        return max(sequence, jaccard * 0.85 + sequence * 0.15)

    def match(self, label, statement=None, industry=None):
        """Return exact, normalized and conservative fuzzy candidates."""
        cache_key = (str(label or ""), str(statement or ""), str(industry or ""))
        cached = self._match_cache.get(cache_key)
        if cached is not None:
            return [dict(item) for item in cached]
        normalized = self.normalize_label(label)
        candidates = []
        for term in self.entries:
            if not term["enabled"]:
                continue
            if statement and term["statements"] and statement not in term["statements"]:
                continue
            if industry and term["industries"] and industry not in term["industries"]:
                continue
            names = [
                (term["standard_name"], "exact"),
                *((name, "alias") for name in term["aliases"]),
                *((name, "variant") for name in term.get("variants", [])),
            ]
            best = None
            for name, basis in names:
                normalized_name = self.normalize_label(name)
                if normalized_name == normalized:
                    score = 1.0 if name == label else 0.98
                    candidate_basis = basis if name == label else "normalized"
                    best = (score, candidate_basis, name)
                    break
                score = self._similarity(normalized, normalized_name)
                if score >= FUZZY_MIN_SCORE:
                    candidate = (score, "fuzzy", name)
                    if best is None or score > best[0]:
                        best = candidate
            if best is None:
                continue
            score, basis, matched_text = best
            candidates.append({
                "id": term["id"], "standard_name": term["standard_name"],
                "category": term["category"], "value_type": term["value_type"],
                "statements": list(term["statements"]),
                "level": term.get("level", 0), "priority": term.get("priority", 0),
                "match_basis": basis, "match_score": round(score, 4),
                "matched_text": matched_text,
            })
        # Exact and deterministic-normalized matches outrank fuzzy candidates.
        # Fuzzy search is only a fallback when no exact/normalized term exists.
        high_confidence = [item for item in candidates if item["match_score"] >= 0.98]
        if high_confidence:
            candidates = high_confidence
        candidates.sort(key=lambda item: (-item["match_score"], -item["priority"], item["standard_name"]))
        candidates = candidates[:5]
        for index, item in enumerate(candidates):
            margin = item["match_score"] - (candidates[1]["match_score"] if index == 0 and len(candidates) > 1 else 0.0)
            item["candidate_count"] = len(candidates)
            item["requires_review"] = bool(
                item["match_basis"] == "fuzzy"
                and (item["match_score"] < AUTO_BIND_MIN_SCORE or margin < 0.08)
            )
        self._match_cache[cache_key] = tuple(dict(item) for item in candidates)
        return candidates
