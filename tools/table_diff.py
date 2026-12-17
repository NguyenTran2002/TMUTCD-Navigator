"""Cell-by-cell diff of the extracted table sheets and the blind transcriptions.

    uv run tools/table_diff.py

Compares data/blind/<sheet-id>.json with the table units of data/parsed/units.jsonl,
writes data/parsed/tables-diff.json, adds "blind" and "final" to
data/parsed/tables-status.json, and prints a one-line summary with the Markdown table of
the failing sheets, ready for report.md.
"""

import argparse
import json
import sys
from pathlib import Path

from tmutcd_navigator.parser.table_diff import diff_all, markdown, update_statuses

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_UNITS = REPO_ROOT / "data" / "parsed" / "units.jsonl"
DEFAULT_STATUS = REPO_ROOT / "data" / "parsed" / "tables-status.json"
DEFAULT_BLIND = REPO_ROOT / "data" / "blind"
DEFAULT_DIFF = REPO_ROOT / "data" / "parsed" / "tables-diff.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--units", type=Path, default=DEFAULT_UNITS, help="units.jsonl")
    parser.add_argument("--status", type=Path, default=DEFAULT_STATUS, help="tables-status.json")
    parser.add_argument("--blind", type=Path, default=DEFAULT_BLIND, help="the blind folder")
    parser.add_argument("--out", type=Path, default=DEFAULT_DIFF, help="tables-diff.json to write")
    args = parser.parse_args(argv)

    units = [
        json.loads(line)
        for line in args.units.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    statuses = json.loads(args.status.read_text(encoding="utf-8"))
    diff = diff_all(units, args.blind)
    args.out.write_text(json.dumps(diff, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    update_statuses(statuses, diff)
    args.status.write_text(
        json.dumps(statuses, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    counts = {"pass": 0, "fail": 0, "no-blind": 0}
    for entry in diff.values():
        counts[entry["status"]] += 1
    print(
        f"sheets compared: {len(diff)} | pass: {counts['pass']} | "
        f"fail: {counts['fail']} | no-blind: {counts['no-blind']}"
    )
    print(markdown(statuses, diff))
    return 0


if __name__ == "__main__":
    sys.exit(main())
