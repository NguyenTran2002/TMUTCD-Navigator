"""The citation id module: builders, parse, normalize and label. No PDF needed."""

import pytest

from tmutcd_navigator.parser.ids import (
    ParsedId,
    figure_id,
    label_for,
    normalize_id,
    note_id,
    paragraph_id,
    parse_id,
    sentence_id,
    table_id,
)

# Every example id from the design, plus the sheet-less and suffix forms; each
# must round-trip through parse and normalize unchanged.
EXAMPLE_IDS = [
    "section-2B.04-paragraph-4",
    "section-2B.04-paragraph-4-sentence-2",
    "figure-2B-1",
    "figure-6P-12-sheet-2",
    "table-2B-1-sheet-5",
    "table-2B-1-sheet-5-row-R8-1",
    "figure-6P-2-note-3",
    "table-2C-3",
    "table-2B-1-row-R8-1",
    "section-2B.43A-paragraph-1",
    "figure-6B-4A",
    "figure-6P-13-note-13A",
    "table-6P-12-sheet-3-row-R1-2aP",
    "section-1A.04A-paragraph-2-sentence-1",
]


def test_builders():
    assert paragraph_id("2B.04", 4) == "section-2B.04-paragraph-4"
    assert sentence_id("2B.04", 4, 2) == "section-2B.04-paragraph-4-sentence-2"
    assert figure_id("2B-1") == "figure-2B-1"
    assert figure_id("6P-12", 2) == "figure-6P-12-sheet-2"
    assert table_id("2C-3") == "table-2C-3"
    assert table_id("2B-1", 5) == "table-2B-1-sheet-5"
    assert table_id("2B-1", 5, "R8-1") == "table-2B-1-sheet-5-row-R8-1"
    assert table_id("2B-1", None, "R8-1") == "table-2B-1-row-R8-1"
    assert note_id("6P-2", "3") == "figure-6P-2-note-3"
    assert note_id("6P-13", "13A") == "figure-6P-13-note-13A"


@pytest.mark.parametrize("id", EXAMPLE_IDS)
def test_round_trip(id):
    assert parse_id(id).canonical == id
    assert normalize_id(id) == id


def test_parsed_parts():
    p = parse_id("table-2B-1-sheet-5-row-R8-1")
    assert p.kind == "table_row"
    assert p == ParsedId(kind="table_row", number="2B-1", sheet=5, row_key="R8-1")
    p = parse_id("section-2B.04-paragraph-4-sentence-2")
    assert (p.kind, p.section, p.paragraph, p.sentence) == ("sentence", "2B.04", 4, 2)
    p = parse_id("figure-6P-13-note-13A")
    assert (p.kind, p.number, p.note) == ("note", "6P-13", "13A")
    p = parse_id("table-2C-3")
    assert (p.kind, p.number, p.sheet, p.row_key) == ("table", "2C-3", None, None)


SECTION_2B04_P4 = "section-2B.04-paragraph-4"


@pytest.mark.parametrize(
    "raw",
    [
        "[section-2B.04-paragraph-4]",
        "Paragraph [section-2B.04-paragraph-04]",
        "SECTION-2b.04-PARAGRAPH-4",
        "section 2B.04 paragraph 4",
    ],
)
def test_normalize_variants(raw):
    assert normalize_id(raw) == SECTION_2B04_P4


