import re

import pytest

pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.accounting import PageLines  # noqa: E402
from tmutcd_navigator.parser.pages import Line, Page, load_page, normalize_text  # noqa: E402
from tmutcd_navigator.parser.paragraphs import (  # noqa: E402
    _Char,
    _Paragraph,
    _Row,
    _unit,
    _Walker,
    extract_paragraphs_report,
    is_blue,
)
from tmutcd_navigator.parser.structure import Section, load_sections  # noqa: E402

SCHEMA = [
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
    "header_rows",
    "header_footnotes",
    "notes",
    "labels",
    "caption",
    "pdf_pages",
    "page_labels",
    "spans",
    "flags",
    "refs",
]


@pytest.fixture(scope="module")
def sections(manual_pdf):
    return load_sections(manual_pdf)


@pytest.fixture(scope="module")
def report(manual_pdf, sections):
    return extract_paragraphs_report(manual_pdf, sections)


@pytest.fixture(scope="module")
def units(report):
    return {u.id: u for u in report.units}


def _section(units, section_id):
    return [u for u in units.values() if u.section == section_id]


@pytest.mark.needs_manual
def test_stop_sign_section_paragraphs_and_types(units):
    paragraphs = _section(units, "2B.04")
    assert [u.number for u in paragraphs] == list(range(1, 10))
    assert [u.ptype for u in paragraphs] == ["Standard"] * 5 + [
        "Support",
        "Guidance",
        "Option",
        "Support",
    ]
    assert all(u.kind == "paragraph" and u.chapter == "2B" and u.part == 2 for u in paragraphs)
    assert paragraphs[0].section_title == "STOP Sign (R1-1) and ALL-WAY Plaque (R1-3P)"


@pytest.mark.needs_manual
def test_all_way_plaque_sentences(units):
    u = units["section-2B.04-paragraph-4"]
    assert len(u.sentences) == 2
    second = u.sentences[1]
    assert second.n == 2
    assert (
        second.text
        == "The ALL-WAY plaque shall have a white legend and border on a red background."
    )
    assert u.text == " ".join(s.text for s in u.sentences)
    assert u.pdf_pages == [129] and u.page_labels == ["87"]
    # The second sentence starts mid-line: its first box is clipped to its first character.
    assert [r.page for r in second.spans] == [129, 129]
    assert second.spans[0].bbox[0] > 400 and second.spans[1].bbox[0] < 70
    assert not u.flags.texas_change and not u.flags.revised


@pytest.mark.needs_manual
def test_wrapped_line_starting_with_a_number_is_not_a_paragraph(units):
    p2 = units["section-4L.02-paragraph-2"]
    assert p2.text.endswith("sign that it supplements.")
    assert "W11-15 sign that it supplements." in p2.text
    p15 = units["section-4L.02-paragraph-15"]
    assert p15.text.startswith("Section 4I.05")
    assert p15.ptype == "Support"


@pytest.mark.needs_manual
def test_no_running_headers_footers_or_hidden_text(report):
    for u in report.units:
        for furniture in ("November 2026", "November 2025", "TMUTCD 2025", "May 2023"):
            assert furniture not in u.text, u.id
        assert not re.search(r"\bRev\. ?1\b", u.text), u.id


@pytest.mark.needs_manual
def test_inner_list_items_are_sentences(units):
    u = units["section-2B.10-paragraph-2"]
    starts = [s.text for s in u.sentences if re.match(r"[A-F]\. ", s.text)]
    assert starts[0].startswith("A. Intersection sight distance")
    assert starts[-1].startswith("F. The functional classification")
    assert [s[0] for s in starts] == list("ABCDEF")
    # The nested numbered items are sentences too.
    assert any(
        s.text.startswith("1. For changing from no intersection control") for s in u.sentences
    )


@pytest.mark.needs_manual
def test_every_paragraph_lies_in_its_section(report, sections):
    by_id = {s.id: s for s in sections}
    for u in report.units:
        s = by_id[u.section]
        assert u.spans, u.id
        assert any(s.start_page + 1 <= r.page <= s.end_page + 1 for r in u.spans), u.id
        assert u.pdf_pages == sorted({r.page for r in u.spans}), u.id
        for sentence in u.sentences:
            assert sentence.spans, (u.id, sentence.n)


