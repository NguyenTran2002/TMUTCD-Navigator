"""Numbered paragraphs as citable units: verbatim text, sentences, spans, flags."""

import re

import pytest

from tmutcd_navigator.parser import structure
from tmutcd_navigator.parser.paragraphs import extract_paragraphs

FIELDS = (
    "id",
    "kind",
    "part",
    "chapter",
    "section",
    "section_title",
    "number",
    "ptype",
    "text",
    "struck",
    "sentences",
    "rows",
    "labels",
    "caption",
    "pdf_pages",
    "page_labels",
    "spans",
    "flags",
    "refs",
)


@pytest.fixture(scope="module")
def extraction(manual_pdf):
    sections = structure.load_sections(manual_pdf)
    units, unassigned = extract_paragraphs(manual_pdf, sections)
    return sections, units, unassigned


@pytest.mark.needs_manual
def test_stop_sign_paragraphs(extraction):
    _sections, units, _ = extraction
    got = [next(u for u in units if u.id == f"section-2B.04-paragraph-{n}") for n in range(1, 10)]
    assert [u.ptype for u in got] == [
        "Standard",
        "Standard",
        "Standard",
        "Standard",
        "Standard",
        "Support",
        "Guidance",
        "Option",
        "Support",
    ]
    assert [u.number for u in got] == list(range(1, 10))


@pytest.mark.needs_manual
def test_stop_sign_paragraph_4_sentences(extraction):
    _sections, units, _ = extraction
    unit = next(u for u in units if u.id == "section-2B.04-paragraph-4")
    assert len(unit.sentences) == 2
    assert unit.sentences[1]["text"] == (
        "The ALL-WAY plaque shall have a white legend and border on a red background."
    )
    assert " ".join(s["text"] for s in unit.sentences) == unit.text


@pytest.mark.needs_manual
def test_hyphenated_sign_code_across_lines(extraction):
    _sections, units, _ = extraction
    by_id = {u.id: u for u in units}
    p2 = by_id["section-4L.02-paragraph-2"]
    assert p2.text.endswith("sign that it supplements.")
    p15 = by_id.get("section-4L.02-paragraph-15")
    if p15 is not None:
        assert p15.text.startswith("Section 4I.05")


@pytest.mark.needs_manual
def test_yield_list_sentences(extraction):
    _sections, units, _ = extraction
    unit = next(u for u in units if u.id == "section-2B.10-paragraph-2")
    texts = [s["text"] for s in unit.sentences]
    for letter in "ABCDEF":
        assert any(t.startswith(f"{letter}. ") for t in texts)
    assert any(t.startswith("A. Intersection sight distance") for t in texts)
    assert any(t.startswith("F. The functional classification") for t in texts)


@pytest.mark.needs_manual
def test_no_header_footer_text_leaks(extraction):
    _sections, units, _ = extraction
    for unit in units:
        assert "November 2026" not in unit.text
        assert "TMUTCD 2025" not in unit.text
        assert "May 2023" not in unit.text
        for s in unit.sentences:
            assert "November 2026" not in s["text"]
            assert "May 2023" not in s["text"]


@pytest.mark.needs_manual
def test_definitions_paragraph_is_long(extraction):
    _sections, units, _ = extraction
    unit = next(u for u in units if u.id == "section-1C.02-paragraph-3")
    assert len(unit.pdf_pages) > 10
    assert len(unit.sentences) > 100


@pytest.mark.needs_manual
def test_spans_within_section_pages(extraction):
    sections, units, _ = extraction
    ranges = {s.id: (s.start_page + 1, s.end_page + 1) for s in sections}
    for unit in units:
        lo, hi = ranges[unit.section]
        assert unit.spans, unit.id
        for span in unit.spans:
            assert lo <= span["page"] <= hi, (unit.id, span)
        assert unit.pdf_pages == [s["page"] for s in unit.spans]


@pytest.mark.needs_manual
def test_texas_letter_suffix_sections_are_units(extraction):
    _sections, units, _ = extraction
    assert any(re.fullmatch(r"\d[A-Z]\.\d{2}[A-Z]", u.section) for u in units)
    # The deleted 2B.23 section has no paragraphs of its own.
    assert not any(u.section == "2B.23" for u in units)


