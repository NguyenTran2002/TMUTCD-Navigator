import pytest

pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.inventory import (  # noqa: E402
    Inventory,
    InventoryItem,
    check,
    contents_numbers,
    inventory_report,
    markdown,
)
from tmutcd_navigator.parser.structure import load_sections  # noqa: E402


def _item(kind="table", number="2B-1", sheet=None, sheets=None, page=1) -> InventoryItem:
    return InventoryItem(
        kind=kind,
        number=number,
        title="Title",
        sheet=sheet,
        sheets=sheets,
        pdf_page=page,
        page_label=str(page),
        caption_bbox=(0.0, 0.0, 10.0, 10.0),
        section=None,
        id=None,
    )


def test_check_accepts_complete_sheets_and_single_items():
    items = [_item(sheet=n, sheets=3, page=n) for n in (1, 2, 3)]
    items += [_item(number="2B-2"), _item(kind="figure", number="2B-1")]
    assert check(items) == []


def test_check_reports_missing_repeated_and_disagreeing_sheets():
    items = [
        _item(sheet=1, sheets=3, page=1),
        _item(sheet=1, sheets=3, page=2),
        _item(sheet=2, sheets=4, page=3),
    ]
    problems = check(items, numbering=False)
    assert any("sheet counts disagree [3, 4]" in p for p in problems)
    assert any("sheet(s) [3, 4] of 4 missing" in p for p in problems)
    assert any("sheet(s) [1] printed more than once" in p for p in problems)


def test_check_reports_a_number_printed_twice_and_gaps_in_a_chapter():
    items = [_item(kind="figure", number="2G-1"), _item(kind="figure", number="2G-1", page=2)]
    # 2G-4A stands for serial 4: only 2G-2 and 2G-3 are missing.
    items.append(_item(kind="figure", number="2G-4A", page=3))
    problems = check(items)
    assert "Figure 2G-1: 2 captions without a sheet (PDF page 1, PDF page 2)" in problems
    assert "Figure numbers missing in Chapter 2G: 2G-2, 2G-3" in problems
    assert not any("Chapter" in p for p in check(items, numbering=False))


def test_markdown_lists_counts_and_every_problem():
    items = [_item(sheet=1, sheets=2), _item(kind="figure", number="6P-2")]
    text = markdown(Inventory(items, ["Table 2B-1: sheet(s) [2] of 2 missing"], pages=5))
    assert "| Table sheets | 1 |" in text
    assert "| Figure sheets | 1 |" in text
    assert "- Table 2B-1: sheet(s) [2] of 2 missing" in text


@pytest.fixture(scope="module")
def sections(manual_pdf):
    return load_sections(manual_pdf)


def _scan(manual_pdf, sections, first: int, last: int, untitled: bool = False):
    """The inventory of PDF pages first-last (1-based, inclusive)."""
    return inventory_report(manual_pdf, sections, pages=range(first - 1, last), untitled=untitled)


@pytest.mark.needs_manual
def test_table_2B_1_has_eight_sheets_and_figure_2B_1_follows(manual_pdf, sections):
    inventory = _scan(manual_pdf, sections, 120, 129)
    sheets = [i for i in inventory.items if i.kind == "table" and i.number == "2B-1"]
    assert [i.sheet for i in sheets] == list(range(1, 9))
    assert {i.sheets for i in sheets} == {8}
    fifth = sheets[4]
    assert fifth.pdf_page == 125 and fifth.page_label == "83"
    assert fifth.id == "table-2B-1-sheet-5"
    assert fifth.title == "Regulatory Sign and Plaque Sizes"
    assert fifth.caption_position == "above" and fifth.table_bbox is not None
    figure = next(i for i in inventory.items if i.kind == "figure")
    assert (figure.number, figure.pdf_page, figure.id) == ("2B-1", 129, "figure-2B-1")
    assert figure.title == "STOP and YIELD Signs and Plaques" and figure.sheet is None
    assert inventory.problems == []


@pytest.mark.needs_manual
def test_a_wrapped_caption_with_its_sheet_on_the_second_line(manual_pdf, sections):
    items = _scan(manual_pdf, sections, 83, 85).items
    first = next(i for i in items if i.number == "1D-2" and i.sheet == 1)
    assert first.title == (
        "Abbreviations that Shall be Used Only for Temporary Messages on Portable Changeable "
        "Message Signs"
    )
    assert (first.sheets, first.pdf_page) == (3, 83)
    # The caption's two lines, and nothing of the table heading under it.
    assert first.caption_bbox[3] - first.caption_bbox[1] < 35