@pytest.mark.needs_manual
def test_sentences_rebuild_the_text(report):
    for u in report.units:
        assert u.text and u.text == " ".join(s.text for s in u.sentences), u.id
        assert [s.n for s in u.sentences] == list(range(1, len(u.sentences) + 1))
        assert "  " not in u.text and u.text == u.text.strip(), u.id


@pytest.mark.needs_manual
def test_no_duplicates_and_no_problems(report):
    assert report.duplicates == []
    assert report.problems == []
    assert all(u.ptype in ("Standard", "Guidance", "Option", "Support") for u in report.units)


@pytest.mark.needs_manual
def test_texas_sections_with_a_letter_suffix(units):
    assert "section-2B.43A-paragraph-1" in units
    assert any(u.section[-1].isalpha() for u in units.values())


@pytest.mark.needs_manual
def test_definitions_paragraph_is_one_long_unit(units):
    u = units["section-1C.02-paragraph-3"]
    assert len(u.pdf_pages) > 10
    assert len(u.sentences) > 290
    assert u.sentences[1].text.startswith("1. Accessible Pedestrian Signal—a device")


@pytest.mark.needs_manual
def test_deleted_sections_have_no_paragraphs(report):
    assert "2B.23" in report.empty_sections
    assert "2B.04" not in report.empty_sections


@pytest.mark.needs_manual
def test_figure_notes_pages_are_skipped(report, units):
    # Notes for Figure 6P-1 (Typical Application 1) are on PDF page 1010.
    assert 1010 in report.skipped_pages
    assert not any(1010 in u.pdf_pages for u in units.values())


@pytest.mark.needs_manual
def test_figure_labels_stay_out_of_paragraphs(report, units):
    # Figure 4L-1 (PDF page 869) holds sign labels and numbered notes.
    assert any(x.page == 869 and x.text == "W11-2" for x in report.unassigned)
    assert not any(869 in u.pdf_pages for u in units.values())


@pytest.mark.needs_manual
def test_paragraph_continues_beside_a_figure(units):
    u = units["section-2C.13-paragraph-1"]
    assert u.text.endswith(
        "relation to either a speed limit (R2-1) sign or a horizontal alignment warning sign "
        "assembly with a posted advisory speed."
    )


@pytest.mark.needs_manual
def test_line_cut_in_two_by_the_pdf_is_joined_without_a_space(units):
    u = units["section-2E.28-paragraph-4"]
    assert "(see Figure 2E-17) for a single-lane drop. For a two-lane drop," in u.text


@pytest.mark.needs_manual
def test_no_word_is_split_by_a_soft_hyphen(report, units):
    """A line whose last visible character is a soft hyphen continues its word on the next line."""
    joined: list[tuple[str, str]] = []
    pending: tuple[str, str] | None = None  # (unit id, last word of the soft-hyphen line)
    for page_lines in report.lines:
        for piece in page_lines.pieces:
            if piece.role != "paragraph":
                pending = None
                continue
            if pending is not None and pending[0] == piece.unit:
                joined.append((piece.unit, pending[1] + normalize_text(piece.text).split()[0]))
            pending = None
            if piece.text.rstrip().endswith("\u00ad"):
                pending = (piece.unit, normalize_text(piece.text).split()[-1])
    assert joined
    for unit_id, word in joined:
        assert re.search(rf"\b{re.escape(word)}\b", units[unit_id].text), (unit_id, word)


@pytest.mark.needs_manual
def test_a_spaced_hyphen_at_a_line_end_keeps_its_space(units):
    u = units["section-2E.17-paragraph-1"]
    assert "PARK - RIDE" in u.text
    assert "PARK -RIDE" not in u.text


@pytest.mark.needs_manual
def test_a_hyphen_after_a_letter_still_joins_closed(units):
    assert "conventional-sized" in units["section-2A.07-paragraph-9"].text
    assert "governmental-approved" in units["section-1C.02-paragraph-3"].text
    assert "independently-mounted" in units["section-2E.55-paragraph-3"].text