@pytest.mark.needs_manual
def test_unbookmarked_sections_own_their_paragraphs(extraction):
    _sections, units, _ = extraction
    by_section: dict[str, list[int]] = {}
    for u in units:
        by_section.setdefault(u.section, []).append(u.number)
    # 2G.21 has nine paragraphs (01-07 on PDF page 545, 08-09 on page 546);
    # without its own Section, 08-09 were extracted as 2G.20's.
    assert by_section["2G.21"] == list(range(1, 10))
    assert by_section["2G.20"] == [1, 2, 3, 4]
    assert not any(u.section == "2G.20" and "turn-outs" in u.text for u in units)


@pytest.mark.needs_manual
def test_no_duplicate_paragraph_numbers(extraction):
    _sections, units, _ = extraction
    seen = [(u.section, u.number) for u in units]
    assert len(seen) == len(set(seen))


@pytest.mark.needs_manual
def test_to_json_shape(extraction):
    _sections, units, _ = extraction
    unit = next(u for u in units if u.id == "section-2B.04-paragraph-1")
    data = unit.to_json()
    assert list(data) == list(FIELDS)
    assert data["kind"] == "paragraph"
    assert data["rows"] is None and data["labels"] is None and data["caption"] is None
    assert isinstance(data["struck"], list)
    assert set(data["flags"]) == {"texas_change", "revised", "deleted"}
    for s in data["sentences"]:
        assert set(s) == {"n", "text", "spans", "flags", "struck"}
        assert set(s["flags"]) == {"texas_change", "revised"}
        assert isinstance(s["struck"], list)
        for span in s["spans"]:
            assert set(span) == {"page", "bbox"}
            assert len(span["bbox"]) == 4
    for span in data["spans"]:
        assert set(span) == {"page", "bbox"}
    assert len(data["refs"]) == len(set(data["refs"]))


@pytest.mark.needs_manual
def test_sentence_join_equals_text(extraction):
    _sections, units, _ = extraction
    for unit in units:
        assert " ".join(s["text"] for s in unit.sentences) == unit.text, unit.id


@pytest.mark.needs_manual
def test_typical_applications_section_has_its_own_paragraphs(extraction):
    _sections, units, _unassigned = extraction
    ids = [u.id for u in units if u.section == "6P.01"]
    assert ids == [f"section-6P.01-paragraph-{n}" for n in range(1, 8)]


@pytest.mark.needs_manual
def test_struck_beacon_definition_on_page_58(extraction):
    # PDF page 58: the Beacon definition's item (a) is struck, so the live
    # sentence reads "(a) —DELETED" (the em dash and blue marker are live)
    # and the struck fragment stays out of the sentence text.
    _sections, units, _ = extraction
    unit = next(u for u in units if u.id == "section-1C.02-paragraph-3")
    s = next(s for s in unit.sentences if "(a) —DELETED" in s["text"])
    # The whole Beacon definition is one sentence (the (a)…(g) items do not
    # end on line starts), so its live text runs from "(a) —DELETED" through
    # item (g) with the struck item name left out.
    assert s["text"].startswith(
        "Types of beacons include: (a) —DELETED (b) Intersection Control Beacon—a beacon "
        "used only at an intersection to control two or more directions of travel. "
    )
    assert s["text"].endswith("supplement an appropriate warning or regulatory sign or marker.")
    assert "Emergency-Vehicle Hybrid Beacon" not in s["text"]
    assert s["struck"] == ["Emergency-Vehicle Hybrid Beacon"]
    assert "Emergency-Vehicle Hybrid Beacon" not in unit.text
    # The same definition is struck again in item 73 (PDF page 61).
    s73 = next(s for s in unit.sentences if s["text"] == "73. —DELETED")
    assert s73["struck"] == ["Emergency-Vehicle Hybrid Beacon"]


@pytest.mark.needs_manual
def test_no_unit_text_contains_a_struck_fragment(extraction):
    _sections, units, _ = extraction
    for unit in units:
        for frag in unit.struck:
            assert frag not in unit.text, (unit.id, frag)
        for s in unit.sentences:
            for frag in s["struck"]:
                assert frag not in s["text"], (unit.id, s["n"], frag)
