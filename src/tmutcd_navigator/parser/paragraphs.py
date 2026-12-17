"""Numbered paragraphs: every body paragraph of the manual as a citable unit.

A paragraph starts at a two-digit number printed in its own column left of the text, found by its
position and font (never by its text alone: wrapped lines can start with a number). It runs until
the next paragraph number, Standard/Guidance/Option/Support heading, Section heading, figure or
table caption, "Notes for Figure" title, or Part/Chapter title, and continues across page breaks.
Only lines in the body text column at the body text size join it; any other line met on the way
(a sign label, a table cell) is left out and reported as unassigned.
"""

import difflib
import re
from dataclasses import dataclass, field

import pymupdf

from tmutcd_navigator.parser.accounting import PageLines, Piece
from tmutcd_navigator.parser.ids import paragraph_id
from tmutcd_navigator.parser.pages import (
    Line,
    Page,
    is_blue,
    is_struck,
    load_page,
    normalize_text,
)
from tmutcd_navigator.parser.sentences import find_refs, sentence_bounds
from tmutcd_navigator.parser.structure import Section, locate_heading
from tmutcd_navigator.parser.units import BBox, Flags, Region, Sentence, Unit

# Measured by printing every line with its x0, font and size on index 128 (PDF page 129, Sections
# 2B.04-2B.05), index 129 and the 4L.02 pages (index 866-869), then counting over the whole
# manual. Odd and even pages share one layout (no mirroring): numbers sit at x 54.0 on both.
#
# Paragraph numbers: a span of exactly two digits in ArialMT at 6.8-7.2 pt, the first span of its
# line, at x0 53-55 (6,589 in the manual, all at x0 <= 55.7).
NUMBER_X = (52.0, 57.0)
NUMBER_SIZE = (6.5, 7.5)
NUMBER_FONT = re.compile(r"^Arial(?!.*Bold)", re.IGNORECASE)
# Body text: continuation lines start at x 63.4, list markers at 76.5 / 93.0, list text at 94.5 /
# 117.0, deeper list levels at 135.0 and 153.0; the text after a number starts at x 74.7-76.4.
TEXT_X = (62.0, 160.0)
TEXT_MAX_X1 = 565.0
# Body text fonts; figure labels are set in Helvetica or Arial.
BODY_FONT = re.compile(r"TimesNewRoman|Verdana")
# PyMuPDF splits a few printed lines in two where the baseline shifts slightly: the second piece
# starts where the first ends (gap 0-0.2 pt). A list marker and its text stand ~9 pt apart; a
# printed space is ~2.75 pt wide at 11 pt.
SAME_ROW_MAX_GAP = 1.0
SPACE_MIN_GAP = 1.5
# A line indented at least this far starts an inner list item when it opens with a marker.
LIST_MIN_X = 70.0
# Body text is Times New Roman at 10.7-11.3 pt, Texas text Verdana at 9.8-10.1 pt (the size of a
# line is the size of its longest span); headings and captions are 11.6 pt or more.
BODY_SIZE = (9.5, 11.5)
# Standard/Guidance/Option/Support headings: alone on a line at x0 62-65 (4,336 in the manual).
PTYPE_X = (60.0, 66.0)
# Titles (Part, Chapter, subchapter, wrapped Section titles) are bold at 11.6 pt or more.
TITLE_MIN_SIZE = 11.5
# Two lines of one paragraph further apart than this (points, bottom to top) are separate runs.
MAX_LINE_GAP = 6.0
# A line counts as revised when a margin revision bar overlaps it by at least this much.
REVISION_MIN_OVERLAP = 3.0

