#!/usr/bin/env python3
"""Read-only bridge for the vendored llm-research dashboard collector."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard.collector import collect_dashboard_data, format_dashboard_summary_lines  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", default=None)
    parser.add_argument("--tab", default="overview")
    parser.add_argument("--data-dir", default=None)
    args = parser.parse_args()
    data = collect_dashboard_data(
        project_root=args.project_root,
        tab=args.tab,
        data_dir=args.data_dir,
    )
    summary = format_dashboard_summary_lines(data["snapshot"])
    print(json.dumps({"snapshot": data["snapshot"], "details": data["details"], "summary": summary}, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
