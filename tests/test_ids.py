import subprocess
import sys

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

EXAMPLES = [
    "section-2B.04-paragraph-4",
    "section-2B.04-paragraph-4-sentence-2",
    "section-2B.43A-paragraph-1",
    "figure-2B-1",
    "figure-6B-4A",
    "figure-6P-12-sheet-2",
    "table-2C-3",
    "table-2B-1-sheet-5",
    "table-2B-1-sheet-5-row-R8-1",
    "table-2B-1-sheet-5-row-R1-2aP",
    "table-2C-3-row-12",
    "figure-6P-2-note-3",
    "figure-6P-13-note-13A",
]


def test_builders():
    assert paragraph_id("2B.04", 4) == "section-2B.04-paragraph-4"
    assert sentence_id("2B.04", 4, 2) == "section-2B.04-paragraph-4-sentence-2"
    assert figure_id("2B-1") == "figure-2B-1"
    assert figure_id("6P-12", 2) == "figure-6P-12-sheet-2"
    assert table_id("2B-1", 5) == "table-2B-1-sheet-5"
    assert table_id("2B-1", 5, "R8-1") == "table-2B-1-sheet-5-row-R8-1"
    assert table_id("2C-3", None) == "table-2C-3"
    assert table_id("2C-3", None, "M1-5PT") == "table-2C-3-row-M1-5PT"
    assert note_id("6P-2", 3) == "figure-6P-2-note-3"
    assert note_id("6P-13", "13A") == "figure-6P-13-note-13A"


@pytest.mark.parametrize(
    "build",
    [
        lambda: paragraph_id("2B.4", 4),
        lambda: paragraph_id("2b.04", 4),
        lambda: paragraph_id("2B.04", 0),
        lambda: sentence_id("2B.04", 4, 0),
        lambda: figure_id("2B-01"),
        lambda: figure_id("6P-12", 0),
        lambda: table_id("2B-1", 5, "row-1"),
        lambda: note_id("6P-2", "03"),
    ],
)
def test_builders_reject_invalid_parts(build):
    with pytest.raises(ValueError):
        build()


@pytest.mark.parametrize("x", EXAMPLES)
def test_round_trip(x):
    parsed = parse_id(x)
    assert parsed is not None
    assert parsed.canonical == x
    assert normalize_id(x) == x
    assert normalize_id(label_for(x)) == x


def test_parsed_parts():
    assert parse_id("section-2B.04-paragraph-4-sentence-2") == ParsedId(
        "sentence", section="2B.04", paragraph=4, sentence=2
    )
    assert parse_id("table-2B-1-sheet-5-row-R8-1") == ParsedId(
        "table_row", number="2B-1", sheet=5, row_key="R8-1"
    )
    assert parse_id("figure-6P-13-note-13A") == ParsedId("note", number="6P-13", note="13A")
    assert parse_id("figure-6P-12-sheet-2") == ParsedId("figure", number="6P-12", sheet=2)
    assert parse_id("table-2C-3") == ParsedId("table", number="2C-3")


@pytest.mark.parametrize(
    "raw",
    ["section-2b.04-paragraph-4", "section-2B.04-paragraph-04", "[figure-2B-1]", "", None],
)
def test_parse_id_takes_only_canonical_ids(raw):
    assert parse_id(raw) is None