_PTYPE = re.compile(r"(Standard|Guidance|Option|Support):")
_CAPTION = re.compile(r"(?:Table|Figure) \d[A-Z]-\d+[A-Z]?\.\s")
_NOTES_TITLE = re.compile(r"Notes for Figure \d[A-Z]-\d+")
_PART_OR_CHAPTER = re.compile(r"(?:PART|Part|CHAPTER) \d")
_CHAPTER_TITLE = re.compile(r"CHAPTER \d[A-Z]\.")
_NUMBER = re.compile(r"\s*(\d{2})\s*")
_LIST_MARKER = re.compile(r"(?:[A-Za-z]|\d{1,3}[A-Z]?)\.(?:\s|$)|\([a-z0-9]{1,3}\)(?:\s|$)")
# Characters at the end of a line that join the next line without a space.
_JOIN_TIGHT = "-\u2013\u2014/"
_TEXT_FLAGS = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES


@dataclass
class Unassigned:
    """A line on a body page that no paragraph took, and why."""

    page: int  # 1-based
    bbox: BBox
    text: str
    reason: str


@dataclass
class Extraction:
    """Paragraph units plus what the extraction left out or found suspicious."""

    units: list[Unit]
    unassigned: list[Unassigned]
    skipped_pages: list[int]  # 1-based pages of figure notes ("Notes for Figure ..."), done later
    empty_sections: list[str]  # Sections with a heading and no numbered paragraph
    duplicates: list[str]  # paragraph ids printed twice in one Section (only the first is kept)
    problems: list[str] = field(default_factory=list)
    joins: list[str] = field(default_factory=list)  # paragraphs continued past a figure
    lines: list[PageLines] = field(default_factory=list)  # what each line of each page became


def extract_paragraphs(doc: pymupdf.Document, sections: list[Section]) -> list[Unit]:
    """Every numbered paragraph of the manual, in document order."""
    return extract_paragraphs_report(doc, sections).units


def extract_paragraphs_report(
    doc: pymupdf.Document, sections: list[Section], pages: range | None = None
) -> Extraction:
    """Every numbered paragraph, with the unassigned lines and anything else worth checking.

    `pages` (0-based indexes) limits the walk to part of the body, for quick runs: it starts in
    the Section open at its first page, with no paragraph type, and only Sections that start
    inside it can be reported empty.
    """
    if not sections:
        return Extraction([], [], [], [], [])
    body = range(sections[0].start_page, _body_end(doc))
    walk = body
    walker = _Walker(doc, sections)
    if pages is not None:
        walk = range(max(body.start, pages.start), min(body.stop, pages.stop))
        before = [s for s in sections if s.start_page < walk.start]
        walker.section = before[-1] if before else None
        sections = [s for s in sections if s.start_page in walk]
    for index in walk:
        walker.page(index)
    walker.close()
    found = {u.section for u in walker.units}
    empty = [s.id for s in sections if s.id not in found]
    return Extraction(
        units=walker.units,
        unassigned=walker.unassigned,
        skipped_pages=sorted(walker.skipped),
        empty_sections=empty,
        duplicates=walker.duplicates,
        problems=walker.problems,
        joins=walker.joins,
        lines=walker.lines,
    )


def body_pages(doc: pymupdf.Document, sections: list[Section]) -> range:
    """0-based indexes of the pages `extract_paragraphs_report` walks: the Parts."""
    return range(sections[0].start_page if sections else 0, _body_end(doc))


def unparsed_lines(page: Page) -> PageLines:
    """The lines of a page outside the body: all `skipped`, the furniture set aside."""
    acc = _page_lines(page)
    acc.pieces.extend(Piece("skipped", ln.text, ln.text, ln.bbox) for ln in page.lines)
    return acc


def _page_lines(page: Page) -> PageLines:
    acc = PageLines(
        page=page.index + 1,
        label=page.label,
        width=page.width,
        height=page.height,
        lines=[ln.text for ln in page.lines],
        removed=[ln.text for ln in page.removed],
    )
    acc.pieces.extend(Piece("furniture", ln.text, ln.text, ln.bbox) for ln in page.removed)
    return acc


def _body_end(doc: pymupdf.Document) -> int:
    """0-based index of the first page after the Parts (the first appendix), or the page count."""
    seen_part = False
    for level, title, page in doc.get_toc(simple=True):
        if level != 1:
            continue
        if re.match(r"Part\s+\d", title):
            seen_part = True
        elif seen_part:
            return page - 1
    return len(doc)


