import re

import pytest

pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.pages import Line, Page, Span, load_page  # noqa: E402
from tmutcd_navigator.parser.structure import load_sections, locate_heading  # noqa: E402

# Section bookmarks, written independently of the parser: "Section 2B.04<tab>Title", Texas
# suffixes ("2B.43A"), six Chapter 2G bookmarks without "Section", and two without a space before
# the title ("Section 2H.11Reference ...").
SECTION_BOOKMARK = re.compile(r"(?:Section\s*)?(\d[A-Z]\.\d{2}(?:[A-Z](?![a-z]))?)(?!\d)")
STRICT_BOOKMARK = re.compile(r"^Section \d[A-Z]\.\d{2}[A-Z]?\b")
# Printed with a heading in Chapter 2G but given no bookmark.
UNBOOKMARKED = {"2G.21"}

STOP_SIGN = 128  # PDF page 129: Sections 2B.04 and 2B.05


@pytest.fixture(scope="module")
def sections(manual_pdf):
    return load_sections(manual_pdf)


@pytest.fixture(scope="module")
def by_id(sections):
    return {s.id: s for s in sections}


def _page(*lines: tuple[str, float, bool]) -> Page:
    """A page of single-span lines given as (text, x0, bold), 20 pt apart."""
    built = []
    for n, (text, x0, bold) in enumerate(lines):
        bbox = (x0, 40.0 + 20 * n, 500.0, 52.0 + 20 * n)
        span = Span(text, bbox, "Arial", 12.0, bold, False, 0)
        built.append(Line([span], bbox, text))
    return Page(0, "1", 612.0, 792.0, built, [], [])


# locate_heading (no PDF needed)


def test_locate_heading_finds_the_heading_line():
    page = _page(("Section 2B.03\tSize", 54.0, True), ("Section 2B.04 STOP Sign", 54.0, True))
    assert locate_heading(page, "2B.04") == 60.0


@pytest.mark.parametrize(
    "text", ["Section 2B.040 Other", "Sect. 2B.04", "Section 2B.04A Texas", "Section 2B.04."]
)
def test_locate_heading_needs_the_exact_id(text):
    assert locate_heading(_page((text, 54.0, True)), "2B.04") is None


def test_locate_heading_accepts_an_id_alone_on_its_line():
    assert locate_heading(_page(("Section 2F.01 ", 54.0, True)), "2F.01") == 40.0
    assert locate_heading(_page(("Section 2F.01", 54.0, True)), "2F.01") == 40.0


def test_locate_heading_skips_references_and_plain_text():
    page = _page(
        ("Section 2G.19 for the incorporation of", 63.4, True),  # paragraph text
        ("Section 2G.19 contains", 54.0, False),  # not bold
    )
    assert locate_heading(page, "2G.19") is None


# The manual


@pytest.mark.needs_manual
def test_stop_sign_section(by_id):
    s = by_id["2B.04"]
    assert s.title == "STOP Sign (R1-1) and ALL-WAY Plaque (R1-3P)"
    assert (s.chapter, s.part) == ("2B", 2)
    assert s.chapter_title == "REGULATORY SIGNS, BARRICADES, AND GATES"
    assert s.part_title == "Signs"
    assert s.start_page == STOP_SIGN
    assert by_id["2B.05"].start_page == STOP_SIGN


@pytest.mark.needs_manual
def test_level_three_section_in_6p(by_id):
    s = by_id["6P.01"]
    assert (s.title, s.chapter, s.part) == ("Typical Applications", "6P", 6)


@pytest.mark.needs_manual
def test_ids_are_unique(sections):
    assert len({s.id for s in sections}) == len(sections)


@pytest.mark.needs_manual
def test_every_section_bookmark_is_a_section(manual_pdf, sections):
    titles = [title for _, title, _ in manual_pdf.get_toc()]
    ids = {m[1] for t in titles if (m := SECTION_BOOKMARK.match(t))}
    assert {s.id for s in sections} == ids | UNBOOKMARKED
    assert len(sections) == len(ids) + len(UNBOOKMARKED)
    strict = [t for t in titles if STRICT_BOOKMARK.match(t)]
    assert len(strict) == len(ids) - 8  # the eight non-standard titles above


