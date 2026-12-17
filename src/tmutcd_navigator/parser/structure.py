"""Section structure of the manual: every Section's chapter, part and page range."""

import re
from dataclasses import dataclass

import pymupdf

from tmutcd_navigator.parser.pages import Page, _is_blue, load_page, normalize_text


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


def _clean(text: str) -> str:
    """Normalize ligatures and collapse all whitespace runs to single spaces."""
    return " ".join(normalize_text(text).split())


def locate_heading(page: Page, section_id: str) -> float | None:
    """Y of the "Section <id> ..." heading line on the page, or None."""
    prefix = f"Section {section_id}"
    for line in page.lines:
        text = normalize_text(line.text)
        if text.startswith(prefix) and len(text) > len(prefix) and text[len(prefix)] in " \t":
            return line.bbox[1]
    return None


def heading_is_deleted(page: Page, section_id: str) -> bool:
    """True when the printed title of a section heading is struck through.

    A deleted section (2B.22, 2B.23) has its whole title crossed out, with a
    blue "DELETED" marker beside it; the title in the bookmarks is kept as-is.
    The blue marker is not part of the title, so it is excluded from the
    check. Only the first heading line is looked at: an unwrapped live heading
    (the underlined 2B.24) keeps its title on that line, and a wrapped deleted
    heading (2B.69) has its whole first-line title struck as well.
    """
    prefix = f"Section {section_id}"
    for line in page.lines:
        text = normalize_text(line.text)
        if not (text.startswith(prefix) and len(text) > len(prefix) and text[len(prefix)] in " \t"):
            continue
        i = len(prefix)
        while i < len(line.text) and line.text[i] in " \t":
            i += 1
        pos = 0
        struck = live = 0
        for sp in line.spans:
            marker = (not sp.struck) and _is_blue(sp.color) and sp.text.strip() == "DELETED"
            for ch in sp.text:
                if pos >= i and not ch.isspace() and not marker:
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


def load_sections(
    doc: pymupdf.Document, page_cache: dict[int, Page] | None = None
) -> list[Section]:
    """All sections in document order, with their page ranges.

    Chapter and part come from the nearest preceding level-2 and level-1
    bookmarks. Each section's start page is the page carrying its heading; the
    end page is the next section's start page (inclusive). ``page_cache``,
    when given, is filled with and read from so this walk and the extraction
    share loaded pages.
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

    # Document order and (page, heading y) order agree once the start pages are
    # corrected; the sort is the tie-breaker that keeps them that way.
    order = sorted(
        range(len(parts)),
        key=lambda i: (starts[i], ys[i] if ys[i] is not None else float("inf"), i),
    )
    sections: list[Section] = []
    for rank, i in enumerate(order):
        section_id, title, _bookmark, part, part_title, chapter, chapter_title = parts[i]
        end = starts[order[rank + 1]] if rank + 1 < len(order) else last_page
        sections.append(
            Section(
                id=section_id,
                title=title,
                chapter=chapter,
                chapter_title=chapter_title,
                part=part,
                part_title=part_title,
                start_page=starts[i],
                end_page=max(starts[i], end),
                deleted=heading_is_deleted(page(starts[i]), section_id),
            )
        )
    if page_cache is not None:
        page_cache.update(loaded)
    return sections