def _is_hidden(color: int, alpha: int) -> bool:
    """White or fully transparent text, never shown to a reader."""
    r, g, b = (color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF
    return alpha == 0 or min(r, g, b) >= 0xF0


@dataclass
class _Char:
    row: int  # key into _Paragraph.rows
    x0: float
    x1: float
    blue: int | None  # the colour, when it is a Texas blue
    struck: bool = False  # printed with a line through it


@dataclass
class _Row:
    page: int  # 0-based
    bbox: BBox  # union of the paragraph's line boxes on this visual row
    run: int  # contiguous run of lines on the page
    revised: bool
    key: tuple[int, int]  # (page, visual row on the page)


@dataclass
class _Paragraph:
    section: Section
    number: int
    ptype: str | None
    chars: list[str] = field(default_factory=list)
    src: list[_Char | None] = field(default_factory=list)
    rows: list[_Row] = field(default_factory=list)
    breaks: list[int] = field(default_factory=list)  # offsets where an inner list item starts
    page_labels: dict[int, str] = field(default_factory=dict)
    last_x1: float = 0.0  # right edge of the last line appended
    pieces: list[Piece] = field(default_factory=list)  # the line pieces it claimed
    ends_soft_hyphen: bool = False  # last line's last visible character was U+00AD
    ends_spaced_hyphen: bool = False  # last line ended in a hyphen preceded by a space


class _Walker:
    """Walks the body pages in order, tracking Section, paragraph type and the open paragraph."""

    def __init__(self, doc: pymupdf.Document, sections: list[Section]):
        self.doc = doc
        self.by_page: dict[int, list[Section]] = {}
        for s in sections:
            self.by_page.setdefault(s.start_page, []).append(s)
        self.units: list[Unit] = []
        self.unassigned: list[Unassigned] = []
        self.skipped: set[int] = set()
        self.duplicates: list[str] = []
        self.problems: list[str] = []
        self.joins: list[str] = []
        self.seen_ids: set[str] = set()
        self.section: Section | None = None
        self.ptype: str | None = None
        self.notes = False
        self.para: _Paragraph | None = None
        # A caption or title met while a paragraph is open suspends it: a figure may sit beside the
        # text or between two parts of a paragraph.
        self.suspended = False
        self.new_run = True
        self.lines: list[PageLines] = []
        self.acc: PageLines | None = None

    # Page walk

    def page(self, index: int) -> None:
        page = load_page(self.doc, index)
        self.acc = _page_lines(page)
        self.lines.append(self.acc)
        chars = _line_chars(self.doc[index])
        headings: dict[int, Section] = {}
        for s in self.by_page.get(index, []):
            y = locate_heading(page, s.id)
            n = next((k for k, ln in enumerate(page.lines) if ln.bbox[1] == y), None)
            if n is None:
                self.problems.append(f"Section {s.id}: no heading on PDF page {index + 1}")
            else:
                headings[n] = s
        self.new_run = True
        row_top: float | None = None
        row_key = -1
        for n, line in enumerate(page.lines):
            centre = (line.bbox[1] + line.bbox[3]) / 2
            if row_top is None or centre - row_top > 3.0:
                row_top, row_key = centre, row_key + 1
            spans = chars.get(_key(line.bbox))
            if spans is None:
                self.problems.append(f"PDF page {index + 1}: no characters for {line.text!r}")
                spans = []
            self._line(page, line, spans, headings.get(n), row_key)

    def _line(
        self, page: Page, line: Line, chars: list, heading: Section | None, row_key: int
    ) -> None:
        spans = [s for s in line.spans if s.text.strip()]
        if not spans:
            self._piece(line, "unassigned")
            return
        text = normalize_text(line.text).strip()
        main = max(spans, key=lambda s: len(s.text.strip()))
        sans = not main.font.startswith("TimesNewRoman")

        if main.bold and _NOTES_TITLE.match(text):
            self._piece(line, "skipped")
            self._close()
            self.notes = True
            self.skipped.add(page.index + 1)
            return
        if heading is not None:
            self._piece(line, "section_heading")
            self._close()
            self.section, self.ptype, self.notes = heading, None, False
            return
        # The Chapter 4N title is set at body size: a bold "CHAPTER 4N." is a title at any size.
        is_title = main.bold and (
            (main.size >= TITLE_MIN_SIZE and not main.font.startswith("Helv"))
            or bool(_CHAPTER_TITLE.match(text))
        )
        if is_title or (main.bold and sans and _CAPTION.match(text + " ")):
            self._piece(line, "break")
            if is_title and _PART_OR_CHAPTER.match(text):
                self._close()
                self.section, self.ptype, self.notes = None, None, False
            elif self.para is not None:
                self.suspended = True
            return

        number = _paragraph_number(line)
        if self.notes:
            if number is None:
                self._piece(line, "skipped")
                self.skipped.add(page.index + 1)
                return
            self.notes = False

        if PTYPE_X[0] <= line.bbox[0] <= PTYPE_X[1] and _PTYPE.fullmatch(text):
            self._piece(line, "ptype_heading")
            self._close()
            self.ptype = text[:-1]
            return
        if number is not None:
            self._close()
            if self.section is None:
                self._unassigned(page, line, "paragraph number outside any Section")
                return
            self.para = _Paragraph(self.section, number, self.ptype)
            self.new_run = True
            digits = "".join(ch["c"] for span in chars[:1] for ch in span["chars"])
            self.para.pieces.append(self._piece(line, "number", digits))
            self._append(page, line, chars[1:], row_key)
            return

        in_column = TEXT_X[0] <= line.bbox[0] < TEXT_X[1] and line.bbox[2] <= TEXT_MAX_X1
        body = BODY_SIZE[0] <= main.size <= BODY_SIZE[1] and bool(BODY_FONT.match(main.font))
        if body and not in_column and self._same_row(page, line, row_key):
            # PyMuPDF sometimes cuts one printed line in two at a slight change of baseline.
            in_column = line.bbox[2] <= TEXT_MAX_X1
        if in_column and body and self.para is not None and self.suspended:
            if self._resumes(page, line):
                self.suspended = False
            else:
                self._close()
        if in_column and body and self.para is not None:
            self._append(page, line, chars, row_key)
        elif in_column and body:
            self._unassigned(page, line, "body text outside a paragraph")
        else:
            self._unassigned(page, line, "not body text")

    def _same_row(self, page: Page, line: Line, row_key: int) -> bool:
        """Whether `line` continues the open paragraph's last line on the same visual row."""
        if self.para is None or self.suspended or not self.para.rows:
            return False
        para = self.para
        return (
            para.rows[-1].key == (page.index, row_key)
            and abs(line.bbox[0] - para.last_x1) <= SAME_ROW_MAX_GAP
        )

    def _piece(
        self, line: Line, role: str, text: str | None = None, live: str | None = None
    ) -> Piece:
        """Record what (part of) a line became."""
        text = line.text if text is None else text
        piece = Piece(role, text, text if live is None else live, line.bbox)
        assert self.acc is not None
        self.acc.pieces.append(piece)
        return piece

    def _unassigned(self, page: Page, line: Line, reason: str) -> None:
        self._piece(line, "unassigned")
        if self.para is not None and not self.suspended:
            reason += " (inside an open paragraph)"
        self.unassigned.append(Unassigned(page.index + 1, line.bbox, line.text.strip(), reason))

    def _resumes(self, page: Page, line: Line) -> bool:
        """Whether body text after a caption or title continues the suspended paragraph.

        It does only when it follows the paragraph's last line directly on the same page: the
        figure sits beside the text. Text further down belongs to no paragraph and is reported.
        """
        para = self.para
        assert para is not None
        last = para.rows[-1]
        if last.page != page.index or line.bbox[1] - last.bbox[3] > MAX_LINE_GAP:
            return False
        note = f"{_label(para)}: continues beside a figure on PDF page {page.index + 1}"
        if note not in self.joins:
            self.joins.append(note)
        return True

    # Building a paragraph

    def _append(self, page: Page, line: Line, spans: list, row_key: int) -> None:
        para = self.para
        assert para is not None
        raw: list[str] = []
        info: list[tuple[float, float, int | None, bool]] = []
        hidden: list[str] = []
        for span in spans:
            if _is_hidden(span["color"], span.get("alpha", 255)):
                hidden.extend(ch["c"] for ch in span["chars"])
                continue
            blue = span["color"] if is_blue(span["color"]) else None
            for ch in span["chars"]:
                raw.append(ch["c"])
                struck = bool(page.strikes) and is_struck(ch["bbox"], page.strikes)
                info.append((ch["bbox"][0], ch["bbox"][2], blue, struck))
        text = "".join(raw)
        if hidden:
            self._piece(line, "hidden", "".join(hidden))
        live = "".join(c for c, (_, _, _, struck) in zip(raw, info, strict=True) if not struck)
        para.pieces.append(self._piece(line, "paragraph", text, live))
        norm = normalize_text(text)
        mapping = _map_offsets(text, norm)
        if not norm.strip():
            return

        rows = para.rows
        if rows and not self.new_run:
            last = rows[-1]
            if last.page != page.index or line.bbox[1] - last.bbox[3] > MAX_LINE_GAP:
                self.new_run = True
        run = (rows[-1].run + (1 if self.new_run else 0)) if rows else 0
        self.new_run = False
        revised = any(
            min(line.bbox[3], y1) - max(line.bbox[1], y0) >= REVISION_MIN_OVERLAP
            for y0, y1 in page.revision_bars
        )
        key = (page.index, row_key)
        if rows and rows[-1].key == key:
            row = rows[-1]
            row.bbox = _union(row.bbox, line.bbox)
            row.revised |= revised
            first_in_row = False
        else:
            row = _Row(page.index, line.bbox, run, revised, key)
            rows.append(row)
            first_in_row = True
        row_index = len(rows) - 1
        para.page_labels[page.index] = page.label

        start = 0
        while start < len(norm) and norm[start].isspace():
            start += 1
        if first_in_row:
            # A new line: join with one space, none after a hyphen, dash or slash, and none
            # after a soft hyphen (the word continues). A spaced hyphen ("PARK -") keeps its
            # space, so the next line reads "PARK - RIDE".
            while para.chars and para.chars[-1] == " ":
                para.chars.pop()
                para.src.pop()
            tight = (
                bool(para.chars) and para.chars[-1] in _JOIN_TIGHT and not para.ends_spaced_hyphen
            )
            if para.chars and not tight and not para.ends_soft_hyphen:
                para.chars.append(" ")
                para.src.append(None)
            para.ends_soft_hyphen = False
            para.ends_spaced_hyphen = False
        elif (
            para.chars
            and para.chars[-1] != " "
            and (start > 0 or line.bbox[0] - para.last_x1 >= SPACE_MIN_GAP)
        ):
            # Another piece of the same printed line: a space only where one is printed or the
            # pieces stand apart (a list marker and its text).
            para.chars.append(" ")
            para.src.append(None)
        para.last_x1 = line.bbox[2]
        if (
            first_in_row
            and para.chars
            and line.bbox[0] >= LIST_MIN_X
            and _LIST_MARKER.match(norm[start:])
        ):
            para.breaks.append(len(para.chars))
        for j in range(start, len(norm)):
            ch = norm[j]
            if ch.isspace():
                if para.chars and para.chars[-1] == " ":
                    continue
                ch = " "
            x0, x1, blue, struck = info[mapping[j]]
            para.chars.append(ch)
            para.src.append(_Char(row_index, x0, x1, blue, struck))
        # How the next line joins: a soft hyphen at the line end closes the join, and a hyphen
        # preceded by a space in the text layer keeps it open.
        para.ends_soft_hyphen = text.rstrip()[-1:] == "\u00ad"
        para.ends_spaced_hyphen = norm.rstrip().endswith(" -")

    def _close(self) -> None:
        para, self.para = self.para, None
        self.suspended = False
        if para is None:
            return
        while para.chars and para.chars[-1] == " ":
            para.chars.pop()
            para.src.pop()
        unit = _unit(para)
        for piece in para.pieces:
            piece.unit = unit.id
        if not unit.text and not unit.flags.deleted:
            self.problems.append(f"{unit.id}: no text")
            self._drop(para)
            return
        if unit.id in self.seen_ids:
            self.duplicates.append(unit.id)
            self._drop(para)
            return
        self.seen_ids.add(unit.id)
        self.units.append(unit)

    @staticmethod
    def _drop(para: _Paragraph) -> None:
        for piece in para.pieces:
            piece.role = "dropped"

    def close(self) -> None:
        self._close()


def _label(para: _Paragraph) -> str:
    return paragraph_id(para.section.id, para.number)


def _unit(para: _Paragraph) -> Unit:
    """The paragraph as a unit.

    Sentences are split on the printed text, struck text included; each then keeps only its live
    text, and one left without a letter or digit is dropped (its struck text stays in the unit's
    `struck`). The rest are numbered without a gap.
    """
    s = para.section
    sentences: list[Sentence] = []
    struck: list[str] = []
    unit_flags = Flags()
    for a, b in sentence_bounds("".join(para.chars), para.breaks):
        live, fragments = _live(para, a, b)
        struck.extend(fragments)
        text = "".join(para.chars[j] if j is not None else " " for j in live)
        if fragments and not _has_words(text):
            continue
        regions, flags = _sentence_regions(para, live)
        sentences.append(Sentence(len(sentences) + 1, text, regions, flags, fragments))
        unit_flags.merge(flags)
    if struck:
        # Where text is struck, a sentence left with only a "DELETED" marker is deleted, and so
        # is a paragraph left with nothing else.
        for sentence in sentences:
            sentence.flags.deleted = _is_deleted_marker(sentence.text)
        unit_flags.deleted = all(sentence.flags.deleted for sentence in sentences)
    text = " ".join(sentence.text for sentence in sentences)
    pages = sorted({row.page for row in para.rows})
    return Unit(
        id=paragraph_id(s.id, para.number),
        kind="paragraph",
        part=s.part,
        chapter=s.chapter,
        section=s.id,
        section_title=s.title,
        number=para.number,
        ptype=para.ptype,
        text=text,
        sentences=sentences,
        rows=None,
        labels=None,
        caption=None,
        pdf_pages=[p + 1 for p in pages],
        page_labels=[para.page_labels[p] for p in pages],
        spans=_paragraph_regions(para),
        flags=unit_flags,
        refs=find_refs(text),
        struck=struck,
    )


def _live(para: _Paragraph, a: int, b: int) -> tuple[list[int | None], list[str]]:
    """The live characters of para.chars[a:b] (offsets, None for a joining space), whitespace
    collapsed and trimmed, and the struck fragments in order.

    A fragment is a run of struck characters with no live character between them; removing it
    leaves one space if a space stood before or after it, none otherwise.
    """
    live: list[int | None] = []
    fragments: list[str] = []
    fragment: list[str] = []
    space = fragment_space = False
    for j in range(a, b):
        ch, src = para.chars[j], para.src[j]
        if ch == " ":
            space = bool(live)
            fragment_space = bool(fragment)
        elif src is not None and src.struck:
            if fragment_space:
                fragment.append(" ")
            fragment.append(ch)
            fragment_space = False
        else:
            if fragment:
                fragments.append("".join(fragment))
                fragment, fragment_space = [], False
            if space:
                live.append(None)
                space = False
            live.append(j)
    if fragment:
        fragments.append("".join(fragment))
    return live, fragments


def _has_words(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


def _is_deleted_marker(text: str) -> bool:
    """Whether live text is only a "DELETED" marker, with any list marker and punctuation."""
    rest = text
    marker = _LIST_MARKER.match(rest)
    if marker:
        rest = rest[marker.end() :]
    return "DELETED" in rest and not _has_words(rest.replace("DELETED", ""))


def _paragraph_regions(para: _Paragraph) -> list[Region]:
    """One box per contiguous run of the paragraph's lines on a page."""
    regions: list[Region] = []
    last_run = None
    for row in para.rows:
        if regions and row.run == last_run:
            regions[-1].bbox = _union(regions[-1].bbox, row.bbox)
        else:
            regions.append(Region(row.page + 1, row.bbox))
        last_run = row.run
    return regions


def _sentence_regions(para: _Paragraph, chars: list[int | None]) -> tuple[list[Region], Flags]:
    """One box per visual line the sentence's live characters touch, clipped to them (split where
    struck text lies between them); and its flags."""
    flags = Flags()
    extents: dict[int, list[list[float]]] = {}
    last: dict[int, int] = {}  # row -> offset of its last live character so far
    for j in chars:
        if j is None:
            continue
        src = para.src[j]
        if src is None or para.chars[j] == " ":
            continue
        boxes = extents.setdefault(src.row, [])
        gap = src.row in last and any(
            (k := para.src[i]) is not None and k.struck for i in range(last[src.row] + 1, j)
        )
        if not boxes or gap:
            boxes.append([src.x0, src.x1])
        else:
            box = boxes[-1]
            box[0], box[1] = min(box[0], src.x0), max(box[1], src.x1)
        last[src.row] = j
        if src.blue is not None:
            flags.texas_change = True
            color = f"#{src.blue:06x}"
            if color not in flags.texas_colors:
                flags.texas_colors.append(color)
    regions = []
    for row_index in sorted(extents):
        row = para.rows[row_index]
        for x0, x1 in extents[row_index]:
            regions.append(Region(row.page + 1, (x0, row.bbox[1], x1, row.bbox[3])))
        flags.revised |= row.revised
    return regions, flags


def _paragraph_number(line: Line) -> int | None:
    """The paragraph number printed at the start of `line`, found by position and font."""
    first = next((s for s in line.spans if s.text.strip()), None)
    if first is None or not NUMBER_X[0] <= first.bbox[0] <= NUMBER_X[1]:
        return None
    if not NUMBER_SIZE[0] <= first.size <= NUMBER_SIZE[1] or first.bold:
        return None
    if not NUMBER_FONT.match(first.font):
        return None
    m = _NUMBER.fullmatch(first.text)
    return int(m[1]) if m else None


def _line_chars(pdf_page: pymupdf.Page) -> dict[tuple, list[dict]]:
    """The raw spans (with per-character boxes) of every line, keyed by the line's box.

    `load_page` reads the same text with the same flags, so a line's box identifies it. The span
    that holds a paragraph number is dropped by the caller (`chars[1:]`), so blank spans before
    it are removed here.
    """
    out: dict[tuple, list[dict]] = {}
    for block in pdf_page.get_text("rawdict", flags=_TEXT_FLAGS)["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            while spans and not "".join(c["c"] for c in spans[0]["chars"]).strip():
                spans = spans[1:]
            out[_key(line["bbox"])] = spans
    return out


def _key(bbox) -> tuple:
    return tuple(round(v, 3) for v in bbox)


def _map_offsets(raw: str, norm: str) -> list[int]:
    """For each character of `norm` (= normalize_text(raw)), the index of its source in `raw`."""
    if raw == norm:
        return list(range(len(raw)))
    out: list[int] = []
    matcher = difflib.SequenceMatcher(None, raw, norm, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        for j in range(j1, j2):
            if tag == "equal":
                out.append(i1 + j - j1)
            elif tag == "replace":
                out.append(min(i2 - 1, i1 + (j - j1) * (i2 - i1) // (j2 - j1)))
            elif tag == "insert":
                out.append(max(0, min(i1, len(raw) - 1)))
    return out


def _union(a: BBox, b: BBox) -> BBox:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
