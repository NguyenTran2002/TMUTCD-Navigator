"""Cell-by-cell diff between an extracted table sheet and a blind transcription.

The transcriber works from the sheet's render alone and writes one JSON file per sheet,
data/blind/<sheet-id>.json, in this shape:

    {
      "id": "table-2B-1-sheet-5",
      "caption": "Sizes and Colors of Regulatory Signs",
      "header_rows": [["Sign or Plaque", "Code", "Dimensions"]],
      "rows": [["No Parking", "R8-1", "24 x 30"]],
      "notes": ["1. Larger signs may be used."],
      "unreadable": ["what could not be read"]
    }

Footnote markers are written as a trailing superscript digit on the cell that carries them
("Delineators^5"); the diff compares them with the unit's row `footnotes`, in cell order.

Both sides are normalized before comparing (whitespace collapsed, normalize_text). A
difference that is only a dash variant (‐ - – — −), a times sign (x versus ×) or the
case of a letter is reported under its own reason, "dash", "times-sign" or "case", so a
reviewer can tell it apart from a wrong value ("text"). Equal row counts are aligned by
index; a mismatch is aligned with difflib on each row's first two cells, and the rows with
no match are reported as missing (in the extraction) or extra (in the transcription). A
column present on one side only is reported per row ("col-count"); trailing blank cells on
either side do not count.

The result, one entry per compared sheet, goes to data/parsed/tables-diff.json:

    {
      "table-2B-1-sheet-5": {
        "status": "pass" | "fail" | "no-blind",
        "diffs": [{"row": 3, "col": 1, "extracted": "...", "blind": "...", "reason": "text"}],
        "missing_rows": [{"key": "4", "cells": ["..."], "row": 3}],
        "extra_rows": [{"cells": ["..."], "row": 2}],
        "unreadable": ["what could not be read"]
      }
    }

`row` is 0-based over the data rows, negative for the header rows (-1 for the first) and
None on the id and note diffs; `col` is 0-based, None on row-level diffs. The reasons are
"text", "dash", "times-sign", "case", "footnote", "note", "col-count", "header-row" and
"id". tables-status.json then gains "blind" ("no-blind" when no blind check ran or found
a transcription) and "final" ("pass" only when the word check and this diff both pass,
"no-blind" when the extraction passed but no transcription was found yet, else "fail").
"""

import difflib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tmutcd_navigator.parser.pages import normalize_text

# The dash variants compared as themselves: hyphen, en dash, em dash, minus (the
# non-breaking hyphen is already a hyphen after normalize_text).
_DASHES = frozenset("‐-–—−")
# A trailing footnote marker on a blind cell: "Delineators^5".
_MARKER = re.compile(r"\^(\d+)$")
_WS = re.compile(r"\s+")


@dataclass
class BlindSheet:
    """One blind transcription, the shape documented in the module docstring."""

    id: str
    caption: str
    header_rows: list[list[str]]
    rows: list[list[str]]
    notes: list[str]
    unreadable: list[str]

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "BlindSheet":
        """The transcription from its JSON object; "id" must be present."""
        return cls(
            id=str(data["id"]),
            caption=str(data.get("caption") or ""),
            header_rows=[list(r) for r in data.get("header_rows") or []],
            rows=[list(r) for r in data.get("rows") or []],
            notes=[str(n) for n in data.get("notes") or []],
            unreadable=[str(u) for u in data.get("unreadable") or []],
        )


def load_blind(path: Path) -> BlindSheet | None:
    """The blind transcription at `path`, or None when the file is not there."""
    if not path.is_file():
        return None
    return BlindSheet.from_json(json.loads(path.read_text(encoding="utf-8")))


def cell_key(cell: str) -> str:
    """A cell ready for comparison: normalize_text with the whitespace collapsed."""
    return _WS.sub(" ", normalize_text(cell)).strip()