@pytest.mark.needs_manual
def test_opm_us_definition_stays_one_sentence(units):
    u = units["section-1C.03-paragraph-1"]
    assert "44. OPM—U.S. Office of Personnel Management" in [s.text for s in u.sentences]


@pytest.mark.needs_manual
def test_chapter_title_at_body_size_ends_a_paragraph(units):
    assert "CHAPTER 4N" not in units["section-4M.03-paragraph-6"].text


@pytest.mark.needs_manual
def test_texas_and_revision_flags(units):
    u = units["section-2B.06-paragraph-2"]  # "the TMUTCD", with the T in Texas blue
    assert u.flags.texas_change and u.flags.texas_colors == ["#005cab"]
    flagged = [s for s in u.sentences if s.flags.texas_change]
    assert flagged and all("TMUTCD" in s.text for s in flagged)
    assert units["section-4L.02-paragraph-15"].flags.revised
    assert not units["section-4L.02-paragraph-16"].flags.revised


@pytest.mark.needs_manual
def test_refs(units):
    u = units["section-2B.04-paragraph-1"]
    assert u.refs == ["figure-2B-1"]
    assert "section-2B.12" in units["section-2B.04-paragraph-4"].refs


@pytest.mark.needs_manual
def test_to_json_follows_the_schema(units):
    data = units["section-2B.04-paragraph-4"].to_json()
    assert list(data) == SCHEMA
    assert data["kind"] == "paragraph" and data["number"] == 4
    assert data["rows"] is None and data["labels"] is None and data["caption"] is None
    assert data["header_rows"] is None and data["header_footnotes"] is None
    assert data["notes"] is None
    assert list(data["sentences"][0]) == ["n", "text", "struck", "spans", "flags"]
    assert list(data["spans"][0]) == ["page", "bbox"] and len(data["spans"][0]["bbox"]) == 4
    assert list(data["flags"]) == ["texas_change", "revised", "texas_colors", "deleted"]
    assert data["struck"] == [] and data["sentences"][0]["struck"] == []


@pytest.mark.needs_manual
def test_struck_definition_keeps_only_its_live_text(units):
    u = units["section-1C.02-paragraph-3"]
    first = next(s for s in u.sentences if s.spans[0].page == 58 and s.text.startswith("(a) "))
    assert first.text == "(a) \u2014DELETED"
    assert first.struck == ["Emergency-Vehicle Hybrid Beacon"]
    assert first.flags.deleted and not u.flags.deleted
    # Two boxes on the line: "(a)" and "—DELETED", not the struck words between them.
    assert len(first.spans) == 2
    assert first.spans[0].bbox[2] < 135.0 < 298.0 < first.spans[1].bbox[0]
    following = u.sentences[first.n]
    assert following.text.startswith("(b) Intersection Control Beacon")
    assert u.struck == ["Emergency-Vehicle Hybrid Beacon"] * 3
    assert "Emergency-Vehicle Hybrid Beacon" not in u.text


@pytest.mark.needs_manual
def test_no_unit_text_holds_struck_text(manual_pdf, report, sections):
    # Struck runs read straight from the body pages, each joined across its line.
    runs: set[str] = set()
    for index in range(sections[0].start_page, len(manual_pdf)):
        for line in load_page(manual_pdf, index).lines:
            run: list[str] = []
            for span in [*line.spans, None]:
                if span is not None and span.struck:
                    run.append(span.text)
                elif run:
                    runs.add(" ".join(normalize_text("".join(run)).split()))
                    run = []
    runs.discard("")
    assert len(runs) > 40
    for u in report.units:
        assert not [r for r in runs if r in u.text], u.id
        for fragment in u.struck:
            assert fragment and fragment not in u.text, u.id
        for sentence in u.sentences:
            for fragment in sentence.struck:
                assert fragment not in sentence.text, (u.id, sentence.n)
                assert fragment in u.struck, (u.id, sentence.n)
    assert sum(len(u.struck) for u in report.units) == 3


SECTION = Section("9Z.01", "Test", "9Z", "Test", 9, "Test", 0, 0)


