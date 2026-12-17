import json
import re

import pytest

pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.inventory import (  # noqa: E402
    InventoryItem,
    _caption_item,
    _caption_lines,
    _is_caption_start,
    build_inventory,
    check_inventory,
    find_tables,
    inventory_markdown,
    inventory_summary,
    write_inventory,
)
from tmutcd_navigator.parser.pages import Line, Page, Span, load_page  # noqa: E402
from tmutcd_navigator.parser.structure import Section, load_sections  # noqa: E402

_ROMAN = re.compile(r"^[ivxlcdm]+$")


@pytest.fixture(scope="session")
def sections(manual_pdf):
    return load_sections(manual_pdf)


@pytest.fixture(scope="session")
def inventory(manual_pdf, sections):
    return build_inventory(manual_pdf, sections)


def _by_number(inventory, kind, number):
    return [i for i in inventory if i.kind == kind and i.number == number]


def _page(*lines) -> Page:
    """A page of single-span lines given as (text, x0, x1, y0, font, size, bold)."""
    built = []
    for text, x0, x1, y0, font, size, bold in lines:
        bbox = (x0, y0, x1, y0 + 17.2)
        built.append(Line([Span(text, bbox, font, size, bold, False, 0)], bbox, text))
    return Page(0, "1", 612.0, 792.0, built, [], [])


def _item(kind, number, sheet, sheets, page):
    return InventoryItem(kind, number, "t", sheet, sheets, page, str(page), None, None, None)


# Caption detection (no PDF needed)


def test_caption_start_needs_the_number_and_the_caption_font():
    page = _page(
        ("Table 2B-1. Acceptable Abbreviations", 150, 460, 40.0, "Arial", 12.0, True),
        ("Table 2B-1. shows the sizes", 63.0, 300.0, 60.0, "TimesNewRoman", 11.0, False),
        ("Table 2B-1. shows the sizes", 63.0, 300.0, 80.0, "TimesNewRomanPS-BoldMT", 11.0, True),
        ("Acceptable Abbreviations", 150, 460, 100.0, "Arial", 12.0, True),
    )
    assert _is_caption_start(page, 0)
    for n in (1, 2, 3):
        assert not _is_caption_start(page, n)


def test_caption_start_accepts_a_lettered_and_dashed_number():
    page = _page(
        ("Table 6B-4A. Managed Lanes", 150, 460, 40.0, "Arial", 12.0, True),
        ("Table 8B–1. Grade Crossings", 150, 460, 60.0, "Arial", 12.0, True),
        ("Figure 2H-6A. Work Zone", 150, 460, 80.0, "Arial", 12.0, True),
    )
    assert _is_caption_start(page, 0)
    assert _is_caption_start(page, 1)
    assert _is_caption_start(page, 2)


def test_wrapped_caption_lines_merge_and_the_sheet_marker_moves():
    page = _page(
        ("Figure 2A-4. Relative Locations of", 120, 480, 40.0, "Arial", 12.0, True),
        ("Regulatory, Warning, and Guide Signs", 150, 450, 54.0, "Arial", 12.0, True),
        ("(Sheet 2 of 4)", 240, 360, 68.0, "Arial", 12.0, True),
    )
    lines = _caption_lines(page, 0)
    assert len(lines) == 3
    item = _caption_item(page, lines, None)
    assert (item.kind, item.number, item.sheet, item.sheets) == ("figure", "2A-4", 2, 4)
    assert item.id == "figure-2A-4-sheet-2"
    assert item.title == "Relative Locations of Regulatory, Warning, and Guide Signs"


def test_a_lone_sheet_marker_line_is_merged_even_when_not_bold():
    # A long title that wraps leaves "(Sheet n of m)" on its own line, printed in the
    # roman caption font, not the bold one (Table 2G-1).
    page = _page(
        (
            "Table 2G-1. Managed and Preferential Lanes Sign and Plaque Minimum Sizes",
            90,
            520,
            40.0,
            "Arial",
            12.0,
            True,
        ),
        ("(Sheet 1 of 2)", 250, 320, 55.0, "Arial", 12.0, False),
    )
    lines = _caption_lines(page, 0)
    assert len(lines) == 2
    item = _caption_item(page, lines, None)
    assert (item.number, item.sheet, item.sheets) == ("2G-1", 1, 2)
    assert item.id == "table-2G-1-sheet-1"


def test_table_header_cells_and_legends_are_not_merged():
    page = _page(
        (
            "Table 1D-1. Acceptable Abbreviations (Sheet 2 of 2)",
            150,
            460,
            40.0,
            "Arial",
            12.0,
            True,
        ),
        ("Days of the Week", 260, 350, 54.0, "Arial", 10.0, True),  # a header title cell
        ("A – Typical position", 200, 340, 54.0, "Arial", 12.0, True),  # a figure legend
        ("Standard", 240, 280, 74.0, "Arial", 9.0, True),
    )
    assert len(_caption_lines(page, 0)) == 1
    item = _caption_item(page, _caption_lines(page, 0), None)
    assert (item.sheet, item.sheets) == (2, 2)
    assert item.title == "Acceptable Abbreviations"


# check_inventory (no PDF needed)


def test_check_inventory_reports_missing_and_repeated_sheets():
    missing = [_item("table", "1A-1", 1, 3, 10), _item("table", "1A-1", 3, 3, 12)]
    problems = check_inventory(missing)
    assert any("Table 1A-1" in p and "missing" in p for p in problems)
    repeated = [_item("figure", "2A-1", 1, 2, 20), _item("figure", "2A-1", 1, 2, 21)]
    assert any("more than once" in p for p in check_inventory(repeated))
    unmarked = [_item("figure", "3A-1", 2, 2, 30), _item("figure", "3A-1", None, None, 31)]
    assert any("without a sheet marker" in p for p in check_inventory(unmarked))