@pytest.mark.parametrize(
    "raw",
    [
        "[section-2B.04-paragraph-4]",
        "Paragraph [section-2B.04-paragraph-04]",
        "SECTION-2b.04-PARAGRAPH-4",
        "section 2B.04 paragraph 4",
        "Section 2B.04, Paragraph 4",
        "  `section-2B.04-paragraph-4`  ",
        '"section-2B.04-paragraph-4"',
        "ID: section-2B.04-paragraph-4",
        "section_2B.04_paragraph_4",
        "section--2B.04--paragraph--004",
        "(section-2B.04-paragraph-4).",
        "Paragraph section-2B.04-paragraph-4",
        "Section: 2B.04, Paragraph: 4",
        "section–2B.04–paragraph–4",
    ],
)
def test_normalize_paragraph_variants(raw):
    assert normalize_id(raw) == "section-2B.04-paragraph-4"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("section-2b.43a-paragraph-1", "section-2B.43A-paragraph-1"),
        ("Section 1A.04A Paragraph 2 Sentence 03", "section-1A.04A-paragraph-2-sentence-3"),
        ("table 2b-1 sheet 05 row R8-1", "table-2B-1-sheet-5-row-R8-1"),
        ("table-2B-1-sheet-5-row-r8-1", "table-2B-1-sheet-5-row-r8-1"),
        ("Table 2C-3, Row 007", "table-2C-3-row-7"),
        ("figure-6p-12-sheet-02", "figure-6P-12-sheet-2"),
        ("Figure [figure-2B-01]", "figure-2B-1"),
        ("FIGURE 6b-4a", "figure-6B-4A"),
        ("figure 6P-13 note 13a", "figure-6P-13-note-13A"),
        ("Figure 6P-2, Note 03", "figure-6P-2-note-3"),
        ("{table-2B-1-sheet-5}", "table-2B-1-sheet-5"),
    ],
)
def test_normalize_variants(raw, expected):
    assert normalize_id(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "2B.04",
        "hello",
        "section-2B.4-paragraph-4",  # Section numbers have two digits: do not guess.
        "section-2B.004-paragraph-4",
        "section-2B.04",
        "section-2B.04-paragraph-0",
        "section-2B.04-paragraph-4-sentence-0",
        "section-2B.04-para-4",
        "2B.04-paragraph-4",
        "figure-2B",
        "figure-2B-1-sheet-0",
        "figure-2B-1-row-R8-1",  # Rows belong to tables.
        "table-2B-1-row-5-sheet-2",  # Misordered: "5-sheet-2" is not a row key.
        "table-2B-1-row-0",
        "table-2B-1-note-3",  # Notes belong to figures.
        "figure-6P-12-sheet-2-note-3",
        "[section-2B.04-paragraph-4",
        "",
        "   ",
        None,
    ],
)
def test_normalize_rejects(raw):
    assert normalize_id(raw) is None


KNOWN = frozenset(
    {
        "section-2B.04-paragraph-4",
        "figure-2B-1",
        "figure-6P-12-sheet-1",
        "figure-6P-12-sheet-2",
        "table-2C-3",
        "table-2C-3-row-R1-2aP",
        "table-2B-1-sheet-5-row-R8-1",
    }
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("section 2B.04 paragraph 04", "section-2B.04-paragraph-4"),
        ("section-2B.04-paragraph-5", None),  # well formed, but not in the manual
        ("table-2C-3-row-r1-2ap", "table-2C-3-row-R1-2aP"),
        ("TABLE 2C-3 ROW R1-2AP", "table-2C-3-row-R1-2aP"),
        ("table-2B-1-sheet-5-row-r8-1", "table-2B-1-sheet-5-row-R8-1"),
        ("table-2B-1-sheet-5-row-R8-2", None),
        # A single-sheet table or figure cited as sheet 1 maps to its sheet-less id.
        ("table-2C-3-sheet-1", "table-2C-3"),
        ("figure-2B-1-sheet-01", "figure-2B-1"),
        ("table-2C-3-sheet-1-row-R1-2ap", "table-2C-3-row-R1-2aP"),
        ("table-2C-3-sheet-2", None),
        # A figure that has sheets keeps them.
        ("figure-6P-12-sheet-1", "figure-6P-12-sheet-1"),
        ("figure-6P-12", None),
        ("hello", None),
    ],
)
def test_normalize_against_known(raw, expected):
    assert normalize_id(raw, KNOWN) == expected


def test_normalize_against_known_is_none_when_case_is_ambiguous():
    known = {"table-2C-3-row-W1-1a", "table-2C-3-row-W1-1A"}
    assert normalize_id("table-2C-3-row-W1-1a", known) == "table-2C-3-row-W1-1a"
    assert normalize_id("table-2C-3-row-w1-1a", known) is None


@pytest.mark.parametrize(
    ("x", "label"),
    [
        ("section-2B.04-paragraph-4", "Section 2B.04, Paragraph 4"),
        ("section-2B.04-paragraph-4-sentence-2", "Section 2B.04, Paragraph 4, Sentence 2"),
        ("figure-2B-1", "Figure 2B-1"),
        ("figure-6P-12-sheet-2", "Figure 6P-12, Sheet 2"),
        ("table-2C-3", "Table 2C-3"),
        ("table-2B-1-sheet-5", "Table 2B-1, Sheet 5"),
        ("table-2B-1-sheet-5-row-R8-1", "Table 2B-1, Sheet 5, Row R8-1"),
        ("figure-6P-2-note-3", "Figure 6P-2, Note 3"),
        ("figure-6P-13-note-13A", "Figure 6P-13, Note 13A"),
    ],
)
def test_label_for(x, label):
    assert label_for(x) == label


@pytest.mark.parametrize("bad", ["hello", "section 2B.04 paragraph 4", "", None])
def test_label_for_rejects_invalid_ids(bad):
    with pytest.raises(ValueError):
        label_for(bad)


def test_importing_ids_does_not_import_pymupdf():
    code = "import sys, tmutcd_navigator.parser.ids; assert 'pymupdf' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)