MESSY = [
    ("section-2b.43a-paragraph-1", "section-2B.43A-paragraph-1"),
    ("section-2B.4-paragraph-4", None),  # section numbers are two digits; never pad
    ("table 2b-1 sheet 05 row R8-1", "table-2B-1-sheet-5-row-R8-1"),
    ("figure-6p-12-sheet-02", "figure-6P-12-sheet-2"),
    ("ID: figure-6p-2-note-3", "figure-6P-2-note-3"),
    ("table_2b-1_sheet_5", "table-2B-1-sheet-5"),
    ("table-2B-1--sheet-5", "table-2B-1-sheet-5"),
    ("Section-1a.04a-paragraph-12-sentence-03", "section-1A.04A-paragraph-12-sentence-3"),
    ("FIGURE-6B-4a", "figure-6B-4A"),
    ("table-6P-12-row-07", "table-6P-12-row-7"),
    ("`figure-2B-1`", "figure-2B-1"),
    ('"figure-2B-1"', "figure-2B-1"),
    ("(table-2b-1-sheet-5)", "table-2B-1-sheet-5"),
    ("Table-2b-1-sheet-5-row-r8-1", "table-2B-1-sheet-5-row-r8-1"),  # row key keeps case
    ("figure-2b-1-note-4b", "figure-2B-1-note-4B"),
    ("  section-2B.04-paragraph-4  ", "section-2B.04-paragraph-4"),
    ("section-2B.04-paragraph-4-sentence-0", None),
    ("figure-6P-2-note-0", None),
    ("table-2B-1-sheet-0", None),
    ("table-2B-1-row-R8-1-x-y", None),  # sign code segments are digit-led
    ("2B.04", None),
    ("hello", None),
    ("", None),
]


@pytest.mark.parametrize("raw, expected", MESSY)
def test_normalize_messy(raw, expected):
    assert normalize_id(raw) == expected


KNOWN = {
    "section-2B.04-paragraph-4",
    "table-2C-3",
    "table-2B-1-sheet-5-row-R8-1",
    "figure-6P-12",
}


def test_normalize_known():
    assert normalize_id("SECTION-2b.04-PARAGRAPH-4", KNOWN) == "section-2B.04-paragraph-4"
    assert normalize_id("table-2B-1-sheet-5-row-r8-1", KNOWN) == "table-2B-1-sheet-5-row-R8-1"
    assert normalize_id("figure-6p-12", KNOWN) == "figure-6P-12"
    assert normalize_id("figure-2B-9", KNOWN) is None
    assert normalize_id("table-9z-9", KNOWN) is None
    assert normalize_id("section-2B.04-paragraph-4", set()) is None


def test_normalize_known_sheet1_falls_back_to_sheetless():
    assert normalize_id("table-2C-3-sheet-1", KNOWN) == "table-2C-3"
    assert normalize_id("TABLE-2c-3-SHEET-01", KNOWN) == "table-2C-3"
    # A -sheet-1 id that is itself known stays as written.
    known = {"figure-6P-12-sheet-1"}
    assert normalize_id("figure-6P-12-sheet-1", known) == "figure-6P-12-sheet-1"
    # A -sheet-2 id never falls back.
    assert normalize_id("table-2C-3-sheet-2", KNOWN) is None


@pytest.mark.parametrize(
    ("id", "label"),
    [
        ("section-2B.04-paragraph-4", "Section 2B.04, Paragraph 4"),
        ("section-2B.04-paragraph-4-sentence-2", "Section 2B.04, Paragraph 4, Sentence 2"),
        ("figure-2B-1", "Figure 2B-1"),
        ("figure-6P-12-sheet-2", "Figure 6P-12, Sheet 2"),
        ("table-2B-1-sheet-5", "Table 2B-1, Sheet 5"),
        ("table-2B-1-sheet-5-row-R8-1", "Table 2B-1, Sheet 5, Row R8-1"),
        ("figure-6P-2-note-3", "Figure 6P-2, Note 3"),
        ("table-2B-1-row-R8-1", "Table 2B-1, Row R8-1"),
        ("figure-6P-13-note-13A", "Figure 6P-13, Note 13A"),
    ],
)
def test_label(id, label):
    assert label_for(id) == label


def test_label_rejects():
    with pytest.raises(ValueError):
        label_for(None)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        label_for("2B.04")
    with pytest.raises(ValueError):
        label_for("hello")
    with pytest.raises(ValueError):
        label_for("section-2B.4-paragraph-4")