@pytest.mark.needs_manual
@pytest.mark.parametrize(
    ("section_id", "title"),
    [
        ("1A.04A", "Format of the TMUTCD"),
        ("2B.43A", "DO NOT CROSS DOUBLE WHITE LINE Sign (R4-3bT)"),
        ("2G.01", "Scope"),
        (
            "2H.11",
            "Reference Location Signs (D10-1 through D10-3) and Intermediate Reference "
            "Location Signs (D10-1a through D10-3a)",
        ),
        ("2G.21", "Regulatory Signs and Plaques for Part-Time Travel on a Shoulder"),
        ("1B.02", "Texas Adoption and Conformance"),
        ("2J.11", "Signs at Intersections DELETED"),
    ],
)
def test_unusual_sections(by_id, section_id, title):
    assert by_id[section_id].title == title


@pytest.mark.needs_manual
@pytest.mark.parametrize(
    ("section_id", "start_page"),
    [
        ("2A.05", 90),  # the bookmark points at page index 0
        ("2J.05", 598),  # likewise
        ("2C.19", 235),  # the bookmark points a page late
        ("2G.21", 544),  # no bookmark
    ],
)
def test_misplaced_bookmarks_follow_the_heading(by_id, section_id, start_page):
    assert by_id[section_id].start_page == start_page


@pytest.mark.needs_manual
def test_sorted_by_page_then_heading(manual_pdf, sections):
    starts = [s.start_page for s in sections]
    assert starts == sorted(starts)
    shared: dict[int, list[str]] = {}
    for s in sections:
        shared.setdefault(s.start_page, []).append(s.id)
    for index, ids in shared.items():
        if len(ids) > 1:
            page = load_page(manual_pdf, index)
            ys = [locate_heading(page, i) for i in ids]
            assert None not in ys and ys == sorted(ys), (index, ids, ys)


@pytest.mark.needs_manual
def test_page_ranges_chain(manual_pdf, sections):
    for s, after in zip(sections, sections[1:], strict=False):
        assert s.end_page == after.start_page
    assert sections[-1].end_page == len(manual_pdf) - 1
    assert all(s.start_page <= s.end_page for s in sections)


@pytest.mark.needs_manual
def test_chapter_and_part_match_the_id(sections):
    for s in sections:
        assert (s.chapter, s.part) == (s.id[:2], int(s.id[0]))
        assert s.chapter_title and s.part_title


@pytest.mark.needs_manual
def test_titles_are_clean(sections):
    for s in sections:
        assert s.title and s.title == " ".join(s.title.split())
        assert not s.title.startswith(("Section", s.id))


@pytest.mark.needs_manual
def test_references_are_not_headings(manual_pdf):
    # Index 813 opens a paragraph line with "Section 4F.08 and Figures ..."; index 208 has a table
    # note "Section 2C.03.".
    assert locate_heading(load_page(manual_pdf, 813), "4F.08") is None
    assert locate_heading(load_page(manual_pdf, 208), "2C.03") is None
    assert locate_heading(load_page(manual_pdf, 815), "4F.08") is not None


@pytest.mark.needs_manual
def test_struck_section_titles_are_deleted(by_id):
    for section_id in ("2B.22", "2B.23"):
        s = by_id[section_id]
        assert s.deleted, section_id
    assert by_id["2B.23"].title.startswith("Night Speed Limit Plaque (R2-3P)")
    # Underlined, not struck.
    assert not by_id["2B.24"].deleted
    # A struck heading with a struck figure caption just under it.
    assert by_id["2B.73"].deleted
    assert not by_id["2B.04"].deleted


@pytest.mark.needs_manual
def test_deleted_sections_match_their_deleted_titles(sections):
    # Every deleted Section's bookmark title ends with the "DELETED" marker, and only those.
    marked = {s.id for s in sections if s.title.endswith("DELETED")}
    assert {s.id for s in sections if s.deleted} == marked
    assert len(marked) == 21
