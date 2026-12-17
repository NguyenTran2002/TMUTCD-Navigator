"""Section structure: every Section with its Chapter, Part and page range, from the PDF bookmarks.

The bookmarks are the index, the printed headings are the authority: a bookmark only says roughly
where a Section is, and its start page is the page that holds the Section's heading. A Section
whose heading is printed but has no bookmark is still a Section.
"""

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

import pymupdf

from tmutcd_navigator.parser.pages import Line, Page, load_page, normalize_text

# A Section id: chapter "2B", number "04", and an optional Texas suffix ("2B.43A"). The suffix is a
# capital not followed by a lowercase letter, so the bookmark "Section 2H.11Reference Location
# Signs" (no space before the title) reads as 2H.11.
_ID = r"\d[A-Z]\.\d{2}(?:[A-Z](?![a-z]))?(?!\d)"

# Section bookmarks: almost all are "Section 2B.04<tab>Title"; six in Chapter 2G lack "Section".
_SECTION_BOOKMARK = re.compile(rf"(?:Section\s*)?(?P<id>{_ID})(?P<title>.*)", re.DOTALL)
_PART_BOOKMARK = re.compile(r"Part\s+(?P<number>\d+)\b(?P<title>.*)", re.DOTALL)
_CHAPTER_BOOKMARK = re.compile(r"CHAPTER\s+(?P<code>\d[A-Z])\.(?P<title>.*)", re.DOTALL)

# Line starts in the plain page text that may be a Section heading, used to find candidate pages.
_HEADING_CANDIDATE = re.compile(r"^[ \t]*Section[ \t\u00a0]+(\d[A-Z]\.\d{2})([A-Z]?)", re.MULTILINE)

# Section headings are bold and start at the left edge of the body column (x 52.3-55.7); a
# paragraph that opens with a reference such as "Section 2G.19 for the ..." starts at x >= 63.4,
# and table notes such as "Section 2C.03." at x 60.
HEADING_MAX_X = 58.0

_WHITESPACE = re.compile(r"\s+")
# A figure or table caption set just under a heading, in the same bold type as a wrapped title.
_CAPTION = re.compile(r"\s*(?:Figure|Table) \d[A-Z]-\d+")


@dataclass
class Section:
    """One Section of the manual and the pages it spans."""

    id: str  # "2B.04"
    title: str
    chapter: str  # "2B"
    chapter_title: str
    part: int
    part_title: str
    start_page: int  # 0-based index of the page that holds the heading
    end_page: int  # 0-based, inclusive: the next Section's start page, or the last page
    deleted: bool = False  # the printed title is struck through (Texas deleted the Section)


@dataclass
class _Chapter:
    code: str
    title: str
    part: int
    part_title: str


@dataclass
class _Bookmark:
    id: str
    title: str
    page: int  # 0-based, as the bookmark gives it


def load_sections(doc: pymupdf.Document) -> list[Section]:
    """Every Section in document order, located by the heading on its start page."""
    chapters, bookmarks, (body_start, body_end) = _read_bookmarks(doc)
    candidates = _candidate_pages(doc, body_start, body_end)
    pages: dict[int, Page] = {}

    def heading_y(index: int, section_id: str) -> float | None:
        if not body_start <= index < body_end:
            return None
        if index not in pages:
            pages[index] = load_page(doc, index)
        return locate_heading(pages[index], section_id)

    found: list[tuple[int, float, str, str]] = []  # (start page, heading y, id, title)
    lower = body_start
    for mark in bookmarks:
        start, y = _resolve(mark, lower, candidates.get(mark.id, []), heading_y)
        found.append((start, y, mark.id, mark.title))
        lower = start

    # Headings printed without a bookmark.
    known = {mark.id for mark in bookmarks}
    for section_id, indexes in candidates.items():
        if section_id in known or section_id[:2] not in chapters:
            continue
        for index in indexes:
            y = heading_y(index, section_id)
            if y is not None:
                title = _heading_title(pages[index], section_id)
                found.append((index, y, section_id, title))
                break

    found.sort(key=lambda f: (f[0], f[1]))
    last_page = len(doc) - 1
    sections: list[Section] = []
    for n, (start, _, section_id, title) in enumerate(found):
        chapter = chapters[section_id[:2]]
        end = found[n + 1][0] if n + 1 < len(found) else last_page
        sections.append(
            Section(
                id=section_id,
                title=title,
                chapter=chapter.code,
                chapter_title=chapter.title,
                part=chapter.part,
                part_title=chapter.part_title,
                start_page=start,
                end_page=max(end, start),
                deleted=_title_struck(pages[start], section_id),
            )
        )
    return sections


def locate_heading(page: Page, section_id: str) -> float | None:
    """The top y of the "Section <id>" heading line on `page`, or None if it is not there."""
    n = _heading_line(page, section_id)
    return None if n is None else page.lines[n].bbox[1]


def _heading_line(page: Page, section_id: str) -> int | None:
    """Index in `page.lines` of the bold, left-aligned line that starts "Section <id>"."""
    pattern = re.compile(rf"Section {re.escape(section_id)}(?=[ \t]|$)")
    for n, line in enumerate(page.lines):
        if line.bbox[0] > HEADING_MAX_X or not pattern.match(normalize_text(line.text).lstrip()):
            continue
        first = next((s for s in line.spans if s.text.strip()), None)
        if first is not None and first.bold:
            return n
    return None


