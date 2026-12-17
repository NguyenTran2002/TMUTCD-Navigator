import pytest

pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.inventory import inventory_report  # noqa: E402
from tmutcd_navigator.parser.paragraphs import extract_paragraphs_report  # noqa: E402
from tmutcd_navigator.parser.structure import load_sections  # noqa: E402
from tmutcd_navigator.parser.tables import (  # noqa: E402
    claim_lines,
    extract_table_sheet,
    extract_tables,
    word_check,
)
from tmutcd_navigator.parser.verify import check_lossless  # noqa: E402


@pytest.fixture(scope="module")
def sections(manual_pdf):
    return load_sections(manual_pdf)


def _items(manual_pdf, sections, *pdf_pages):
    items = []
    for page in pdf_pages:
        found = inventory_report(manual_pdf, sections, pages=range(page - 1, page), untitled=False)
        items += [i for i in found.items if i.kind == "table"]
    return items


@pytest.fixture(scope="module")
def sheet_2b1_5(manual_pdf, sections):
    (item,) = _items(manual_pdf, sections, 125)
    assert item.id == "table-2B-1-sheet-5"
    return item, extract_table_sheet(manual_pdf, item, sections=sections)


@pytest.mark.needs_manual
def test_table_2b_1_sheet_5_row_r8_1(manual_pdf, sheet_2b1_5):
    item, unit = sheet_2b1_5
    assert unit.kind == "table_sheet" and unit.number == 5 and unit.section == "2B.03"
    assert unit.caption == "Table 2B-1. Regulatory Sign and Plaque Sizes (Sheet 5 of 8)"
    row = next(r for r in unit.rows if r["key"] == "R8-1")
    assert row["id"] == "table-2B-1-sheet-5-row-R8-1"
    assert row["cells"] == [
        "No Parking on Pavement",
        "R8-1",
        "2B.52, 2B.53",
        "24 x 30",
        "24 x 30",
        "36 x 48",
        "48 x 60",
        "—",
        "36 x 48",
    ]
    (span,) = row["spans"]
    x0, y0, x1, y1 = span["bbox"]
    (name,) = manual_pdf[124].search_for("No Parking on Pavement")
    assert span["page"] == 125 and x0 <= name.x0 and y0 <= name.y0 and name.y1 <= y1 <= y0 + 30
    assert word_check(manual_pdf[124], unit.spans[0].bbox, unit, [item.caption_bbox]) == []


@pytest.mark.needs_manual
def test_header_rows_notes_keys_and_texas_rows(sheet_2b1_5):
    _, unit = sheet_2b1_5
    assert unit.header_rows[1][3:5] == ["Single Lane", "**Multi-Lane"]
    assert unit.notes[0].startswith("* See Table 9A-1")
    assert unit.notes[2:] == [
        "Notes:",
        "1. Larger signs may be used when appropriate",
        "2. Dimensions in inches are shown as width x height",
    ]
    assert "table-9A-1" in unit.refs
    keys = [r["key"] for r in unit.rows]
    # "R7-201P, 201aP" holds two codes: the row is keyed by its number.
    assert keys[14] == "15" and keys[13] == "R7-200a"
    blue = next(r for r in unit.rows if r["key"] == "R8-3aT")
    assert blue["flags"]["texas_change"] and blue["flags"]["texas_colors"] == ["#005cab"]
    assert unit.text.splitlines()[2].startswith("No Parking Bus Stop (with transit pictograph) | ")


@pytest.mark.needs_manual
def test_footnote_markers_leave_the_cells_and_count_in_the_word_check(manual_pdf, sections):
    (item,) = _items(manual_pdf, sections, 215)
    unit = extract_table_sheet(manual_pdf, item, sections=sections)
    # "Advance Placement Distance¹ (ft)" and the speeds "10⁴", "15⁴", ... in the header.
    assert unit.header_rows[0][1] == "Advance Placement Distance (ft)"
    assert unit.header_rows[2][2:5] == ["0", "5", "10"]
    assert unit.header_footnotes[:4] == ["1", "2", "3", "4"]
    first = unit.rows[0]
    assert first["cells"][:4] == ["20 mph", "225", "115", "N/A"]
    assert first["footnotes"] == ["5", "5", "5"]
    assert word_check(manual_pdf[214], unit.spans[0].bbox, unit, [item.caption_bbox]) == []


@pytest.mark.needs_manual
def test_extract_tables_passes_fails_and_skips_deleted(manual_pdf, sections):
    items = _items(manual_pdf, sections, 91, 373, 376)
    results = {r.item.id: r for r in extract_tables(manual_pdf, items, sections)}
    # 2A-1 has no ruled grid, 2E-1 was deleted, and 2E-5's rows are told apart by shading only.
    assert results["table-2A-1"].status == "fail"
    assert "no table found" in results["table-2A-1"].reasons[0]
    assert results["table-2E-1"].status == "deleted" and results["table-2E-1"].unit is None
    e5 = results["table-2E-5"]
    assert e5.status == "fail" and e5.unit is None
    assert any("a row border may be missing" in r for r in e5.reasons)
    assert set(e5.to_json()) == {"status", "reasons", "rows", "cols", "pdf_page", "bbox"}


@pytest.mark.needs_manual
def test_claimed_lines_hold_exactly_the_units_characters(manual_pdf, sections):
    items = _items(manual_pdf, sections, 125)
    (result,) = extract_tables(manual_pdf, items, sections)
    report = extract_paragraphs_report(manual_pdf, sections, pages=range(124, 125))
    (acc,) = report.lines
    assert claim_lines(acc, result) == []
    roles = {p.role for p in acc.pieces}
    assert "unassigned" not in roles and {"table", "table_caption"} <= roles
    assert check_lossless([result.unit], [acc]) == []
