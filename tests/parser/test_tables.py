"""The table extractor: exact cells, row keys and the word check, on the pinned manual."""

import dataclasses

import pytest

pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.inventory import build_inventory  # noqa: E402
from tmutcd_navigator.parser.pages import load_page, normalize_text  # noqa: E402
from tmutcd_navigator.parser.paragraphs import unparsed_lines  # noqa: E402
from tmutcd_navigator.parser.structure import load_sections  # noqa: E402
from tmutcd_navigator.parser.tables import (  # noqa: E402
    extract_table_sheet,
    run_tables,
    word_check,
)
from tmutcd_navigator.parser.verify import check_lossless  # noqa: E402


@pytest.fixture(scope="session")
def sections(manual_pdf):
    return load_sections(manual_pdf)


@pytest.fixture(scope="session")
def inventory(manual_pdf, sections):
    return build_inventory(manual_pdf, sections)


@pytest.fixture(scope="session")
def sheet_5(inventory):
    return next(i for i in inventory if i.id == "table-2B-1-sheet-5")


@pytest.fixture(scope="session")
def unit_5(manual_pdf, sheet_5):
    return extract_table_sheet(manual_pdf, sheet_5)


@pytest.mark.needs_manual
def test_a_sheet_becomes_a_unit_with_its_header_and_rows(unit_5):
    assert unit_5.id == "table-2B-1-sheet-5"
    assert unit_5.kind == "table_sheet"
    assert unit_5.pdf_pages == [125]
    assert unit_5.number == 5
    assert unit_5.chapter == "2B"
    assert unit_5.section is not None
    # 2B-1's header is two rows (recipe 2B-1).
    assert len(unit_5.header_rows) == 2
    assert len(unit_5.rows) > 20
    assert len(unit_5.rows[0]["cells"]) == len(unit_5.header_rows[0])


@pytest.mark.needs_manual
def test_the_R8_1_row_holds_its_exact_cells(unit_5):
    row = next(r for r in unit_5.rows if r["key"] == "R8-1")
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
    assert row["footnotes"] == []
    assert row["struck"] == []


@pytest.mark.needs_manual
def test_row_keys_are_the_unique_designation_codes(unit_5):
    keys = [r["key"] for r in unit_5.rows]
    assert "R8-1" in keys
    assert len(keys) == len(set(keys))
    assert all(len(r["spans"]) == 1 and r["spans"][0]["page"] == 125 for r in unit_5.rows)


@pytest.mark.needs_manual
def test_the_word_check_is_clean_for_a_passing_sheet(manual_pdf, unit_5):
    page = manual_pdf[unit_5.pdf_pages[0] - 1]
    assert word_check(page, unit_5.spans[0].bbox, unit_5) == []


@pytest.mark.needs_manual
def test_the_word_check_sees_a_changed_word(manual_pdf, unit_5):
    rows = [dict(r) for r in unit_5.rows]
    rows[0] = dict(rows[0], cells=[*rows[0]["cells"][:-1], "zzz"])
    tampered = dataclasses.replace(unit_5, rows=rows)
    page = manual_pdf[unit_5.pdf_pages[0] - 1]
    reasons = word_check(page, unit_5.spans[0].bbox, tampered)
    assert any("zzz" in r for r in reasons)


@pytest.mark.needs_manual
def test_every_table_sheet_has_a_status(manual_pdf, inventory):
    units, statuses = run_tables(manual_pdf, inventory)
    table_items = [i for i in inventory if i.kind == "table" and i.id]
    assert set(statuses) == {i.id for i in table_items}
    passed = {s for s, v in statuses.items() if v["status"] == "pass"}
    assert {u.id for u in units} == passed
    assert "table-2B-1-sheet-5" in passed
    for v in statuses.values():
        assert set(v) == {"status", "reasons", "rows", "cols"}


@pytest.mark.needs_manual
def test_a_ligature_cell_keeps_every_character(manual_pdf, inventory):
    # PDF page 121 prints "Traffic" with one ffi ligature, which PyMuPDF splits into an f with
    # a box of its own and an f and an i standing at the same spot with none at all.
    item = next(i for i in inventory if i.id == "table-2B-1-sheet-1")
    assert item.pdf_page == 121
    unit = extract_table_sheet(manual_pdf, item)
    cell = next(c for row in unit.rows for c in row["cells"] if "Oncoming" in c)
    assert cell == "To Oncoming Traffic (plaque)"


@pytest.mark.needs_manual
def test_every_table_unit_is_lossless_and_holds_no_ligature(manual_pdf, inventory):
    # The same lossless check the parse report runs, over the table units alone: each sheet's
    # lines are re-roled from the page model of its own pages.
    pages = sorted({i.pdf_page for i in inventory if i.kind == "table" and i.id})
    accounts = {p: unparsed_lines(load_page(manual_pdf, p - 1)) for p in pages}
    units, _ = run_tables(manual_pdf, inventory, accounts)
    assert units
    assert check_lossless(units, accounts.values(), normalize_text) == []
    # ff, fi, fl, ffi and ffl (U+FB00-FB04): no cell may hold one unexpanded.
    ligatures = set("\ufb00\ufb01\ufb02\ufb03\ufb04")
    for unit in units:
        texts = [c for row in unit.header_rows or [] for c in row]
        for row in unit.rows or []:
            texts += row["cells"]
            texts += row.get("footnotes") or []
            texts += row.get("struck") or []
        texts += unit.notes or []
        for text in texts:
            assert not (set(text) & ligatures), (unit.id, text)
