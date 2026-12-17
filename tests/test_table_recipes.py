import pytest

pymupdf = pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.table_recipes import (  # noqa: E402
    DEFAULT_RECIPE,
    RECIPES,
    Recipe,
    recipe_for,
)
from tmutcd_navigator.parser.tables import (  # noqa: E402
    Cell,
    Char,
    _row_keys,
    assemble,
    merge_split_columns,
    tokens,
    word_check,
)
from tmutcd_navigator.parser.units import Flags, Region, Unit  # noqa: E402

WIDTH = 4.0  # points per character in the synthetic lines


def line(text, n, y, x=60.0, size=7.5, superscript=(), struck=(), color=0x231F20):
    """Characters of one PyMuPDF line: `superscript` and `struck` are character offsets."""
    box = (x, y, x + WIDTH * len(text), y + 10.0)
    return [
        Char(
            c=c,
            bbox=(x + WIDTH * k, y, x + WIDTH * (k + 1), y + 10.0),
            origin=(x + WIDTH * k, y + 8.0),
            size=size,
            color=color,
            line=n,
            line_bbox=box,
            struck=k in struck,
            superscript=k in superscript,
        )
        for k, c in enumerate(text)
    ]


def test_recipes_are_layout_settings_keyed_by_table_number():
    assert recipe_for("2B-1") is DEFAULT_RECIPE
    assert recipe_for(None) is DEFAULT_RECIPE
    assert recipe_for("4C-4").header_rows == 3
    assert all(isinstance(r, Recipe) for r in RECIPES.values())
    assert DEFAULT_RECIPE.find_kwargs() == {"strategy": "lines"}
    assert Recipe(options={"snap_tolerance": 2}).cache_key() != DEFAULT_RECIPE.cache_key()


def test_cell_lines_join_with_a_space_or_tightly_after_a_hyphen():
    first, second = line("No Parking Bus Stop ", 0, 100), line("(with transit pictograph)", 1, 108)
    cell = assemble(first + second)
    assert cell.text == "No Parking Bus Stop (with transit pictograph)"
    assert assemble(line("**Multi- ", 0, 100) + line("Lane", 1, 108)).text == "**Multi-Lane"
    # Lines given out of order are read top to bottom.
    assert assemble(line("Lane", 1, 108) + line("Single ", 0, 100)).text == "Single Lane"


def test_footnote_markers_and_struck_text_leave_the_cell_text():
    cell = assemble(line("Delineators5 (plaque)", 0, 100, superscript={11}))
    assert cell == Cell(text="Delineators (plaque)", footnotes=["5"])
    struck = assemble(line("Old Name New", 0, 100, struck={0, 1, 2, 3, 4, 5, 6, 7}))
    assert struck.text == "New" and struck.struck == ["Old Name"]
    notes = assemble(line("1 See note", 0, 100, superscript={0}), keep_superscripts=True)
    assert notes.text == "1 See note" and notes.footnotes == []
    blue = assemble(line("R8-3aT", 0, 100, color=0x005CAB))
    assert blue.colors == ["#005cab"]


def test_row_keys_are_unique_sign_codes_or_row_numbers():
    rows = [
        [Cell("No Parking"), Cell("R8-1")],
        [Cell("Tow Away Zone"), Cell("R7-201P, 201aP")],
        [Cell("Weight Limit"), Cell("R12-4bT")],
        [Cell("Weight Limit"), Cell("R12-4bT")],
        [Cell("Stop"), Cell("")],
        [Cell("Destination"), Cell("D71-PT")],
    ]
    assert _row_keys(rows, 1) == ["R8-1", "2", "3", "4", "5", "D71-PT"]
    assert _row_keys(rows, None) == ["1", "2", "3", "4", "5", "6"]


def test_columns_that_never_share_a_row_are_merged():
    rows = [
        [Cell(""), Cell("Day"), Cell("Abbreviation")],
        [Cell("Sunday"), Cell(""), Cell("SUN")],
    ]
    merged = merge_split_columns(rows)
    assert [[c.text for c in row] for row in merged] == [
        ["Day", "Abbreviation"],
        ["Sunday", "SUN"],
    ]


def test_tokens_split_after_hyphens_and_keep_dashes_distinct():
    assert tokens("**Multi-Lane 2B.52,  2B.53") == ["**Multi-", "Lane", "2B.52,", "2B.53"]
    assert tokens("—") != tokens("-")
    assert tokens("Traﬃc") == ["Traffic"]


def _unit(cells, footnotes=(), notes=()):
    return Unit(
        id="table-2B-1-sheet-5",
        kind="table_sheet",
        part=2,
        chapter="2B",
        section="2B.03",
        section_title=None,
        number=5,
        ptype=None,
        text="",
        sentences=None,
        rows=[{"key": "1", "cells": list(cells), "footnotes": list(footnotes)}],
        labels=None,
        caption=None,
        pdf_pages=[1],
        page_labels=["1"],
        spans=[Region(1, (0, 0, 300, 100))],
        flags=Flags(),
        refs=[],
        header_rows=[["Sign", "Code"]],
        header_footnotes=[],
        notes=list(notes),
    )


@pytest.fixture
def page():
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=100)
    page.insert_text((10, 20), "Sign Code", fontsize=8)
    page.insert_text((10, 40), "Delineators5 R8-1", fontsize=8)
    page.insert_text((10, 90), "Caption outside", fontsize=8)
    yield page
    doc.close()


def test_word_check_matches_glued_footnote_markers(page):
    bbox, caption = (0, 0, 300, 100), [(0, 80, 300, 100)]
    assert word_check(page, bbox, _unit(["Delineators", "R8-1"], ["5"]), caption) == []


def test_word_check_reports_each_differing_word_with_its_count(page):
    bbox, caption = (0, 0, 300, 100), [(0, 80, 300, 100)]
    problems = word_check(page, bbox, _unit(["Delineators", "R8-2", "R8-2"]), caption)
    assert problems == [
        "on the page, not in the cells: '1' x1",
        "on the page, not in the cells: 'Delineators5' x1",
        "in the cells, not on the page: '2' x2",
        "in the cells, not on the page: 'Delineators' x1",
        "in the cells, not on the page: 'R8-' x1",
    ]


def test_table_unit_json_keeps_schema_order():
    keys = list(_unit(["a", "b"]).to_json())
    assert keys[keys.index("rows") : keys.index("rows") + 4] == [
        "rows",
        "header_rows",
        "header_footnotes",
        "notes",
    ]
    assert _unit(["a", "b"], ["5"], ["Note: x"]).table_texts() == [
        "Sign",
        "Code",
        "a",
        "b",
        "5",
        "Note: x",
    ]