def _paragraph(*pieces: tuple[str, bool]) -> _Paragraph:
    """A one-line paragraph from (text, struck) pieces, each character 5 pt wide."""
    para = _Paragraph(SECTION, 1, "Standard")
    para.rows.append(_Row(0, (60.0, 100.0, 560.0, 115.0), 0, False, (0, 0)))
    para.page_labels[0] = "i"
    x = 60.0
    for text, struck in pieces:
        for ch in text:
            para.chars.append(ch)
            para.src.append(_Char(0, x, x + 5.0, None, struck))
            x += 5.0
    return para


def test_struck_sentence_is_dropped_and_numbering_has_no_gap():
    unit = _unit(
        _paragraph(
            ("Signs shall be used. ", False),
            ("Plaques shall not be used.", True),
            (" Markings may be used.", False),
        )
    )
    assert [(s.n, s.text) for s in unit.sentences] == [
        (1, "Signs shall be used."),
        (2, "Markings may be used."),
    ]
    assert unit.text == "Signs shall be used. Markings may be used."
    assert unit.struck == ["Plaques shall not be used."]
    assert all(s.struck == [] for s in unit.sentences)
    assert not unit.flags.deleted


def test_struck_words_inside_a_sentence():
    unit = _unit(_paragraph(("Use the ", False), ("R2-3P", True), (" plaque.", False)))
    assert unit.text == "Use the plaque."
    assert unit.sentences[0].struck == ["R2-3P"] and unit.struck == ["R2-3P"]
    assert len(unit.sentences[0].spans) == 2


def test_wholly_struck_paragraph_is_kept_as_deleted():
    unit = _unit(_paragraph(("Night speed limits may be posted.", True), (" DELETED", False)))
    assert unit.text == "DELETED"
    assert unit.flags.deleted
    assert unit.struck == ["Night speed limits may be posted."]
    assert [s.text for s in unit.sentences] == ["DELETED"]


@pytest.mark.parametrize(
    ("color", "blue"),
    [
        (0x005CAB, True),
        (0x0000FF, True),
        (0x1E5E9E, True),
        (0x1057A8, True),
        (0x0056A9, True),
        (0x231F20, False),
        (0xD78DD5, False),
        (0xFFFFFF, False),
    ],
)
def test_is_blue(color, blue):
    assert is_blue(color) is blue


def _joined(*lines: str) -> str:
    """The paragraph text of a one-paragraph page whose lines join in order."""
    walker = _Walker(None, [])
    walker.acc = PageLines(page=1, label="1", width=612.0, height=792.0, lines=[], removed=[])
    walker.para = _Paragraph(SECTION, 1, "Standard")
    page = Page(
        index=0, label="1", width=612.0, height=792.0, lines=[], removed=[], revision_bars=[]
    )
    for row, text in enumerate(lines):
        x0, y0 = 63.0, 100.0 + 15.0 * row
        spans = [
            {
                "text": text,
                "bbox": (x0, y0, x0 + 5.0 * len(text), y0 + 12.0),
                "font": "TimesNewRoman",
                "size": 11.0,
                "color": 0x231F20,
                "chars": [
                    {"c": ch, "bbox": (x0 + 5.0 * i, y0, x0 + 5.0 * (i + 1), y0 + 12.0)}
                    for i, ch in enumerate(text)
                ],
            }
        ]
        line = Line(spans=[], bbox=(x0, y0, x0 + 5.0 * len(text), y0 + 12.0), text=text)
        walker._append(page, line, spans, row)
    return "".join(walker.para.chars)


def test_lines_join_with_one_space():
    assert _joined("The sign shall be", "used.") == "The sign shall be used."


def test_a_soft_hyphen_at_a_line_end_joins_its_word_without_a_space():
    assert _joined("the American Asso\u00ad", "ciation of Officials.") == (
        "the American Association of Officials."
    )


def test_a_spaced_hyphen_joins_the_next_line_with_a_space():
    assert _joined("One exception is the PARK -", "RIDE Supplemental sign.") == (
        "One exception is the PARK - RIDE Supplemental sign."
    )


def test_a_hyphen_after_a_letter_joins_without_a_space():
    assert _joined("use the W11-", "15 sign.") == "use the W11-15 sign."
