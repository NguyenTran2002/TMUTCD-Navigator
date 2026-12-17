"""Section structure from the bookmarks and printed headings: page ranges,
heading lookup, counts."""

import re
from collections import Counter

import pytest

from tmutcd_navigator.parser import pages, structure

SECTION_RE = re.compile(r"^Section \d[A-Z]\.\d{2}(?:[A-Z](?![a-z]))?(?![0-9])")


@pytest.fixture(scope="module")
def page_cache():
    return {}


@pytest.fixture(scope="module")
def sections(manual_pdf, page_cache):
    return structure.load_sections(manual_pdf, page_cache=page_cache)


@pytest.fixture(scope="module")
def load_page(manual_pdf):
    cache: dict[int, pages.Page] = {}

    def _load(index: int) -> pages.Page:
        if index not in cache:
            cache[index] = pages.load_page(manual_pdf, index)
        return cache[index]

    return _load


@pytest.mark.needs_manual
def test_stop_sign_section(sections):
    section = next(s for s in sections if s.id == "2B.04")
    assert section.title == "STOP Sign (R1-1) and ALL-WAY Plaque (R1-3P)"
    assert section.chapter == "2B"
    assert section.part == 2
    assert section.start_page == 128
    assert section.end_page >= section.start_page


@pytest.mark.needs_manual
def test_6p_section_present(sections):
    section = next(s for s in sections if s.id == "6P.01")
    assert section.chapter == "6P"
    assert section.part == 6
    assert section.title == "Typical Applications"


@pytest.mark.needs_manual
def test_section_ids_unique(sections):
    ids = [s.id for s in sections]
    assert len(ids) == len(set(ids))


@pytest.mark.needs_manual
def test_section_count_matches_bookmark_titles(manual_pdf, sections):
    toc = manual_pdf.get_toc()
    bookmarked = sum(1 for _level, title, _page in toc if SECTION_RE.match(title))
    by_source = Counter(s.source for s in sections)
    assert by_source["bookmark"] == bookmarked
    # Seven sections have no bookmark; they are minted from the printed
    # heading (2G.01-2G.06 and 2G.21).
    assert by_source["heading"] == 7
    assert len(sections) == bookmarked + 7


@pytest.mark.needs_manual
def test_unbookmarked_sections_minted_from_the_printed_heading(sections):
    by_id = {s.id: s for s in sections}
    for sid in ("2G.01", "2G.02", "2G.03", "2G.04", "2G.05", "2G.06", "2G.21"):
        assert by_id[sid].source == "heading"
    assert by_id["2G.01"].title == "Scope"
    assert by_id["2G.21"].title.startswith("Regulatory Signs and Plaques for Part-Time Travel")
    # 2G.06's heading line holds only the id; the title continues on the
    # next line at the same y.
    assert by_id["2G.06"].title.startswith("Preferential Lane Advance Signs")
    assert by_id["2G.01"].start_page == 499
    assert by_id["2G.21"].start_page == 544
    # Chapter and part come from the bookmarked sections of the same chapter.
    assert by_id["2G.01"].chapter == "2G"
    assert by_id["2G.01"].chapter_title == by_id["2G.07"].chapter_title
    assert by_id["2G.21"].part == 2
    assert by_id["2G.21"].part_title == "Signs"


@pytest.mark.needs_manual
def test_every_printed_body_heading_is_a_section(manual_pdf, sections, page_cache):
    # Whole-manual: on body pages (from the first to the last bookmarked
    # section's heading page, which leaves the table of contents and the
    # appendices out) every printed Section heading is a Section.
    ids = {s.id for s in sections}
    starts = [s.start_page for s in sections if s.source == "bookmark"]
    hits = structure.printed_headings(manual_pdf, min(starts), max(starts), page_cache=page_cache)
    assert hits
    for _index, _y, sid in hits:
        assert sid in ids, sid


@pytest.mark.needs_manual
def test_sections_sorted_by_page_and_heading(sections, load_page):
    starts = [s.start_page for s in sections]
    assert starts == sorted(starts)
    by_page: dict[int, list[structure.Section]] = {}
    for section in sections:
        by_page.setdefault(section.start_page, []).append(section)
    for group in by_page.values():
        if len(group) < 2:
            continue
        page = load_page(group[0].start_page)
        keys = [structure.locate_heading(page, s.id) for s in group]
        keys = [y if y is not None else float("inf") for y in keys]
        assert keys == sorted(keys)


@pytest.mark.needs_manual
def test_every_heading_found_on_its_start_page(sections, load_page):
    for section in sections:
        assert structure.locate_heading(load_page(section.start_page), section.id) is not None


def _page_with_lines(*texts: str) -> pages.Page:
    lines = [
        pages.Line(spans=[], bbox=(0.0, float(y), 300.0, float(y) + 12.0), text=text)
        for y, text in enumerate(texts, start=100)
    ]
    return pages.Page(
        index=0, label="1", width=612.0, height=792.0, lines=lines, removed=[], revision_bars=[]
    )


def test_locate_heading_ignores_non_matching_lines():
    page = _page_with_lines(
        "Sect. 2B.04",
        "Section 2B.040 Something Else",
        "As required by Section 2B.04, signs shall be...",
    )
    assert structure.locate_heading(page, "2B.04") is None


def test_locate_heading_returns_line_y():
    page = _page_with_lines("Some text", "Section 2B.04\tSTOP Sign (R1-1)", "More text")
    assert structure.locate_heading(page, "2B.04") == 101.0


@pytest.mark.needs_manual
def test_bookmarks_without_space_after_the_id(sections):
    # "Section 2H.11Reference Location Signs…" has no separator in its bookmark.
    by_id = {s.id: s for s in sections}
    assert by_id["2H.11"].title.startswith("Reference Location Signs")
    assert by_id["2H.12"].title.startswith("Enhanced Reference Location Signs")
    assert "2H.11R" not in by_id


@pytest.mark.needs_manual
def test_deleted_section_flags(sections):
    # The deleted headings (2B.22, 2B.23) are struck; 2B.24 is only underlined
    # and stays live. The bookmark title is kept as-is either way.
    by_id = {s.id: s for s in sections}
    assert by_id["2B.22"].deleted is True
    assert by_id["2B.23"].deleted is True
    assert by_id["2B.24"].deleted is False
    assert by_id["2B.04"].deleted is False
    assert "Vehicle Speed Limit Plaques" in by_id["2B.22"].title
    assert "Night Speed Limit Plaque" in by_id["2B.23"].title
    assert by_id["2B.24"].title.startswith("Minimum Speed Limit Plaque")


@pytest.mark.needs_manual
def test_wrapped_struck_titles_are_deleted(sections):
    # The struck title is set as a continuation run at the same y after the
    # id-only heading line (PyMuPDF's next line); the check must look there.
    by_id = {s.id: s for s in sections}
    for sid in ("2I.04", "2I.06", "2I.07", "2J.10", "2J.11"):
        assert by_id[sid].deleted is True, sid
    # The same layout with a live title is not deleted.
    assert by_id["2I.08"].deleted is False
