"""The cell-by-cell diff of an extracted table sheet and a blind transcription."""

import json

import pytest

from tmutcd_navigator.parser.table_diff import (
    BlindSheet,
    cell_key,
    cell_reason,
    diff_all,
    diff_sheet,
    load_blind,
    markdown,
    row_signature,
    update_statuses,
)

SHEET = "table-2B-1-sheet-5"


def unit(rows, header=None, footnotes=None, notes=None, id_=SHEET):
    """A table_sheet unit as units.jsonl holds it."""
    return {
        "id": id_,
        "kind": "table_sheet",
        "part": 2,
        "chapter": "2B",
        "section": "2B.23",
        "section_title": None,
        "number": 5,
        "ptype": None,
        "text": "",
        "sentences": None,
        "rows": [
            {
                "key": str(i + 1),
                "cells": list(r),
                "spans": [],
                "footnotes": list((footnotes or {}).get(str(i + 1), [])),
                "struck": [],
                "deleted": False,
            }
            for i, r in enumerate(rows)
        ],
        "header_rows": header,
        "notes": notes,
        "labels": None,
        "caption": "Test table",
    }


def blind(rows, header=None, notes=None, unreadable=None, id_=SHEET):
    """A blind transcription in the shape the transcriber writes."""
    return BlindSheet(
        id=id_,
        caption="Test table",
        header_rows=header or [],
        rows=rows,
        notes=notes or [],
        unreadable=unreadable or [],
    )


def test_identical_sheets_pass():
    u = unit([["No Parking", "R8-1", "24 x 30"]], header=[["Sign or Plaque", "Code", "Dims"]])
    b = blind([["No Parking", "R8-1", "24 x 30"]], header=[["Sign or Plaque", "Code", "Dims"]])
    assert diff_sheet(u, b) == {
        "status": "pass",
        "diffs": [],
        "missing_rows": [],
        "extra_rows": [],
        "unreadable": [],
    }


def test_whitespace_does_not_diff():
    u = unit([["Traffic  Control", "R8-1"]])
    b = blind([["Traffic Control", "R8-1"]])
    assert diff_sheet(u, b)["status"] == "pass"
    assert cell_key("  a \t b ") == "a b"


def test_a_wrong_number_fails_with_reason_text():
    u = unit([["No Parking", "R8-1", "24 x 30"]])
    b = blind([["No Parking", "R8-1", "24 x 36"]])
    entry = diff_sheet(u, b)
    assert entry["status"] == "fail"
    assert entry["diffs"] == [
        {"row": 0, "col": 2, "extracted": "24 x 30", "blind": "24 x 36", "reason": "text"}
    ]


def test_a_dash_variant_mismatch_is_reason_dash():
    u = unit([["5 — 10", "R8-1"]])  # em dash in the extraction
    b = blind([["5 - 10", "R8-1"]])  # hyphen in the transcription
    assert diff_sheet(u, b)["diffs"][0]["reason"] == "dash"
    assert cell_reason("a–b", "a-b") == "dash"  # en dash versus hyphen


def test_a_times_sign_mismatch_is_reason_times_sign():
    u = unit([["24 x 30"]])
    b = blind([["24 × 30"]])
    assert diff_sheet(u, b)["diffs"][0]["reason"] == "times-sign"
    assert cell_reason("24x30", "24×30") == "times-sign"


def test_a_case_difference_is_reason_case():
    u = unit([["no parking", "R8-1"]])
    b = blind([["No Parking", "R8-1"]])
    entry = diff_sheet(u, b)
    assert [d["reason"] for d in entry["diffs"]] == ["case"]


def test_text_wins_over_the_cosmetic_classes():
    assert cell_reason("24-30", "24–36") == "text"
    assert cell_reason("abcd", "abce") == "text"
    assert cell_reason("ab", "abc") == "text"  # a length change


def test_a_missing_middle_row_is_aligned_and_reported():
    rows = [["a-1", "x"], ["b-2", "y"], ["c-3", "z"], ["d-4", "w"]]
    u = unit(rows)
    b = blind([rows[0], rows[2], rows[3]])
    entry = diff_sheet(u, b)
    assert entry["status"] == "fail"
    assert entry["missing_rows"] == [{"key": "2", "cells": ["b-2", "y"], "row": 1}]
    assert entry["extra_rows"] == []
    assert entry["diffs"] == []


def test_an_extra_row_is_reported():
    u = unit([["a-1", "x"], ["c-3", "z"]])
    b = blind([["a-1", "x"], ["b-2", "y"], ["c-3", "z"]])
    entry = diff_sheet(u, b)
    assert entry["extra_rows"] == [{"cells": ["b-2", "y"], "row": 1}]
    assert entry["missing_rows"] == []
    assert entry["diffs"] == []


def test_row_signatures_use_the_first_two_cells():
    assert row_signature(["No Parking", "R8-1", "24 x 30"]) == "No Parking | R8-1"
    assert row_signature(["No Parking"]) == "No Parking"


def test_footnote_markers_match_the_row_footnotes():
    u = unit([["Delineators", "Green"]], footnotes={"1": ["5"]})
    b = blind([["Delineators^5", "Green"]])
    assert diff_sheet(u, b)["status"] == "pass"


def test_a_wrong_footnote_marker_is_reason_footnote():
    u = unit([["Delineators", "Green"]], footnotes={"1": ["5"]})
    b = blind([["Delineators^6", "Green"]])
    entry = diff_sheet(u, b)
    assert entry["diffs"] == [
        {"row": 0, "col": None, "extracted": "5", "blind": "6", "reason": "footnote"}
    ]


