"""End-to-end first-stage extraction pipeline."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from .amounts import amount_tokens, parse_amount
from .document import extract_document, recover_regions
from .layout import discover_candidates, region_name
from .navigation import navigate, PRIMARY_TARGETS
from .quality import assess_candidate
from .relations import evaluate_relations
from .models import ExtractionRecord
from .methods import OCR_METHODS
from .tables import reconstruct_rows
from .semantics import match_terms
from audit_core.facts import facts_from_records
from .structure import detect_sections, row_candidates


NOTE_PATTERN = re.compile(r"(?:附注|附註|注释|註釋)\s*([0-9]{1,3}(?:\s*[-－]\s*[0-9]{1,3})?(?:\s*\([0-9]+\))?)")


def _confidence(page, section, candidates, period, unit, amount_kind):
    factors = [
        (float(page.get("confidence", 0)), 0.2),
        (min(1.0, float(section.confidence or 0) + 0.08), 0.15),
        (1.0 if candidates else 0.25, 0.2),
        (1.0 if len(candidates) == 1 else 0.35, 0.2),
        (1.0 if period else 0.4, 0.1),
        (1.0 if unit else 0.55, 0.1),
        (1.0 if amount_kind not in ("invalid", "missing") else 0.25, 0.05),
    ]
    return round(sum(value * weight for value, weight in factors), 3)


def _period_for(index, count, periods):
    if index < len(periods):
        return periods[index]
    if len(periods) == 1:
        return periods[0]
    if count == 1 and periods:
        return periods[0]
    return ""


def extract_records(pages, source, meta, terminology, candidates=None):
    sections = detect_sections(pages, candidates)
    records, pending = [], []
    industry = meta.get("industry", "")
    for section_index, section in enumerate(sections):
        for page in _section_pages(section, pages):
            lines = [line.strip() for line in (page.get("raw") or page.get("text") or "").splitlines() if line.strip()]
            row_starts = []
            for line_index in range(len(lines)):
                term_matches = row_candidates(lines, line_index, terminology, section.name, industry)
                if not term_matches and not _unknown_row(lines, line_index):
                    continue
                subject, matched, span = term_matches[0] if term_matches else (lines[line_index].strip(), [], 1)
                if line_index and any(start <= line_index < start + previous_span for start, previous_span in row_starts):
                    continue
                row_starts.append((line_index, span))
                amount_lines = []
                expected_columns = max(1, len(section.columns))
                upper_bound = min(len(lines), line_index + span + 12)
                for candidate_index in range(line_index + span, upper_bound):
                    candidate_line = lines[candidate_index]
                    if amount_lines and (row_candidates(lines, candidate_index, terminology, section.name, industry) or _unknown_row(lines, candidate_index)):
                        break
                    # Financial statement tables often place note references on their own line.
                    if re.fullmatch(r"\d{1,3}(?:\s*/\s*\d{1,3})?(?:\s*\(\s*\d+\s*\))?", candidate_line):
                        if "/" in candidate_line or re.search(r"\(\s*\d+\s*\)", candidate_line):
                            continue
                    tokens = amount_tokens(candidate_line)
                    if tokens:
                        amount_lines.extend((token, candidate_line) for token in tokens)
                if not amount_lines:
                    continue
                if len(amount_lines) == expected_columns + 1:
                    first_value, first_line = amount_lines[0]
                    if first_value.isdigit() and int(first_value) <= 99 and first_line == lines[line_index + span]:
                        amount_lines = amount_lines[1:]
                ambiguous_columns = len(amount_lines) > expected_columns
                context = " ".join(lines[max(0, line_index - 2):line_index + span])
                note_match = NOTE_PATTERN.search(context)
                note_reference = note_match.group(1).replace(" ", "") if note_match else ""
                for value_index, (raw_amount, amount_line) in enumerate(amount_lines):
                    parsed, amount_kind = parse_amount(raw_amount)
                    column = section.columns[value_index] if value_index < len(section.columns) else {}
                    period = column.get("period") or _period_for(value_index % max(1, len(section.periods)), len(amount_lines), section.periods)
                    concept = matched[0]["standard_name"] if len(matched) == 1 else ""
                    confidence = _confidence(page, section, matched, period, section.unit, amount_kind)
                    reasons = []
                    if not matched:
                        reasons.append("unknown_concept")
                    elif len(matched) != 1:
                        reasons.append("multiple_concept_candidates")
                    if not period:
                        reasons.append("missing_period")
                    if not section.unit:
                        reasons.append("missing_unit")
                    if column.get("scope", "未知") == "未知":
                        reasons.append("missing_scope")
                    if page.get("method") in OCR_METHODS and page.get("confidence", 0) < 0.8:
                        reasons.append("low_ocr")
                    if page.get("ocr_conflicts"):
                        reasons.append("source_conflict")
                    if amount_kind in ("invalid", "missing", "dash"):
                        reasons.append("invalid_amount")
                    if ambiguous_columns:
                        reasons.append("column_alignment_uncertain")
                    if not reasons and confidence < 0.9:
                        reasons.append("low_confidence")
                    status = "extracted" if confidence >= 0.9 and not reasons else "review_required"
                    record = ExtractionRecord(
                        id=f"EXT-{source.get('id', 'source')}-{section_index + 1}-{page.get('page') or 'docx'}-{line_index + 1}-{value_index + 1}",
                        source_id=source.get("id", ""), source_name=source.get("name", ""),
                        raw_subject=subject, standard_concept=concept,
                        concept_candidates=[{k: v for k, v in item.items() if k in ("id", "standard_name", "category", "value_type", "match_basis", "match_score", "matched_text")} for item in matched],
                        raw_amount=raw_amount, normalized_value=str(parsed) if parsed is not None else None,
                        statement=section.name, report_category=section.name,
                        period=period, scope=column.get("scope") or (section.scopes[0] if section.scopes else "未知"),
                        currency=section.currency, unit=section.unit, note_reference=note_reference,
                        page=page.get("page"), location=page.get("location", f"第{page.get('page')}页第{line_index + 1}行"),
                        method=page.get("method", "unknown"), confidence=confidence, status=status,
                        match_basis=matched[0].get("match_basis", "") if len(matched) == 1 else "ambiguous",
                        conversion={"from_unit": section.unit, "to_unit": section.unit, "factor": "1"} if section.unit else None,
                        evidence={"page": page.get("page"), "location": page.get("location", ""), "text": f"{subject}  {raw_amount}", "line": amount_line, "method": page.get("method", "unknown"), "confidence": page.get("confidence", 0), "original_text": page.get("original_text", "")[:300], "ocr_alternative": (page.get("ocr_alternative") or {}).get("text", "")[:300]},
                        pending_reasons=reasons,
                    )
                    (records if status == "extracted" else pending).append(record.to_dict())
    catalog = []
    for section in sections:
        item = section.to_dict()
        item.update({"years": section.periods, "auto": bool(section.columns), "record_count": sum(r["statement"] == section.name and r["status"] == "extracted" for r in records), "pending_count": sum(r["statement"] == section.name for r in pending)})
        catalog.append(item)
    return catalog, records, pending


def _unknown_row(lines, index):
    label = lines[index].strip()
    if not label or len(label) > 60 or re.search(r"\d", label) or amount_tokens(label):
        return False
    if any(token in label for token in ("单位", "單位", "编制", "編製", "附注", "附註")):
        return False
    if len(label) < 2 or not re.search(r"[\u3400-\u9fffA-Za-z]", label):
        return False
    return any(amount_tokens(line) for line in lines[index + 1:index + 4])


def _section_pages(section, pages):
    page_numbers = set(section.pages)
    return [page for page in pages if page.get("page") in page_numbers] if any(number is not None for number in page_numbers) else pages


class ExtractionPipeline:
    version = "extraction-3"

    def __init__(self, terminology):
        self.terminology = terminology

    def run(self, path, source, meta, pages=None):
        pages = pages if pages is not None else extract_document(path)
        path = Path(path)
        navigation = {"status": "not_applicable", "targets": [], "toc_pages": [], "ocr": {}}
        if path.suffix.lower() == ".pdf" and path.is_file():
            navigation = navigate(path, pages)
        main_targets = [target for target in navigation.get("targets", [])
                        if target.get("name") in PRIMARY_TARGETS and target.get("pages")]
        focus_numbers = {number for target in main_targets for number in target["pages"]}
        focus_pages = [page for page in pages if page.get("page") in focus_numbers] if focus_numbers else pages
        candidates = discover_candidates(focus_pages)
        for candidate in candidates:
            page = next((item for item in focus_pages if item.get("page") == candidate.page), {})
            assess_candidate(candidate, page)
        # Target OCR has its own budget.  The general recovery pass remains a
        # fallback for reports whose TOC could not be verified.
        if not main_targets:
            recover_regions(path, focus_pages, candidates)
        for candidate in candidates:
            page = next((item for item in focus_pages if item.get("page") == candidate.page), {})
            previous_issues = candidate.issues[:]
            assess_candidate(candidate, page)
            reconstruct_rows(candidate, page)
            if candidate.recovery.get("accepted"):
                candidate.raw_text = page.get("raw", "")[:10000]
                assess_candidate(candidate, page)
                previous_issues = [issue for issue in previous_issues if issue not in ("possible_missing_numbers", "visual_content_without_text", "text_layer_suspect")]
            candidate.issues = list(dict.fromkeys(previous_issues + candidate.issues))
            if candidate.issues:
                candidate.status = "reading_defect"
        candidates = [candidate for candidate in candidates
                      if "visual_grid" in candidate.signals or "statement_title" in candidate.signals
                      or "aligned_columns" in candidate.signals and sum(len(row["cells"]) > 1 for row in candidate.table_rows) >= 2
                      or sum(len(row["cells"]) > 1 for row in candidate.table_rows) >= 3]
        catalog, records, pending = extract_records(focus_pages, source, meta, self.terminology, candidates)
        catalog = _merge_navigation_catalog(catalog, navigation, pages)
        navigation["note_coverage"] = _note_reference_coverage(records, pending)
        for candidate in candidates:
            structured_rows = sum(len(row["cells"]) > 1 for row in candidate.table_rows)
            if structured_rows >= 3 or (candidate.page in {number for section in catalog for number in section["pages"]} and structured_rows >= 1):
                candidate.status = "structure_recovered" if not candidate.issues else "reading_defect"
            else:
                candidate.issues.append("structure_uncertain")
                candidate.status = "field_pending"
        amount_facts = facts_from_records([*records, *pending], source, entity=meta.get("company", ""))
        relations = evaluate_relations(records, pending, catalog)
        relation_statuses = Counter(item.get("status", "unknown") for item in relations)
        relation_stats = {
            "rules_applicable": len(relations),
            "rules_executed": relation_statuses.get("consistent", 0) + relation_statuses.get("inconsistent", 0),
            "consistent": relation_statuses.get("consistent", 0),
            "inconsistent": relation_statuses.get("inconsistent", 0),
            "evidence_insufficient": relation_statuses.get("not_applicable", 0),
        }
        targets = navigation.get("targets", [])
        navigation_stats = {
            "toc_pages": navigation.get("toc_pages", []),
            "targets_located": sum(target.get("status") != "not_found" for target in targets),
            "targets_not_found": sum(target.get("status") == "not_found" for target in targets),
            "target_pages": sum(len(target.get("pages", [])) for target in targets),
            "target_ocr_pages": len((navigation.get("ocr") or {}).get("attempted_pages", [])),
            "toc_ocr_pages": len((navigation.get("ocr") or {}).get("toc_attempted_pages", [])),
            "unprocessed_target_pages": len((navigation.get("ocr") or {}).get("skipped", [])),
        }
        quality = {"pages_read": len(pages), "candidates_found": len(candidates),
                   "structures_recovered": sum(item.status == "structure_recovered" for item in candidates),
                   "reading_defects": sum(any(issue not in ("structure_uncertain",) for issue in item.issues) for item in candidates),
                   "unresolved_regions": [item.id for item in candidates if item.issues],
                   "navigation": navigation_stats,
                   "relation_stats": relation_stats,
                   "limitations": ([] if candidates else ["no_candidate_found"]) + ([] if main_targets else ["toc_navigation_fallback"])}
        regions = [item.to_dict() for item in candidates]
        for region in regions:
            region["display_name"] = region_name(region)
        stats = {"records": len(records), "pending": len(pending),
                 "methods": dict(Counter(page.get("method", "unknown") for page in pages)),
                 "navigation": navigation_stats, "relations": relation_stats}
        return {"pages": pages, "catalog": catalog, "candidate_regions": regions,
                "quality_report": quality, "extractions": records, "pending_items": pending,
                "relations": relations, "navigation": navigation, "facts": amount_facts,
                "pipeline_version": self.version, "stats": stats}


def _note_reference_coverage(records, pending):
    references = {}
    for record in records + pending:
        reference = str(record.get("note_reference") or "").strip()
        if not reference or record.get("statement") in ("附注", "补充资料"):
            continue
        item = references.setdefault(reference, {
            "note_reference": reference, "status": "pending_manual_review",
            "reason": "已从主表恢复引用编号；通用附注核对尚未形成可验证结论",
            "record_ids": [], "pages": [],
        })
        item["record_ids"].append(record.get("id"))
        if record.get("page") is not None and record["page"] not in item["pages"]:
            item["pages"].append(record["page"])
    return {"reference_count": len(references), "pending_count": len(references),
            "references": [references[key] for key in sorted(references)]}


def _merge_navigation_catalog(catalog, navigation, pages):
    page_by_number = {page.get("page"): page for page in pages if page.get("page") is not None}
    targets = {target.get("name"): target for target in navigation.get("targets", [])}
    for item in catalog:
        target = targets.get(item.get("name"))
        if not target:
            continue
        item["navigation_status"] = target.get("status")
        item["navigation_pdf_range"] = [target.get("pdf_start_page"), target.get("pdf_end_page")]
        item["navigation_mapping"] = target.get("mapping_method")
        item["navigation_verified_pages"] = target.get("verified_title_pages", [])
    present = {item.get("name") for item in catalog}
    for name, target in targets.items():
        if name in present or not target.get("pages"):
            continue
        first_page = page_by_number.get(target.get("pdf_start_page"), {})
        from .amounts import detect_currency_unit
        currency, unit = detect_currency_unit(first_page.get("raw") or first_page.get("text") or "")
        catalog.append({
            "name": name, "raw_title": target.get("entry_title") or name,
            "pages": target.get("pages", []), "locations": [], "periods": [], "scopes": [],
            "columns": [], "currency": currency, "unit": unit, "header_rows": [],
            "continuation_of": None, "confidence": 0.6, "evidence": [],
            "years": [], "auto": False, "record_count": 0, "pending_count": 0,
            "navigation_status": target.get("status"),
            "navigation_pdf_range": [target.get("pdf_start_page"), target.get("pdf_end_page")],
            "navigation_mapping": target.get("mapping_method"),
            "navigation_verified_pages": target.get("verified_title_pages", []),
            "resolution_status": "located_pending_note_reconciliation",
        })
    return catalog
