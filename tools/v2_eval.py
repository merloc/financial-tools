#!/usr/bin/env python3
"""Fast standalone evaluator for the V2 structured financial audit engine."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audit_v2.pipeline import run_audit_v2


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate V2 structured audit engine on DOCX/PDF reports")
    parser.add_argument("--input-dir", default="年报/word", help="Directory containing .docx or .pdf files")
    args = parser.parse_args()

    files = sorted(
        p for p in Path(args.input_dir).iterdir()
        if p.is_file() and p.suffix.lower() in {".docx", ".pdf"} and not p.name.startswith("~$")
    )
    if not files:
        raise SystemExit(f"No .docx/.pdf files found in {args.input_dir}")

    print(f"V2 Structured Audit Evaluation ({len(files)} documents)")
    print("-" * 100)
    for path in files:
        res = run_audit_v2(path)
        s1 = res.level_stats("L1")
        s2 = res.level_stats("L2")
        s3 = res.level_stats("L3")
        elig2 = s2["total"] - s2["scope_not_disclosed"]
        print(f"{res.filename}")
        print(
            f"  elapsed={res.elapsed_seconds:.2f}s | tables={res.audit.parsed_tables}/{res.audit.source_top_tables} "
            f"| main_phys={res.structure_summary['main_physical_tables']} | note_nodes={res.structure_summary['note_outline_nodes']}"
        )
        print(
            f"  L1: exact={s1['exact_match']} round={s1['rounding_match']} mm={s1['mismatch']} / {s1['total']}"
        )
        print(
            f"  L2: exact={s2['exact_match']} round={s2['rounding_match']} mm={s2['mismatch']} "
            f"amb={s2['ambiguous']} nv={s2['not_verifiable']} scope_nd={s2['scope_not_disclosed']} "
            f"/ elig={elig2} ({s2['passed'] * 100 / max(1, elig2):.1f}%)"
        )
        print(
            f"  L3: exact={s3['exact_match']} round={s3['rounding_match']} mm={s3['mismatch']} / {s3['total']} "
            f"({s3['passed'] * 100 / max(1, s3['total']):.1f}%)"
        )


if __name__ == "__main__":
    main()