@pytest.mark.needs_manual
def test_a_sheet_line_in_a_regular_weight_joins_its_caption(manual_pdf, sections):
    items = _scan(manual_pdf, sections, 103, 104).items
    assert [(i.number, i.sheet, i.sheets) for i in items] == [("2A-2", 1, 2), ("2A-2", 2, 2)]


@pytest.mark.needs_manual
def test_lettered_numbers_and_tables_inside_running_text(manual_pdf, sections):
    found = _scan(manual_pdf, sections, 908, 913).items
    items = {i.number: i for i in found if i.kind == "table"}
    # Table 6B-1A: the number set in two fonts ("Table 6B-1" Arial, "A." Verdana), the caption
    # beside running text and wrapped; the table it names is drawn under it.
    lettered = items["6B-1A"]
    assert lettered.kind == "table" and lettered.id == "table-6B-1A"
    assert lettered.title == "(TX) Suggested Advance Warning Sign Spacing" and lettered.texas
    assert lettered.caption_position == "above"
    assert lettered.table_bbox[1] >= lettered.caption_bbox[3]
    assert items["6B-4A"].title == "(TX) Merging Taper Lengths and Spacing of Channelizing Devices"
    assert items["6B-3"].title == "Taper Length Criteria for Temporary Traffic Control Zones"
    # Texas replaced Tables 6B-2 and 6B-4: struck titles and "DELETED".
    assert items["6B-2"].deleted and items["6B-4"].deleted and not items["6B-2A"].deleted
    assert items["6B-2"].caption_position is None
    table = _scan(manual_pdf, sections, 924, 924).items
    assert [(i.number, i.title) for i in table] == [
        ("6D-1", "Stopping Sight Distance as a Function of Speed")
    ]


@pytest.mark.needs_manual
def test_references_in_bold_body_text_are_not_captions(manual_pdf, sections):
    # PDF page 599 has "Figure 2J-2)." and PDF page 636 "Table 2N-1." in bold Times at a line start.
    assert [i.number for i in _scan(manual_pdf, sections, 599, 599).items] == ["2J-2"]
    assert _scan(manual_pdf, sections, 636, 636).items == []


@pytest.mark.needs_manual
def test_a_caption_hidden_behind_actual_text_is_found(manual_pdf, sections):
    items = _scan(manual_pdf, sections, 514, 514).items
    assert [(i.kind, i.number) for i in items] == [("figure", "2G-4")]
    assert items[0].title.startswith("Examples of Warning Signs and Plaques")


@pytest.mark.needs_manual
def test_an_en_dash_in_the_number(manual_pdf, sections):
    items = _scan(manual_pdf, sections, 1145, 1146).items
    assert [i.id for i in items] == ["table-8B-1-sheet-1", "table-8B-1-sheet-2"]


@pytest.mark.needs_manual
def test_figure_notes_are_listed_apart_from_figures(manual_pdf, sections):
    items = _scan(manual_pdf, sections, 1012, 1013).items
    notes, figure = items
    assert (notes.kind, notes.number, notes.pdf_page, notes.id) == (
        "figure_notes",
        "6P-2",
        1012,
        None,
    )
    assert notes.title == "Typical Application 2"
    assert (figure.kind, figure.id, figure.title) == (
        "figure",
        "figure-6P-2",
        "Blasting Zone (TA-2)",
    )


@pytest.mark.needs_manual
def test_a_deleted_figure_with_its_marker_on_the_next_line(manual_pdf, sections):
    items = {i.number: i for i in _scan(manual_pdf, sections, 456, 456).items}
    assert items["2E-56"].deleted and items["2E-56"].title.endswith("Identification Sign")
    assert not items["2E-56A"].deleted and items["2E-56A"].section == "2E.52A"


@pytest.mark.needs_manual
def test_an_untitled_table_is_listed(manual_pdf, sections):
    items = _scan(manual_pdf, sections, 982, 982, untitled=True).items
    assert [i.kind for i in items] == ["figure", "table_untitled"]
    untitled = items[1]
    assert untitled.id is None and untitled.number is None
    assert untitled.title.startswith("5 x 4 cells under Figure 6L-3")


@pytest.mark.needs_manual
def test_no_item_from_the_table_of_contents(manual_pdf, sections):
    inventory = inventory_report(manual_pdf, sections, pages=range(0, 43))
    assert inventory.items == [] and inventory.pages == 0
    listed = contents_numbers(manual_pdf, sections[0].start_page)
    assert sum(kind == "table" for kind, _ in listed) == 73
    assert sum(kind == "figure" for kind, _ in listed) == 505
    assert ("table", "6B-4A") in listed and ("figure", "2G-4") in listed
