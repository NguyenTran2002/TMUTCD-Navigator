"""Section structure of the manual: every Section's chapter, part and page range."""

import re
from dataclasses import dataclass

import pymupdf

from tmutcd_navigator.parser.pages import Line, Page, _is_blue, load_page, normalize_text


@dataclass
class Section:
    """One numbered section (e.g. 2B.04) with the chapter and part it sits in."""

    id: str
    title: str
    chapter: str
    chapter_title: str
    part: int
    part_title: str
    start_page: int  # 0-based index of the page carrying the "Section <id>" heading
    end_page: int  # 0-based, inclusive; the next section's start page
    deleted: bool = False  # the printed heading title is struck through
    source: str = "bookmark"  # or "heading": minted from the printed heading, no bookmark


# A bookmark title names a section when it starts with "Section <id>". The id may
# carry a letter suffix (Texas insertions such as 2B.43A); the word boundary
# after it keeps "Section 2B.040" and run-together titles ("Section 2H.11...")
# from matching.
# A letter suffix (2B.43A) counts only when no lower-case letter follows it: two bookmarks lack the
# space after the id ("Section 2H.11Reference Location Signs"), and "R" there starts the title.
SECTION_RE = re.compile(r"^Section (\d[A-Z]\.\d{2}(?:[A-Z](?![a-z]))?)(?![0-9])")
_PART_RE = re.compile(r"^Part (\d+)\s*(.*)$")
_CHAPTER_RE = re.compile(r"^CHAPTER (\d[A-Z])\.\s*(.*)$")

# A few bookmarks are misplaced (2A.05, 2J.05 and 2J.06 point at the cover, and
# 2C.19 to 2C.38 point one page past their heading). How far to search.
_SEARCH_WINDOW = 25

# Measured on the pinned manual (index 128 = PDF page 129, 131 = 132, and the
# 4L pages 866-869; left- and right-hand pages agree):
#   Section headings: "Section N X.NN ..." at x0 = 54.00 in 11.0-12.1 pt bold
#   (the Texas letter-suffix sections, e.g. "Section 1A.04A", use 11.0 pt
#   Verdana-Bold; no body line ever starts at x0 < 58), while body text is
#   10.5-11.1 pt. One definition, shared with the paragraph walker, so every
#   heading the structure scan finds is a line the walker stops at.
HEADING_X0_MAX = 58.0
HEADING_MIN_SIZE = 10.5


def section_heading_id(line: Line) -> str | None:
    """The Section id when ``line`` is a printed "Section <id> ..." heading line.

    The heading sits in the margin column (x0 < 58), its first span is set at
    or above the body size, and the line starts with the Section pattern. A
    wrapped body line never satisfies the x0 test, so no text regex alone is
    used.
    """
    if line.bbox[0] >= HEADING_X0_MAX or not line.spans:
        return None
    if line.spans[0].size < HEADING_MIN_SIZE:
        return None
    m = SECTION_RE.match(line.text)
    return m.group(1) if m else None


def _clean(text: str) -> str:
    """Normalize ligatures and collapse all whitespace runs to single spaces."""
    return " ".join(normalize_text(text).split())


def _is_heading_line(line: Line, section_id: str) -> bool:
    text = normalize_text(line.text)
    prefix = f"Section {section_id}"
    return text.startswith(prefix) and len(text) > len(prefix) and text[len(prefix)] in " \t"


def _heading_continuation(lines: list[Line], li: int) -> Line | None:
    """The next line object when it is a continuation of the same visual line.

    PyMuPDF reads a heading whose title is set as a separate run (the id-only
    "Section 2G.06 " and the deleted 2I.04, whose struck title sits beside
    the id) as two lines with the same y; the continuation is the next line
    a hair's width lower in y and to the right in x.
    """
    if li + 1 >= len(lines):
        return None
    nxt = lines[li + 1]
    if abs(nxt.bbox[1] - lines[li].bbox[1]) <= 1.0 and nxt.bbox[0] > lines[li].bbox[0]:
        return nxt
    return None


def locate_heading(page: Page, section_id: str) -> float | None:
    """Y of the "Section <id> ..." heading line on the page, or None."""
    for line in page.lines:
        if _is_heading_line(line, section_id):
            return line.bbox[1]
    return None


def _heading_title(page: Page, section_id: str) -> str:
    """The printed title of a section heading: the heading line's text after
    the "Section <id>" prefix, continued on the next line when the heading
    line carries only the id (2G.06 sets the title as a continuation run at
    the same y)."""
    for li, line in enumerate(page.lines):
        if not _is_heading_line(line, section_id):
            continue
        m = SECTION_RE.match(line.text)
        title = _clean(line.text[m.end() :]) if m else ""
        if title:
            return title
        nxt = _heading_continuation(page.lines, li)
        return _clean(nxt.text) if nxt else ""
    return ""