def cell_reason(a: str, b: str) -> str:
    """Why two differing cells are reported: "dash", "times-sign", "case" or "text".

    The cells are already cell_key'd. A position where both sides hold dash variants is
    "dash"; x versus × (in any case) is "times-sign"; a letter that differs in case only
    is "case"; anything else, or a length change, makes the whole cell "text".
    """
    if a == b:
        return ""
    if len(a) != len(b):
        return "text"
    saw_dash = saw_times = False
    for ca, cb in zip(a, b, strict=True):
        if ca == cb:
            continue
        if ca in _DASHES and cb in _DASHES:
            saw_dash = True
        elif {ca, cb} in ({"×", "x"}, {"×", "X"}):
            saw_times = True
        elif ca.casefold() != cb.casefold():
            return "text"
    if saw_times:
        return "times-sign"
    if saw_dash:
        return "dash"
    return "case"


def _blind_cell(cell: str) -> tuple[str, list[str]]:
    """A blind cell as (its text, its footnote markers): the trailing "^5" markers off."""
    text = _WS.sub(" ", cell).strip()
    markers: list[str] = []
    while m := _MARKER.search(text):
        markers.append(m.group(1))
        text = text[: m.start()].rstrip()
    return cell_key(text), markers[::-1]


def row_signature(cells: list[str]) -> str:
    """A row's alignment signature: its first two cells, normalized, joined with " | "."""
    return cell_key(" | ".join(cells[:2]))


def _align(n_ext: int, n_blind: int, sig_e: list[str], sig_b: list[str]) -> list[tuple[int, int]]:
    """The (extracted, blind) row pairs: by index when the counts match, else with difflib
    on the row signatures (a same-length replacement block pairs positionally)."""
    if n_ext == n_blind:
        return list(zip(range(n_ext), range(n_blind), strict=True))
    matcher = difflib.SequenceMatcher(None, sig_e, sig_b, autojunk=False)
    pairs: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            pairs.extend(zip(range(i1, i2), range(j1, j2), strict=True))
    return pairs


def _cell_diffs(
    row: int, ext_cells: list[str], blind_cells: list[str], markers: list[str] | None
) -> list[dict[str, Any]]:
    """The cell diffs of one row; the blind footnote markers are collected in column order
    into `markers`, when given (data rows). A column present on one side only, with a
    non-blank cell, is a "col-count" diff; trailing blank cells do not count."""
    parsed = [_blind_cell(c) if markers is not None else (cell_key(c), []) for c in blind_cells]
    diffs: list[dict[str, Any]] = []
    for j in range(max(len(ext_cells), len(parsed))):
        a = cell_key(ext_cells[j]) if j < len(ext_cells) else None
        b = parsed[j][0] if j < len(parsed) else None
        if markers is not None and j < len(parsed):
            markers.extend(parsed[j][1])
        if a is None or b is None:
            if a or b:
                diffs.append(
                    {"row": row, "col": j, "extracted": a, "blind": b, "reason": "col-count"}
                )
            continue
        if a == b:
            continue
        diffs.append(
            {"row": row, "col": j, "extracted": a, "blind": b, "reason": cell_reason(a, b)}
        )
    return diffs


