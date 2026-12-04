#!/usr/bin/env python3
"""Frozen-fact organizer regression CLI using the stable iteration facade."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from application.iteration_api import FrozenIterationRequest, run_frozen_iteration


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="冻结事实全量组织器回归")
    parser.add_argument("--task-root", action="append", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--expected-files", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        summary = run_frozen_iteration(FrozenIterationRequest(
            task_roots=tuple(args.task_root),
            output_dir=args.output_dir,
            expected_files=args.expected_files,
        ))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