def test_check_inventory_passes_a_clean_inventory():
    items = [
        _item("table", "1A-1", 1, 2, 10),
        _item("table", "1A-1", 2, 2, 11),
        _item("figure", "2A-1", None, None, 20),  # repeats without markers span pages
        _item("figure", "2A-1", None, None, 21),
    ]
    assert check_inventory(items) == []


def test_summary_and_markdown_and_json(tmp_path):
    section = Section("2A.02", "Sign Colors", "2A", "Signs", 2, "Signs", 10, 30)
    items = [
        _item("table", "1A-1", 1, 2, 10),
        _item("figure", "2A-1", None, None, 20),
    ]
    items[0].section = section
    items[1].section = section
    problems = ["Table 1A-1: sheet(s) [2] missing from the printed 1-2"]
    summary = inventory_summary(items, problems)
    assert summary["counts_by_kind"]["table"] == 1
    assert summary["counts_by_part"]["2"] == {"tables": 1, "figures": 1}
    assert summary["problems"] == problems
    text = inventory_markdown(items, problems)
    assert "Table sheets: 1" in text
    assert "Figure sheets: 1" in text
    assert "Problems: 1" in text
    path = tmp_path / "inventory.json"
    write_inventory(path, items, problems)
    doc = json.loads(path.read_text())
    assert {k: v for k, v in doc["items"][0].items() if k in ("kind", "number", "id")} == {
        "kind": "table",
        "number": "1A-1",
        "id": None,
    }
    assert doc["summary"]["problems"] == problems


# The manual


@pytest.mark.needs_manual
def test_table_2b1_has_eight_sheets(inventory):
    items = _by_number(inventory, "table", "2B-1")
    assert [i.sheet for i in items] == [1, 2, 3, 4, 5, 6, 7, 8]
    fifth = items[4]
    assert fifth.pdf_page == 125
    assert fifth.id == "table-2B-1-sheet-5"
    assert items[0].id == "table-2B-1-sheet-1"
    assert all("Sheet" not in i.title for i in items)


@pytest.mark.needs_manual
def test_figure_2b1(inventory):
    items = _by_number(inventory, "figure", "2B-1")
    assert len(items) == 1
    assert items[0].pdf_page == 129
    assert items[0].id == "figure-2B-1"
    assert items[0].title == "STOP and YIELD Signs and Plaques"


@pytest.mark.needs_manual
def test_lettered_numbers(inventory):
    table = _by_number(inventory, "table", "6B-4A")
    assert [i.id for i in table] == ["table-6B-4A"]
    figure = _by_number(inventory, "figure", "2H-6A")
    assert [i.id for i in figure] == ["figure-2H-6A"]


@pytest.mark.needs_manual
def test_caption_below_the_table(inventory):
    items = _by_number(inventory, "table", "6B-1A")
    assert len(items) == 1
    assert items[0].pdf_page == 908
    assert items[0].caption_bbox[1] > 300  # the caption sits below the table it names
    assert items[0].id == "table-6B-1A"


@pytest.mark.needs_manual
def test_en_dash_number_is_normalized(inventory):
    items = _by_number(inventory, "table", "8B-1")
    assert [(i.sheet, i.pdf_page) for i in items] == [(1, 1145), (2, 1146)]


@pytest.mark.needs_manual
def test_no_toc_page_produces_an_item(inventory):
    for item in inventory:
        assert not item.page_label.startswith("TC-")
        assert not _ROMAN.match(item.page_label)


@pytest.mark.needs_manual
def test_notes_pages_are_figure_notes_not_figures(inventory):
    notes = [i for i in inventory if i.kind == "figure_notes"]
    assert len(notes) == 107
    assert [i.pdf_page for i in notes if i.number == "6P-2"] == [1012, 1013]
    assert len([i for i in notes if i.number == "6P-54"]) == 3  # the longest note
    assert all(i.id is None and i.caption_bbox is None for i in notes)
    assert len({i.number for i in notes}) == 53


@pytest.mark.needs_manual
def test_every_item_is_in_its_section(inventory):
    assert all(item.section is not None for item in inventory)
    for item in inventory:
        s = item.section
        assert s.start_page <= item.pdf_page - 1 <= s.end_page
    assert _by_number(inventory, "table", "2B-1")[0].section.part == 2


@pytest.mark.needs_manual
def test_untitled_tables_and_find_tables(manual_pdf, inventory):
    untitled = [i for i in inventory if i.kind == "table_untitled"]
    assert untitled == []  # the manual's tables all have captions
    # ...and find_tables still finds the grid where a captioned table sits:
    assert find_tables(manual_pdf[1145], load_page(manual_pdf, 1145).lines)  # Table 8B-1, sheet 2
    assert find_tables(manual_pdf[128], load_page(manual_pdf, 128).lines) == []  # Figure 2B-1 page


@pytest.mark.needs_manual
def test_counts(inventory):
    tables = [i for i in inventory if i.kind == "table"]
    figures = [i for i in inventory if i.kind == "figure"]
    assert len(tables) == 103
    assert len(figures) == 582
    assert len({i.number for i in tables}) == 73
    assert len({i.number for i in figures}) == 503
    # every multi-sheet table and figure runs its sheets 1..m, except Figure 8B-3, whose
    # sheet 1 is printed without its "(Sheet 1 of 2)" marker
    problems = check_inventory(inventory)
    assert [p.split(":")[0] for p in problems] == ["Figure 8B-3", "Figure 8B-3"]
