"""Compare historical task results by provenance and semantic identity."""
from __future__ import annotations

from collections import defaultdict
import re


def _document_hash(source):
    return source.get("sha256") or source.get("diagnostics", {}).get("input", {}).get("sha256") or ""


def semantic_key(source, result):
    evidence = result.get("evidence") or []
    first = evidence[0] if evidence else {}
    relation = "NOTE_LINK" if result.get("id", "").startswith(("NOTE-LINK-", "NOTE-PENDING-")) else result.get("engine", "")
    scope = result.get("scope", "")
    scope_name = scope.split()[0] if relation == "NOTE_LINK" else scope
    reference = re.sub(r"^(?:附注|附註)", "", result.get("note_reference", ""))
    if relation == "NOTE_LINK" and not reference:
        match = re.match(r"NOTE-(?:LINK|PENDING)-(\d+)-(\d+)-", result.get("id", ""))
        reference = (f"{match.group(1)}({match.group(2)})" if match and match.group(2) != "0"
                     else match.group(1) if match else "")
    return (source.get("name", ""), _document_hash(source), relation,
            first.get("table", ""), first.get("label") or result.get("description", ""),
            scope_name, reference)


def _periods(result):
    if not result.get("id", "").startswith(("NOTE-LINK-", "NOTE-PENDING-")):
        return ("",)
    return tuple(result.get("periods") or re.findall(r"20\d{2}", result.get("scope", ""))) or ("",)


def _pending_reason(result):
    if result.get("resolution_status") == "UNRESOLVED" or result.get("status") == "无法提取":
        return "parse_unresolved"
    if result.get("status") in ("待人工复核", "已解释/待确认"):
        return "reconciliation_review"
    return ""


def _entries(task):
    groups = defaultdict(list)
    for source in task.get("files", []):
        for result in source.get("results", []):
            for period in _periods(result):
                groups[(*semantic_key(source, result), period)].append(result)
    return groups


def compare_tasks(old, new):
    before, after = _entries(old), _entries(new)
    report = {"old_task_id": old.get("id"), "new_task_id": new.get("id"),
              "added": [], "resolved": [], "still_pending": [], "changed": [],
              "unchanged": [], "ambiguous": [], "reconciliation_review": [], "review_closed": [],
              "summary": {}, "validation_gaps": []}
    for key in sorted(before.keys() | after.keys()):
        old_results, new_results = before.get(key, []), after.get(key, [])
        identity = {"semantic_key": list(key), "old_ids": [r["id"] for r in old_results],
                    "new_ids": [r["id"] for r in new_results]}
        if len(old_results) > 1 or len(new_results) > 1:
            report["ambiguous"].append(identity)
            continue
        if not old_results:
            report["added"].append(identity)
            continue
        if not new_results:
            report["changed"].append({**identity, "reason": "no_new_match"})
            continue
        old_result, new_result = old_results[0], new_results[0]
        old_reason, new_reason = _pending_reason(old_result), _pending_reason(new_result)
        identity.update({"old_status": old_result.get("status"), "new_status": new_result.get("status"),
                         "old_reason": old_result.get("reason_code"), "new_reason": new_result.get("reason_code"),
                         "old_resolution_status": old_result.get("resolution_status"),
                         "new_resolution_status": new_result.get("resolution_status"),
                         "old_pending_kind": old_reason, "new_pending_kind": new_reason})
        if old_reason == "parse_unresolved" and not new_reason:
            report["resolved"].append(identity)
        elif new_reason == "parse_unresolved":
            report["still_pending"].append(identity)
        elif new_reason == "reconciliation_review":
            report["reconciliation_review"].append(identity)
        elif old_reason == "reconciliation_review" and not new_reason:
            report["review_closed"].append(identity)
        elif old_reason == "reconciliation_review":
            report["reconciliation_review"].append(identity)
        elif new_reason:
            report["still_pending"].append(identity)
        elif old_result.get("status") != new_result.get("status"):
            report["changed"].append(identity)
        else:
            report["unchanged"].append(identity)
    report["summary"] = {name: len(report[name]) for name in
                         ("added", "resolved", "still_pending", "changed", "unchanged", "ambiguous",
                          "reconciliation_review", "review_closed")}
    report["validation_gaps"] = [
        {"gate": "isolated_accuracy", "status": "NOT_EVALUATED",
         "reason": "no unseen report-level sample with independently verified source cells was supplied",
         "required_evidence": ["report hashes", "period-level source annotations", "review split history"]}
    ]
    return report
