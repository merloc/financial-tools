"""Shared pure-deterministic helpers for L1 / L2 / L3 audit check engines."""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal

from audit_v2.models.checks import AuditCheck, CheckStatus, EvidenceRef, evaluate_numeric_status
from audit_v2.models.structure import LogicalTable, TableColumn, TableRow
from audit_v2.structure.text_utils import compact, to_simplified

# Strip leading section/line numbering markers ("一、", "1.", "(1)", "加：", "减：", "其中：", "- ").
_PREFIX_STRIP_RE = re.compile(
    r"^(?:[一二三四五六七八九十百]+[、.．]\s*|"
    r"[\(（][一二三四五六七八九十\d]+[）)]\s*|"
    r"\d+(?:\.\d+)*(?:[.、．]\s*|\s+(?!(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b))|"
    r"(?:其中|包括|加|减|含|less|add|plus|of\s+which|including)\s*[：:]\s*|"
    r"列报为\s*[“\"']?|"
    r"[-–—•·]\s*)",
    re.IGNORECASE,
)


def make_check_id(level: str, *parts: object) -> str:
    key = "|".join(str(p) for p in parts)
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    return f"{level}-{digest}"


def normalize_acct_label(label: str) -> str:
    """Normalize an accounting line label for deterministic exact/canonical matching."""
    s = to_simplified(label or "").strip()
    s = re.sub(r"\s+", " ", s)
    # Remove trailing footnote markers or colons.
    s = s.rstrip("：: ")
    prev = None
    while prev != s:
        prev = s
        s = _PREFIX_STRIP_RE.sub("", s).strip()
        s = s.strip("“”\"'")
    # Normalize common punctuation differences.
    s = s.replace("（", "(").replace("）", ")")
    return compact(s).lower()


def strip_label_prefix(label: str) -> str:
    s = to_simplified(label or "").strip()
    prev = None
    while prev != s:
        prev = s
        s = _PREFIX_STRIP_RE.sub("", s).strip()
    return s.rstrip("：: ")


def row_ev(row: TableRow, col_idx: int, role: str) -> EvidenceRef:
    return EvidenceRef(
        table_no=row.phys_table_no,
        row_idx=row.phys_row_idx,
        col_idx=col_idx,
        label=row.label,
        raw_text=row.raw_cells.get(col_idx, ""),
        value=row.values.get(col_idx),
        role=role,
    )


def build_numeric_check(
    *,
    level: str,
    category: str,
    statement_or_note: str,
    scope: str,
    period: str,
    title: str,
    formula: str,
    calculated: Decimal,
    disclosed: Decimal,
    tolerance: Decimal,
    currency: str,
    unit: str,
    evidence: list[EvidenceRef],
    id_parts: tuple[object, ...] = (),
    reason: str = "",
    metadata: dict | None = None,
) -> AuditCheck:
    status, diff = evaluate_numeric_status(calculated, disclosed, tolerance)
    cid = make_check_id(level, statement_or_note, scope, period, title, *id_parts)
    if not reason:
        if status == CheckStatus.EXACT_MATCH:
            reason = "exact_match"
        elif status == CheckStatus.ROUNDING_MATCH:
            reason = f"rounding_diff({diff})"
        else:
            reason = f"numeric_mismatch({diff})"
    return AuditCheck(
        check_id=cid,
        level=level,
        category=category,
        statement_or_note=statement_or_note,
        scope=scope,
        period=period,
        title=title,
        formula=formula,
        calculated=calculated,
        disclosed=disclosed,
        difference=diff,
        tolerance=tolerance,
        status=status,
        reason=reason,
        currency=currency,
        unit=unit,
        evidence=evidence,
        metadata=dict(metadata or {}),
    )


def format_col_period(col: TableColumn) -> str:
    if col.period.label:
        return col.period.label
    if col.header_path:
        return " / ".join(col.header_path)
    return f"col_{col.col_idx}"


def format_sum_formula(terms: list[tuple[str, Decimal, int]]) -> str:
    """Format a human-readable formula string from (label, value, sign) terms."""
    if not terms:
        return ""
    parts: list[str] = []
    for idx, (label, val, sign) in enumerate(terms):
        short_lbl = label[:24]
        eff_val = val * sign
        if idx == 0:
            prefix = "-" if sign < 0 else ""
            parts.append(f"{prefix}{short_lbl}({val})")
        else:
            op = "+" if sign >= 0 else "-"
            parts.append(f"{op} {short_lbl}({val})")
    return " ".join(parts)