def heading_is_deleted(page: Page, section_id: str) -> bool:
    """True when the printed title of a section heading is struck through.

    A deleted section (2B.22, 2B.23) has its whole title crossed out, with a
    blue "DELETED" marker beside it; the title in the bookmarks is kept as-is.
    The blue marker is not part of the title, so it is excluded from the
    check. Only the first heading line is looked at: an unwrapped live heading
    (the underlined 2B.24) keeps its title on that line, and a wrapped deleted
    heading (2B.69) has its whole first-line title struck as well. When the
    heading line carries only the id (the deleted 2I.04, 2I.06, 2I.07, 2J.10
    and 2J.11), the struck title is a continuation run at the same y, read as
    the next line; the check then counts that line.
    """
    for li, line in enumerate(page.lines):
        if not _is_heading_line(line, section_id):
            continue
        prefix = f"Section {section_id}"
        i = len(prefix)
        while i < len(line.text) and line.text[i] in " \t":
            i += 1
        targets: list[tuple[Line, int]] = [(line, i)]
        if i >= len(line.text):  # id-only heading line: the title is on the continuation
            nxt = _heading_continuation(page.lines, li)
            if nxt is not None:
                targets.append((nxt, 0))
        struck = live = 0
        for tline, off in targets:
            pos = 0
            for sp in tline.spans:
                marker = (not sp.struck) and _is_blue(sp.color) and sp.text.strip() == "DELETED"
                for ch in sp.text:
                    if pos >= off and not ch.isspace() and not marker:
                        if sp.struck:
                            struck += 1
                        else:
                            live += 1
                    pos += 1
        return struck > 0 and live == 0
    return False


def _start_page(page, section_id, bookmark, prev_start, next_bookmark, last_page):
    """Locate the heading for a section whose bookmark page may be misplaced.

    Returns (start page, heading y). The heading sits on the bookmark's page for
    almost every section; otherwise it is searched forward first, then back
    towards the previous section's page. A bookmark before the previous
    section's page (the cover-page bookmarks) is searched from that page, since
    the heading must come after the previous section's.
    """
    y = locate_heading(page(bookmark), section_id)
    if y is not None:
        return bookmark, y
    if prev_start is None:
        # The first section has no previous page to fall back to; never search
        # backwards into the front matter, where the printed table of contents
        # lists every section heading as well.
        candidates = range(bookmark + 1, min(last_page, bookmark + _SEARCH_WINDOW) + 1)
    elif bookmark < prev_start:
        upper = prev_start + _SEARCH_WINDOW
        if next_bookmark > prev_start:
            upper = min(upper, next_bookmark)
        candidates = range(prev_start, min(last_page, upper) + 1)
    else:
        forward_stop = min(last_page, bookmark + _SEARCH_WINDOW)
        if next_bookmark > bookmark:
            forward_stop = min(forward_stop, next_bookmark)
        candidates = list(range(bookmark + 1, forward_stop + 1))
        candidates += list(range(max(prev_start, bookmark - _SEARCH_WINDOW), bookmark))
    for index in candidates:
        y = locate_heading(page(index), section_id)
        if y is not None:
            return index, y
    fallback = bookmark if prev_start is None or bookmark >= prev_start else prev_start
    return fallback, None


def printed_headings(
    doc: pymupdf.Document,
    lo: int,
    hi: int,
    page_cache: dict[int, Page] | None = None,
) -> list[tuple[int, float, str]]:
    """(page index, y, section id) of every printed Section heading on pages
    lo..hi (0-based, inclusive), in reading order.

    The caller passes the body range (see :func:`load_sections`), which leaves
    the printed table of contents (front matter) and the Known Errors appendix
    (back matter) out: both list section headings that are not sections.
    """
    loaded: dict[int, Page] = dict(page_cache) if page_cache else {}
    out: list[tuple[int, float, str]] = []
    for index in range(lo, hi + 1):
        if index not in loaded:
            loaded[index] = load_page(doc, index)
        for line in loaded[index].lines:
            sid = section_heading_id(line)
            if sid is not None:
                out.append((index, line.bbox[1], sid))
    if page_cache is not None:
        page_cache.update(loaded)
    return out


