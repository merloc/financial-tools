"""Explainable terminology matching for local report rows."""
from __future__ import annotations

import re


def normalize_label(value):
    text = re.sub(r"\s+", "", str(value or ""))
    text = text.replace("（", "(").replace("）", ")").replace("：", ":")
    return text.casefold()


def match_terms(store, label, statement=None, industry=None):
    normalized = normalize_label(label)
    candidates = []
    for term in store.entries:
        if not term.get("enabled", True):
            continue
        statements = term.get("statements", [])
        industries = term.get("industries", [])
        if statement and statements and statement not in statements:
            continue
        if industry and industries and industry not in industries and "通用" not in industries:
            continue
        names = [term.get("standard_name", ""), *term.get("aliases", []), *term.get("variants", [])]
        for name in names:
            if normalize_label(name) == normalized:
                basis = "exact" if name == term.get("standard_name") else ("variant" if name in term.get("variants", []) else "alias")
                candidates.append({
                    "id": term["id"], "standard_name": term["standard_name"],
                    "category": term.get("category", ""), "value_type": term.get("value_type", ""),
                    "level": term.get("level", 0), "priority": term.get("priority", 0),
                    "match_basis": basis, "match_score": 1.0 if basis == "exact" else 0.95,
                    "matched_text": name,
                })
                break
    candidates.sort(key=lambda x: (-x["match_score"], -x["priority"], x["standard_name"]))
    return candidates