def diff_sheet(unit: Mapping[str, Any], blind: BlindSheet | None) -> dict[str, Any]:
    """One sheet compared cell by cell; its entry for tables-diff.json.

    Without a blind file there is nothing to compare: the sheet is "no-blind".
    """
    if blind is None:
        return {
            "status": "no-blind",
            "diffs": [],
            "missing_rows": [],
            "extra_rows": [],
            "unreadable": [],
        }

    diffs: list[dict[str, Any]] = []
    if blind.id != unit.get("id"):
        diffs.append(
            {
                "row": None,
                "col": None,
                "extracted": unit.get("id"),
                "blind": blind.id,
                "reason": "id",
            }
        )

    ext_headers = unit.get("header_rows") or []
    for h in range(max(len(ext_headers), len(blind.header_rows))):
        row = -(h + 1)
        ext_row = ext_headers[h] if h < len(ext_headers) else None
        blind_row = blind.header_rows[h] if h < len(blind.header_rows) else None
        if ext_row is None or blind_row is None:
            diffs.append(
                {
                    "row": row,
                    "col": None,
                    "extracted": " | ".join(ext_row) if ext_row else None,
                    "blind": " | ".join(blind_row) if blind_row else None,
                    "reason": "header-row",
                }
            )
            continue
        diffs.extend(_cell_diffs(row, ext_row, blind_row, None))

    ext_rows = unit.get("rows") or []
    blind_rows = blind.rows
    pairs = _align(
        len(ext_rows),
        len(blind_rows),
        [row_signature(r["cells"]) for r in ext_rows],
        [row_signature(r) for r in blind_rows],
    )
    paired_e = {i for i, _ in pairs}
    paired_b = {j for _, j in pairs}
    for i, j in pairs:
        markers: list[str] = []
        diffs.extend(_cell_diffs(i, ext_rows[i]["cells"], blind_rows[j], markers))
        ext_foot = [str(f) for f in ext_rows[i].get("footnotes") or []]
        if ext_foot != markers:
            diffs.append(
                {
                    "row": i,
                    "col": None,
                    "extracted": " ".join(ext_foot),
                    "blind": " ".join(markers),
                    "reason": "footnote",
                }
            )
    missing_rows = [
        {"key": ext_rows[i]["key"], "cells": list(ext_rows[i]["cells"]), "row": i}
        for i in range(len(ext_rows))
        if i not in paired_e
    ]
    extra_rows = [
        {"cells": list(blind_rows[j]), "row": j}
        for j in range(len(blind_rows))
        if j not in paired_b
    ]

    ext_notes = [str(n) for n in unit.get("notes") or []]
    for k in range(max(len(ext_notes), len(blind.notes))):
        a = cell_key(ext_notes[k]) if k < len(ext_notes) else None
        b = cell_key(blind.notes[k]) if k < len(blind.notes) else None
        if a != b:
            diffs.append({"row": None, "col": None, "extracted": a, "blind": b, "reason": "note"})

    status = "pass" if not (diffs or missing_rows or extra_rows) else "fail"
    return {
        "status": status,
        "diffs": diffs,
        "missing_rows": missing_rows,
        "extra_rows": extra_rows,
        "unreadable": list(blind.unreadable),
    }


def diff_all(units: list[Mapping[str, Any]], blind_dir: Path) -> dict[str, dict[str, Any]]:
    """Every table unit of `units`, compared with its blind file when one is in blind_dir."""
    diff: dict[str, dict[str, Any]] = {}
    for unit in units:
        if unit.get("kind") != "table_sheet" or not unit.get("id"):
            continue
        diff[unit["id"]] = diff_sheet(unit, load_blind(blind_dir / f"{unit['id']}.json"))
    return diff


def update_statuses(
    statuses: dict[str, dict[str, Any]], diff: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Add "blind" and "final" to every status entry, in place.

    "final" is "pass" only when the word check and the blind diff both pass, "no-blind"
    when the extraction passed but no transcription was found yet, else "fail"; a sheet
    with no unit (the extraction failed, so there was nothing to compare) is "fail".
    """
    for sheet, status in statuses.items():
        entry = diff.get(sheet)
        if entry is None:
            status["blind"] = "no-blind"
            status["final"] = "fail"
            continue
        blind = entry["status"]
        status["blind"] = blind
        if blind == "no-blind":
            status["final"] = "no-blind"
        else:
            status["final"] = "pass" if status.get("status") == "pass" else "fail"
    return statuses


def markdown(statuses: dict[str, dict[str, Any]], diff: dict[str, dict[str, Any]]) -> str:
    """The Markdown table of the sheets that fail: the extraction, the blind diff, or both."""
    lines = [
        "| sheet | extraction | blind | diffs | missing | extra |",
        "|---|---|---|---|---|---|",
    ]
    for sheet, status in statuses.items():
        entry = diff.get(sheet)
        blind = entry["status"] if entry else "no-blind"
        if status.get("status") != "fail" and blind != "fail":
            continue
        lines.append(
            f"| {sheet} | {status.get('status', '?')} | {blind} "
            f"| {len(entry['diffs']) if entry else 0} | "
            f"{len(entry['missing_rows']) if entry else 0} | "
            f"{len(entry['extra_rows']) if entry else 0} |"
        )
    return "\n".join(lines) if len(lines) > 2 else "no failing sheets"