def test_a_missing_footnote_marker_is_reason_footnote():
    u = unit([["Delineators", "Green"]], footnotes={"1": ["5"]})
    b = blind([["Delineators", "Green"]])
    entry = diff_sheet(u, b)
    assert entry["diffs"][0]["reason"] == "footnote"
    assert entry["diffs"][0]["blind"] == ""


def test_no_blind_file_is_no_blind():
    u = unit([["a"]])
    assert diff_sheet(u, None) == {
        "status": "no-blind",
        "diffs": [],
        "missing_rows": [],
        "extra_rows": [],
        "unreadable": [],
    }


def test_load_blind_reads_a_file_or_gives_none(tmp_path):
    path = tmp_path / "t.json"
    assert load_blind(path) is None
    path.write_text(json.dumps({"id": "t", "rows": [["a"]]}), encoding="utf-8")
    b = load_blind(path)
    assert b is not None
    assert b.id == "t"
    assert b.rows == [["a"]]
    assert b.notes == [] and b.unreadable == []
    path.write_text(json.dumps({"rows": [["a"]]}), encoding="utf-8")
    with pytest.raises(KeyError):
        load_blind(path)


def test_a_column_shorter_by_a_present_cell_is_col_count():
    u = unit([["a", "1", "2"]])
    b = blind([["a", "1"]])
    entry = diff_sheet(u, b)
    assert entry["diffs"] == [
        {"row": 0, "col": 2, "extracted": "2", "blind": None, "reason": "col-count"}
    ]


def test_trailing_blank_cells_do_not_count():
    u = unit([["a", "1", ""]])
    b = blind([["a", "1"]])
    assert diff_sheet(u, b)["status"] == "pass"


def test_header_rows_are_compared_at_negative_rows():
    u = unit([["a"]], header=[["Sign or Plaque", "Code"]])
    b = blind([["a"]], header=[["Sign or Plaque", "Code x"]])
    entry = diff_sheet(u, b)
    assert entry["diffs"] == [
        {"row": -1, "col": 1, "extracted": "Code", "blind": "Code x", "reason": "text"}
    ]


def test_notes_are_compared_with_reason_note():
    u = unit([["a"]], notes=["1. Larger signs may be used."])
    b = blind([["a"]], notes=["1. Larger signs."])
    assert [d["reason"] for d in diff_sheet(u, b)["diffs"]] == ["note"]
    # the extraction holds no notes today; a sheet without notes matches empty ones
    assert diff_sheet(unit([["a"]]), blind([["a"]], notes=[]))["status"] == "pass"


def test_unreadable_is_carried_along():
    u = unit([["x", "5"]])
    b = blind([["x", ""]], unreadable=["row 1, second cell"])
    entry = diff_sheet(u, b)
    assert entry["unreadable"] == ["row 1, second cell"]
    assert entry["status"] == "fail"


def test_diff_all_skips_non_tables_and_missing_files(tmp_path):
    u1 = unit([["a", "1"]])
    u2 = unit([["b", "2"]], id_="table-2B-1-sheet-6")
    paragraph = {"id": "par-2B-01", "kind": "paragraph"}
    (tmp_path / "table-2B-1-sheet-5.json").write_text(
        json.dumps({"id": SHEET, "rows": [["a", "1"]]}), encoding="utf-8"
    )
    diff = diff_all([u1, u2, paragraph], tmp_path)
    assert set(diff) == {SHEET, "table-2B-1-sheet-6"}
    assert diff[SHEET]["status"] == "pass"
    assert diff["table-2B-1-sheet-6"]["status"] == "no-blind"


def test_update_statuses_adds_blind_and_final():
    statuses = {
        "s-pass": {"status": "pass"},
        "s-fail": {"status": "fail"},
        "s-noblind": {"status": "pass"},
    }
    diff = {
        "s-pass": {"status": "pass"},
        "s-fail": {"status": "fail"},
        "s-noblind": {"status": "no-blind"},
    }
    out = update_statuses(statuses, diff)
    assert out["s-pass"]["final"] == "pass"
    assert out["s-fail"]["blind"] == "fail" and out["s-fail"]["final"] == "fail"
    assert out["s-noblind"]["blind"] == "no-blind"
    assert out["s-noblind"]["final"] == "no-blind"
    # a sheet with no unit (the extraction failed) cannot pass, whatever it holds
    out2 = update_statuses({"s-x": {"status": "fail"}}, {})
    assert out2["s-x"] == {"status": "fail", "blind": "no-blind", "final": "fail"}


def test_markdown_lists_the_failing_sheets():
    statuses = {
        "a": {"status": "pass"},
        "b": {"status": "pass"},
        "c": {"status": "fail"},
        "d": {"status": "pass"},
    }
    diff = {
        "b": {
            "status": "fail",
            "diffs": [{"row": 0, "col": 0}],
            "missing_rows": [],
            "extra_rows": [],
        },
        "c": {"status": "no-blind", "diffs": [], "missing_rows": [], "extra_rows": []},
    }
    md = markdown(statuses, diff)
    assert "| b | pass | fail | 1 | 0 | 0 |" in md
    assert "| c | fail | no-blind | 0 | 0 | 0 |" in md
    assert "| a " not in md and "| d " not in md
    assert markdown({}, {}) == "no failing sheets"