def load_sections(
    doc: pymupdf.Document, page_cache: dict[int, Page] | None = None
) -> list[Section]:
    """All sections in document order, with their page ranges.

    Chapter and part come from the nearest preceding level-2 and level-1
    bookmarks. Each section's start page is the page carrying its heading; the
    end page is the next section's start page (inclusive). Sections without a
    bookmark (the seven 2G sections 2G.01-2G.06 and 2G.21) are minted from
    their printed heading, which carries their title; their chapter, part and
    part title come from the bookmarked sections of the same chapter. All
    sections are then sorted by (start page, heading y) and every end page is
    the next section's start page. ``page_cache``, when given, is filled with
    and read from so this walk and the extraction share loaded pages.
    """
    last_page = doc.page_count - 1

    # (id, title, bookmark page, part, part title, chapter, chapter title)
    parts: list[tuple[str, str, int, int, str, str, str]] = []
    seen: set[str] = set()
    part: int | None = None
    part_title = chapter = chapter_title = ""
    for level, title, page in doc.get_toc():
        if level == 1:
            m = _PART_RE.match(title)
            part, part_title = (int(m.group(1)), _clean(m.group(2))) if m else (None, _clean(title))
        elif level == 2:
            m = _CHAPTER_RE.match(title)
            chapter, chapter_title = (m.group(1), _clean(m.group(2))) if m else ("", "")
        else:
            m = SECTION_RE.match(title)
            if m is None or m.group(1) in seen:  # a duplicate bookmark keeps the first
                continue
            seen.add(m.group(1))
            chapter = chapter or m.group(1)[:2]
            part = part if part is not None else int(m.group(1)[0])
            parts.append(
                (
                    m.group(1),
                    _clean(title[m.end() :]),
                    max(0, min(page - 1, last_page)),
                    part,
                    part_title,
                    chapter,
                    chapter_title,
                )
            )

    loaded: dict[int, Page] = dict(page_cache) if page_cache else {}

    def page(index: int) -> Page:
        if index not in loaded:
            loaded[index] = load_page(doc, index)
        return loaded[index]

    starts: list[int] = []
    ys: list[float | None] = []
    prev_start: int | None = None
    for i, (section_id, _title, bookmark, *_rest) in enumerate(parts):
        next_bookmark = parts[i + 1][2] if i + 1 < len(parts) else last_page
        start, y = _start_page(page, section_id, bookmark, prev_start, next_bookmark, last_page)
        starts.append(start)
        ys.append(y)
        prev_start = start

    # Printed Section headings with no bookmark mint a section of their own.
    # The scan covers the body only: from the first bookmarked section's
    # heading page to the last one's. The printed table of contents (front
    # matter) and the Known Errors appendix (back matter) list section
    # headings as well, and neither may mint a section.
    minted: list[tuple[int, float, str, str]] = []  # (start, y, id, title)
    if parts:
        known = {p[0] for p in parts}
        for index, y, section_id in printed_headings(doc, min(starts), max(starts), loaded):
            if section_id in known:
                continue
            known.add(section_id)
            minted.append((index, y, section_id, _heading_title(page(index), section_id)))

    # Chapter and part context of the bookmarked sections, by chapter, for
    # the minted ones.
    by_chapter: dict[str, tuple[str, int, str]] = {}
    for section_id, _title, _bookmark, part_n, part_t, chapter_c, chapter_tc in parts:
        by_chapter.setdefault(chapter_c or section_id[:2], (chapter_tc, part_n, part_t))

    all_ids = [p[0] for p in parts] + [m[2] for m in minted]
    all_titles = [p[1] for p in parts] + [m[3] for m in minted]
    all_starts = starts + [m[0] for m in minted]
    all_ys: list[float | None] = ys + [m[1] for m in minted]

    # Document order and (page, heading y) order agree once the start pages are
    # corrected; the sort is the tie-breaker that keeps them that way.
    order = sorted(
        range(len(all_ids)),
        key=lambda i: (all_starts[i], all_ys[i] if all_ys[i] is not None else float("inf"), i),
    )
    sections: list[Section] = []
    for rank, i in enumerate(order):
        section_id = all_ids[i]
        end = all_starts[order[rank + 1]] if rank + 1 < len(order) else last_page
        if i < len(parts):
            _id, _title, _bookmark, part_n, part_t, chapter_c, chapter_tc = parts[i]
        else:
            chapter_c = section_id[:2]
            chapter_tc, part_n, part_t = by_chapter.get(chapter_c, ("", int(section_id[0]), ""))
        sections.append(
            Section(
                id=section_id,
                title=all_titles[i],
                chapter=chapter_c,
                chapter_title=chapter_tc,
                part=part_n,
                part_title=part_t,
                start_page=all_starts[i],
                end_page=max(all_starts[i], end),
                deleted=heading_is_deleted(page(all_starts[i]), section_id),
                source="bookmark" if i < len(parts) else "heading",
            )
        )
    if page_cache is not None:
        page_cache.update(loaded)
    return sections