def _clean(text: str) -> str:
    """Normalize a title and collapse its whitespace."""
    return _WHITESPACE.sub(" ", normalize_text(text)).strip()


def _read_bookmarks(
    doc: pymupdf.Document,
) -> tuple[dict[str, _Chapter], list[_Bookmark], tuple[int, int]]:
    """Chapters by code, Section bookmarks in order (first of any duplicate id), and the body pages.

    The body runs from the first Part to the first top-level bookmark after the Parts (Appendix A),
    so neither the table of contents nor Appendix B (which quotes Section headings) is searched.
    """
    chapters: dict[str, _Chapter] = {}
    bookmarks: list[_Bookmark] = []
    seen: set[str] = set()
    part, part_title = 0, ""
    body_start: int | None = None
    body_end = len(doc)
    for level, title, page in doc.get_toc(simple=True):
        if level == 1:
            match = _PART_BOOKMARK.match(title)
            if match:
                part, part_title = int(match["number"]), _clean(match["title"])
                if body_start is None:
                    body_start = page - 1
            else:
                part, part_title = 0, _clean(title)
                if body_start is not None and body_end == len(doc):
                    body_end = page - 1
        elif level == 2:
            match = _CHAPTER_BOOKMARK.match(title)
            if match:
                code = match["code"]
                # A chapter outside a numbered Part takes its number from the chapter code.
                number = part or int(code[0])
                chapters[code] = _Chapter(
                    code, _clean(match["title"]), number, part_title if part else ""
                )
        else:
            match = _SECTION_BOOKMARK.fullmatch(title)
            if match and match["id"] not in seen:
                seen.add(match["id"])
                bookmarks.append(_Bookmark(match["id"], _clean(match["title"]), page - 1))
    if body_start is None:
        raise ValueError("no Part bookmark: cannot tell where the body of the manual starts")
    return chapters, bookmarks, (body_start, body_end)


def _candidate_pages(doc: pymupdf.Document, start: int, end: int) -> dict[str, list[int]]:
    """Pages where a line starts with "Section <id>", by id, from the plain text (fast filter)."""
    pages: dict[str, list[int]] = defaultdict(list)
    for index in range(start, end):
        ids: set[str] = set()
        for base, suffix in _HEADING_CANDIDATE.findall(doc[index].get_text("text")):
            ids.add(base)
            if suffix:
                ids.add(base + suffix)
        for section_id in ids:
            pages[section_id].append(index)
    return pages


def _resolve(
    mark: _Bookmark,
    lower: int,
    candidates: list[int],
    heading_y: Callable[[int, str], float | None],
) -> tuple[int, float]:
    """The page and y of a bookmarked Section's heading, never before the previous Section's page.

    Try the bookmark's page and the page after it, then every other page whose text has a line
    starting with the heading, nearest first. A bookmark that points before the previous Section
    is searched from the previous Section's page.
    """
    target = max(mark.page, lower)
    tried: list[int] = []
    for index in [target, target + 1, *sorted(candidates, key=lambda p: (abs(p - target), p))]:
        if index < lower or index in tried:
            continue
        tried.append(index)
        y = heading_y(index, mark.id)
        if y is not None:
            return index, y
    raise ValueError(f"no heading for Section {mark.id} (bookmark page index {mark.page})")


def _heading_title(page: Page, section_id: str) -> str:
    """The title printed after "Section <id>", with lines on the same row or wrapped under it."""
    head, *rest = _heading_lines(page, section_id)
    parts = [normalize_text(head.text).lstrip()[len("Section ") + len(section_id) :]]
    parts.extend(normalize_text(line.text) for line in rest)
    return _clean(" ".join(parts))


def _title_struck(page: Page, section_id: str) -> bool:
    """Whether the heading's title is struck through, leaving at most a "DELETED" marker."""
    lines = _heading_lines(page, section_id)
    if not any(s.struck and s.text.strip() for line in lines for s in line.spans):
        return False
    live = " ".join(normalize_text(line.live_text) for line in lines).strip()
    live = live.removeprefix(f"Section {section_id}").replace("DELETED", "")
    return not any(ch.isalnum() for ch in live)


def _heading_lines(page: Page, section_id: str) -> list[Line]:
    """The heading line of a Section and the lines on the same row or wrapped under it."""
    lines = page.lines
    first = _heading_line(page, section_id)
    assert first is not None
    head = lines[first]
    size = next(s.size for s in head.spans if s.text.strip())
    found = [head]
    bottom = head.bbox[3]
    for line in lines[first + 1 :]:
        same_row = abs(line.bbox[1] - head.bbox[1]) < 3.0
        span = next((s for s in line.spans if s.text.strip()), None)
        wrapped = (
            span is not None
            and span.bold
            and abs(span.size - size) < 0.5
            and line.bbox[0] > HEADING_MAX_X
            and line.bbox[1] - bottom < size * 0.6
        )
        if not (same_row or wrapped) or _CAPTION.match(normalize_text(line.text)):
            break
        found.append(line)
        bottom = max(bottom, line.bbox[3])
    return found
