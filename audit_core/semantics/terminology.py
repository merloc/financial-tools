"""Validated, user-editable terminology with a bundled fallback."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = {1, 2}
UPGRADABLE_VOCABULARY_VERSIONS = {"2026.2", "2026.3"}
STATEMENTS = {"资产负债表", "利润表", "收入表", "全面收入表", "现金流量表", "股东权益变动表", "合并股东权益变动表", "公司股东权益变动表", "附注"}
REQUIRED = {"id", "standard_name", "category", "statements", "aliases", "industries", "value_type", "enabled"}


class TerminologyStore:
    def __init__(self, entries, version, digest, warning=None, vocabulary_version="unknown", path=None):
        self.entries = entries
        self.version = version
        self.schema_version = version
        self.vocabulary_version = vocabulary_version
        self.digest = digest
        self.warning = warning
        self.path = str(path) if path else ""

    @classmethod
    def load(cls, default_path: Path, user_path: Path):
        user_path.parent.mkdir(parents=True, exist_ok=True)
        if not user_path.exists():
            shutil.copyfile(default_path, user_path)
        try:
            raw = user_path.read_bytes()
            data = json.loads(raw.decode("utf-8"))
            if str(data.get("vocabulary_version", "")) in UPGRADABLE_VOCABULARY_VERSIONS:
                default_data = json.loads(default_path.read_text(encoding="utf-8"))
                existing_ids = {term.get("id") for term in data.get("terms") or [] if isinstance(term, dict)}
                added = [dict(term) for term in default_data.get("terms") or []
                         if isinstance(term, dict) and term.get("id") not in existing_ids]
                default_by_id = {term["id"]: term for term in default_data.get("terms") or []
                                 if isinstance(term, dict) and term.get("id")}
                aliases_added = False
                for term in data.get("terms") or []:
                    if not isinstance(term, dict):
                        continue
                    defaults = default_by_id.get(term.get("id"))
                    if not defaults:
                        continue
                    aliases = list(term.get("aliases") or [])
                    for alias in defaults.get("aliases") or []:
                        if alias not in aliases:
                            aliases.append(alias)
                            aliases_added = True
                    term["aliases"] = aliases
                if added or aliases_added:
                    data["terms"] = [*(data.get("terms") or []), *added]
                    data["vocabulary_version"] = str(default_data.get("vocabulary_version") or "unknown")
                    user_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    raw = user_path.read_bytes()
            entries = cls.validate(data)
            return cls(entries, data["schema_version"], hashlib.sha256(raw).hexdigest(), None, str(data.get("vocabulary_version", "unknown")), user_path)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
            raw = default_path.read_bytes()
            data = json.loads(raw.decode("utf-8"))
            return cls(cls.validate(data), data["schema_version"], hashlib.sha256(raw).hexdigest(), f"术语配置无效，已使用内置默认词库；用户文件保留在 {user_path}。原因：{exc}", str(data.get("vocabulary_version", "unknown")), default_path)

    @staticmethod
    def validate(data):
        if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
            raise ValueError(f"不支持的 schema_version（支持 {sorted(SUPPORTED_SCHEMA_VERSIONS)}）")
        statements = data.get("statements", {})
        if not isinstance(statements, dict):
            raise ValueError("statements 必须为对象")
        for name, config in statements.items():
            if name not in STATEMENTS or not isinstance(config, dict):
                raise ValueError(f"statements 中的报表类别或配置无效：{name}")
            aliases = config.get("aliases", [])
            if not isinstance(aliases, list) or not all(isinstance(value, str) and value.strip() for value in aliases):
                raise ValueError(f"报表类别 {name} 的 aliases 必须为非空字符串数组")
        vocab_version = data.get("vocabulary_version", "legacy")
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
            if not isinstance(term["statements"], list) or any(x not in STATEMENTS for x in term["statements"]):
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
            import re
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

    def match(self, label, statement=None, industry=None):
        """Return exact, alias and configured-variant matches with explanations."""
        import re

        def normalize(value):
            value = re.sub(r"\s+", "", str(value or ""))
            value = value.replace("（", "(").replace("）", ")").replace("：", ":")
            return value.casefold()

        normalized = normalize(label)
        candidates = []
        for term in self.entries:
            if not term["enabled"]:
                continue
            if statement and term["statements"] and statement not in term["statements"]:
                continue
            if industry and term["industries"] and industry not in term["industries"] and "通用" not in term["industries"]:
                continue
            names = [(term["standard_name"], "exact"), *((name, "alias") for name in term["aliases"]), *((name, "variant") for name in term.get("variants", []))]
            for name, basis in names:
                if normalize(name) != normalized:
                    continue
                candidates.append({
                    "id": term["id"], "standard_name": term["standard_name"],
                    "category": term["category"], "value_type": term["value_type"],
                    "level": term.get("level", 0), "priority": term.get("priority", 0),
                    "match_basis": basis, "match_score": 1.0 if basis == "exact" else 0.95,
                    "matched_text": name,
                })
                break
        candidates.sort(key=lambda item: (-item["match_score"], -item["priority"], item["standard_name"]))
        return candidates

