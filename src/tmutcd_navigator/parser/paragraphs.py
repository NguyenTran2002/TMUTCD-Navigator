"""Numbered paragraphs of the manual as citable Units.

A paragraph starts with a two-digit number in its own left column (detected
by the number column's x position and small font, never by a text regex
alone, so a wrapped line that begins with a number such as "15 sign that it
supplements" is not read as a new paragraph) and holds its lines until the
next number, ptype heading, Section heading, caption or title line. It may
hold an inner list (A., B., 1., 2.) and continues across page breaks.
"""

import re
from dataclasses import dataclass

import pymupdf

from tmutcd_navigator.parser.ids import figure_id, paragraph_id, table_id
from tmutcd_navigator.parser.pages import (
    NORMALIZATIONS,
    Line,
    Page,
    _is_blue,
    load_page,
    normalize_text,
)
from tmutcd_navigator.parser.sentences import split_sentences_with_offsets
from tmutcd_navigator.parser.structure import Section, locate_heading
from tmutcd_navigator.parser.units import Unit

# Measured on the pinned manual (index 128 = PDF page 129, 131 = 132, and the
# 4L pages 866-869; left- and right-hand pages agree):
#   number column: the "01" span sits at x0 = 54.00 in ~7 pt (6.8-7.1) Arial;
#   body text column: wrapped lines start at x0 = 63.36, first-level list
#   markers at 76.50, nested ones at 93.00 with their text at 117.00;
#   body font size: 10.7-11.1 pt across the sampled pages;
#   ptype headings: "Standard:" (bold) / "Guidance:" (italic) / "Option:" /
#   "Support:" at x0 ~ 63.0 in 11 pt;
#   Section headings: "Section N X.NN ..." at x0 = 54.00 in 11.0-12.1 pt bold
#   (the Texas letter-suffix sections, e.g. "Section 1A.04A", use 11.0 pt
#   Verdana-Bold; no body line ever starts at x0 < 58);
#   figure/table captions: 12.0 pt bold (some centred, some left-aligned),
#   while the Texas-inserted captions are 11.0 pt Verdana-Bold. A wrapped
#   in-body line can start with "Figure N-" (e.g. "Figure 8C-3)."), so the
#   caption test is size-or-Verdana, never x0-based.
NUMBER_COLUMN_X0 = (50.0, 58.0)
NUMBER_FONT_MAX = 9.0
BODY_COLUMN_X0 = (60.0, 561.0)
BODY_SIZE = (10.5, 11.5)
PTYPE_X0 = (60.0, 65.0)
HEADING_X0_MAX = 58.0
HEADING_MIN_SIZE = 10.5
BREAK_MIN_SIZE = 11.8

_PTYPE_RE = re.compile(r"^(Standard|Guidance|Option|Support):$")
_SECTION_RE = re.compile(r"^Section (\d[A-Z]\.\d{2}[A-Za-z]?)\b")
_CAPTION_RE = re.compile(r"^(Table|Figure) \d[A-Z]-\d+")
_BREAK_RE = re.compile(r"^(Notes for Figure|(PART|CHAPTER)\s)")
_NUMBER_RE = re.compile(r"^(\d{2})\s*$")

_REF_PATTERNS = (
    ("figure", re.compile(r"\bFigure\s+(\d[A-Z]-\d+[A-Za-z]?)\b")),
    ("table", re.compile(r"\bTable\s+(\d[A-Z]-\d+[A-Za-z]?)\b")),
    ("section", re.compile(r"\bSection\s+(\d[A-Z]\.\d{2}[A-Za-z]?)\b")),
)


@dataclass(frozen=True)
class LineRole:
    """What a kept line's text became in the extraction.

    ``role`` is one of ``paragraph`` (a body line of a unit, with its id),
    ``number`` (the line carrying a paragraph's number, with that id),
    ``ptype_heading``, ``section_heading``, ``break`` (a caption or title
    line), ``unassigned`` (no paragraph took the line) or ``skipped`` (the
    page is outside every parse range). ``unit_id`` is set only for the two
    unit roles.
    """

    role: str
    unit_id: str | None = None


def _normalize_with_map(s: str) -> tuple[str, list[int]]:
    """Apply every rule in NORMALIZATIONS, mapping each output char back to
    the source index it came from (ligature expansions all map to the
    ligature's own index)."""
    text = s
    mapping: list[int] = list(range(len(s)))
    for _name, pattern, repl in NORMALIZATIONS:
        rx = re.compile(pattern)
        out: list[str] = []
        new_map: list[int] = []
        last = 0
        for m in rx.finditer(text):
            out.append(text[last : m.start()])
            new_map.extend(mapping[last : m.start()])
            repl_text = m.expand(repl)
            out.append(repl_text)
            new_map.extend([mapping[m.start()]] * len(repl_text))
            last = m.end()
        out.append(text[last:])
        new_map.extend(mapping[last:])
        text = "".join(out)
        mapping = new_map
    return text, mapping


def _collapse(s: str, src_map: list[int]) -> tuple[str, list[int]]:
    """Strip the ends and collapse whitespace runs to single spaces, keeping
    the map from each output char to its index in ``s``. A space is emitted
    only once a following non-space proves it is interior, so ends strip."""
    out: list[str] = []
    out_map: list[int] = []
    pending: int | None = None
    started = False
    for i, ch in enumerate(s):
        if ch.isspace():
            if started and pending is None:
                pending = i
        else:
            if pending is not None:
                out.append(" ")
                out_map.append(src_map[pending])
                pending = None
            out.append(ch)
            out_map.append(src_map[i])
            started = True
    return "".join(out), out_map


def _is_number_line(line: Line) -> int | None:
    """The paragraph number of a number-column line, or None."""
    if not (NUMBER_COLUMN_X0[0] <= line.bbox[0] <= NUMBER_COLUMN_X0[1]):
        return None
    if not line.spans or line.spans[0].size >= NUMBER_FONT_MAX:
        return None
    m = _NUMBER_RE.match(line.spans[0].text)
    return int(m.group(1)) if m else None


def _is_body_size(span) -> bool:
    """A body font size: the Times body range, or the half-point-smaller
    Verdana that Texas-specific paragraphs (and their ptype headings) are set
    in (10.0-10.1 pt, e.g. 1A.04A)."""
    return BODY_SIZE[0] <= span.size <= BODY_SIZE[1] or (
        "Verdana" in span.font and 9.5 <= span.size < BODY_SIZE[0]
    )


def _is_ptype_heading(line: Line) -> str | None:
    if not (PTYPE_X0[0] <= line.bbox[0] <= PTYPE_X0[1]):
        return None
    if not line.spans or not _is_body_size(line.spans[0]):
        return None
    m = _PTYPE_RE.match(" ".join(line.text.split()))
    return m.group(1) if m else None


def _section_heading_id(line: Line) -> str | None:
    if line.bbox[0] >= HEADING_X0_MAX or not line.spans:
        return None
    if line.spans[0].size < HEADING_MIN_SIZE:
        return None
    m = _SECTION_RE.match(line.text)
    return m.group(1) if m else None


def _is_break(line: Line) -> bool:
    """A caption or title line: it ends any open paragraph without joining it.

    Real captions are >= 11.9 pt or bold Verdana (the Texas-inserted ones are
    10-11 pt Verdana-Bold); a sub-11.8 non-bold line that starts like a
    caption is a wrapped body line (two 10 pt Verdana ones, on pages 231 and
    266), so only bold Verdana counts below that size.
    """
    if not line.spans:
        return False
    t = " ".join(line.text.split())
    if not (_BREAK_RE.match(t) or _CAPTION_RE.match(t)):
        return False
    sp = line.spans[0]
    return sp.size >= BREAK_MIN_SIZE or (sp.bold and "Verdana" in sp.font)


def _is_body_line(line: Line) -> bool:
    """A line that joins an open paragraph: body column, body font size, and
    not hidden white text (the invisible "May 2023" footer runs sit in the
    text layer of many pages)."""
    if not line.spans:
        return False
    if not (BODY_COLUMN_X0[0] <= line.bbox[0] <= BODY_COLUMN_X0[1]):
        return False
    if not _is_body_size(line.spans[0]):
        return False
    return not all(sp.color == 0xFFFFFF for sp in line.spans)


def _non_space_at(s: str) -> int:
    """Index of the first non-space character of ``s``, or -1."""
    for i, ch in enumerate(s):
        if not ch.isspace():
            return i
    return -1


@dataclass
class _Piece:
    """One line's contribution to a paragraph's text.

    ``tail`` is the raw line text after the number (for number lines);
    ``base`` is where the tail starts in the raw line, so a tail offset plus
    base is a raw character index; ``j_start``/``j_end`` are the tail's
    offsets in the pre-normalization joined text.
    """

    page_index: int
    tail: str
    base: int
    j_start: int
    j_end: int
    x0: float
    y0: float
    x1: float
    y1: float
    no_space_next: bool  # the line's live text ends in a hyphen or soft hyphen
    chars: list | None  # live chars of the whole line: (char, x0, x1, color)
    span_blue: bool
    struck_frags: list  # the line's struck runs after the prefix: (anchor, text)


def _kept_line_chars(page: Page) -> list | None:
    """The live characters of the page's kept lines, in load_page order.

    Each list aligns with the line's live text (struck characters removed).
    Returns None when a line's spans lack char boxes; the caller then falls
    back to unclipped line boxes and span-level colours.
    """
    out: list = []
    for line in page.lines:
        if any(sp.chars is None for sp in line.spans):
            return None
        chars = []
        for sp in line.spans:
            if sp.struck:
                continue
            for ch, cb in sp.chars:
                chars.append((ch, cb[0], cb[2], sp.color))
        out.append(chars)
    return out


def _tail_struck_frags(line: Line, base: int) -> list:
    """The line's struck runs after the live prefix of length ``base``, in order.

    Each run is ``(anchor, text)``: ``anchor`` is the number of live
    characters before the run (a tail offset), ``text`` is the run normalized
    and collapsed. A run of struck spaces carries no text and is dropped.
    """
    frags: list = []
    live = 0
    run = ""
    anchor = 0
    for sp in line.spans:
        if sp.struck:
            if not run:
                anchor = max(0, live - base)
            run += sp.text
        else:
            if run and any(not ch.isspace() for ch in run):
                frags.append((anchor, " ".join(normalize_text(run).split())))
            run = ""
            live += len(sp.text)
    if run and any(not ch.isspace() for ch in run):
        frags.append((anchor, " ".join(normalize_text(run).split())))
    return frags


def stop_pages(doc: pymupdf.Document) -> list[int]:
    """0-based pages of the non-section bookmarks (chapter title pages, part
    dividers, the appendices). A section's parse range ends just before the
    first of these inside it, which keeps the appendices and back matter out
    of the extraction."""
    pages = set()
    last = doc.page_count - 1
    for level, _title, page in doc.get_toc():
        if level <= 2:
            pages.add(max(0, min(page - 1, last)))
    return sorted(pages)


def section_parse_end(sec: Section, stops: list[int]) -> int:
    """The last 0-based page to parse for a section (its end page, clamped)."""
    end = sec.end_page
    for p in stops:
        if sec.start_page < p <= end:
            return p - 1
        if p > end:
            break
    return end


def _refs(text: str) -> list[str]:
    """Figure, table and section references found in the text, in order of
    first appearance and de-duplicated."""
    hits: list[tuple[int, str]] = []
    for kind, rx in _REF_PATTERNS:
        for m in rx.finditer(text):
            num = m.group(1)
            ref = (
                figure_id(num)
                if kind == "figure"
                else table_id(num)
                if kind == "table"
                else f"section-{num}"
            )
            hits.append((m.start(), ref))
    hits.sort()
    out: list[str] = []
    seen: set[str] = set()
    for _pos, ref in hits:
        if ref not in seen:
            seen.add(ref)
            out.append(ref)
    return out


def _clip_x0(p: _Piece, local: int) -> float:
    """x0 of the sentence's first character on this line."""
    if p.chars is None:
        return p.x0
    i = min(p.base + local, len(p.chars) - 1)
    while 0 <= i < len(p.chars):
        ch, cx0, cx1, _color = p.chars[i]
        if not ch.isspace() and cx1 > cx0:
            return cx0
        i += 1
    return p.x0


def _clip_x1(p: _Piece, local: int) -> float:
    """x1 of the sentence's last character on this line."""
    if p.chars is None:
        return p.x1
    i = min(p.base + local, len(p.chars) - 1)
    while 0 <= i < len(p.chars):
        ch, cx0, cx1, _color = p.chars[i]
        if not ch.isspace() and cx1 > cx0:
            return cx1
        i -= 1
    return p.x1


def _make_piece(index: int, line: Line, base: int, chars) -> _Piece | None:
    # The tail is the line's LIVE text: struck spans are out of the unit's
    # text (they are collected as struck fragments) but stay in Line.text.
    raw = line.live_text
    tail = raw[base:]
    if _non_space_at(tail) < 0:
        return None
    rstripped = raw.rstrip()
    return _Piece(
        page_index=index,
        tail=tail,
        base=base,
        j_start=0,
        j_end=0,
        x0=line.bbox[0],
        y0=line.bbox[1],
        x1=line.bbox[2],
        y1=line.bbox[3],
        no_space_next=rstripped.endswith(("-", "\u00ad")),
        chars=chars,
        span_blue=any(_is_blue(sp.color) for sp in line.spans if not sp.struck),
        struck_frags=_tail_struck_frags(line, base),
    )


def _build_unit(
    sec: Section,
    number: int,
    ptype: str | None,
    pieces: list[_Piece],
    page_at,
) -> Unit:
    # Join the raw line tails (one space; none after a hyphen or soft hyphen
    # break), then normalize and collapse: the recorded normalizations apply
    # to the joined text, so a ligature split across a line break ("Traﬃ" +
    # "c") is healed while the others ("Buﬀ er") are left as recorded.
    j_starts: list[int] = []
    j_ends: list[int] = []
    chunks: list[str] = []
    pos = 0
    for k, p in enumerate(pieces):
        if k > 0 and not pieces[k - 1].no_space_next:
            chunks.append(" ")
            pos += 1
        j_starts.append(pos)
        pos += len(p.tail)
        j_ends.append(pos)
        chunks.append(p.tail)
        p.j_start = j_starts[k]
        p.j_end = j_ends[k]
    joined = "".join(chunks)
    norm, norm_map = _normalize_with_map(joined)
    text, text_map = _collapse(norm, norm_map)
    if not text:
        return None  # type: ignore[return-value]

    # Offsets where each line's first character began in the normalized
    # text, for the rule that a list marker at the start of a PDF line starts
    # a new sentence. text_map takes a text index straight to the joined text.
    first_t: dict[int, int] = {}
    for t, j in enumerate(text_map):
        first_t.setdefault(j, t)
    line_starts: set[int] = set()
    for p in pieces:
        j0 = p.j_start + _non_space_at(p.tail)
        if j0 in first_t:
            line_starts.add(first_t[j0])

    sentences_raw = split_sentences_with_offsets(text, frozenset(line_starts))
    assert " ".join(s for s, _a, _b in sentences_raw) == text

    def piece_at(j: int) -> int:
        lo, hi = 0, len(pieces) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if j < j_ends[mid]:
                hi = mid
            else:
                lo = mid + 1
        return lo

    def raw_char(t: int) -> tuple:
        """(char, x0, x1, color) of the raw character a text offset maps to."""
        p = pieces[piece_at(text_map[t])]
        if p.chars is None:
            return (" ", p.x0, p.x1, 0)
        return p.chars[p.base + (text_map[t] - p.j_start)]

    sentences: list[dict] = []
    for n, (s, a, b) in enumerate(sentences_raw, start=1):
        j_lo = text_map[a]
        j_hi = text_map[b - 1]
        touched = [k for k, p in enumerate(pieces) if not (j_ends[k] <= j_lo or j_starts[k] > j_hi)]
        spans: list[dict] = []
        revised = False
        for t, k in enumerate(touched):
            p = pieces[k]
            x0 = _clip_x0(p, j_lo - p.j_start) if t == 0 else p.x0
            x1 = _clip_x1(p, j_hi - p.j_start) if t == len(touched) - 1 else p.x1
            spans.append({"page": p.page_index + 1, "bbox": [x0, p.y0, x1, p.y1]})
            page = page_at(p.page_index)
            if any(b0 < p.y1 and b1 > p.y0 for b0, b1 in page.revision_bars):
                revised = True
        texas = False
        if not any(pieces[k].chars is None for k in touched):
            for t2 in range(a, b):
                if _is_blue(raw_char(t2)[3]):
                    texas = True
                    break
        else:
            texas = any(pieces[k].span_blue for k in touched)
        # The struck fragments that fall inside this sentence's live range:
        # a fragment anchored at the sentence's own first live char belongs to
        # it; one sitting in the gap after its last char belongs to the next
        # sentence's deleted text and stays in the unit's list only.
        frags: list[str] = []
        for k in touched:
            p = pieces[k]
            lo_t = j_lo - p.j_start
            hi_t = j_hi - p.j_start + 1
            for anchor, frag in p.struck_frags:
                if lo_t <= anchor < hi_t:
                    frags.append(frag)
        sentences.append(
            {
                "n": n,
                "text": s,
                "spans": spans,
                "flags": {"texas_change": texas, "revised": revised},
                "struck": frags,
            }
        )

    unit_spans: list[dict] = []
    for p in pieces:
        if not unit_spans or unit_spans[-1]["page"] != p.page_index + 1:
            unit_spans.append({"page": p.page_index + 1, "bbox": [p.x0, p.y0, p.x1, p.y1]})
        else:
            box = unit_spans[-1]["bbox"]
            box[0] = min(box[0], p.x0)
            box[1] = min(box[1], p.y0)
            box[2] = max(box[2], p.x1)
            box[3] = max(box[3], p.y1)

    pdf_pages: list[int] = []
    for p in pieces:
        if not pdf_pages or pdf_pages[-1] != p.page_index + 1:
            pdf_pages.append(p.page_index + 1)

    # A paragraph is deleted when its printed text is entirely struck: the
    # only live remainder is the blue "DELETED" marker (which stays in the
    # text verbatim).
    deleted = text == "DELETED"
    return Unit(
        id=paragraph_id(sec.id, number),
        kind="paragraph",
        part=sec.part,
        chapter=sec.chapter,
        section=sec.id,
        section_title=sec.title,
        number=number,
        ptype=ptype,
        text=text,
        struck=[frag for p in pieces for _anchor, frag in p.struck_frags],
        sentences=sentences,
        rows=None,
        labels=None,
        caption=None,
        pdf_pages=pdf_pages,
        page_labels=[page_at(pg - 1).label for pg in pdf_pages],
        spans=unit_spans,
        flags={
            "texas_change": any(s["flags"]["texas_change"] for s in sentences),
            "revised": any(s["flags"]["revised"] for s in sentences),
            "deleted": deleted,
        },
        refs=_refs(text),
    )


def _walk_section(
    sec: Section,
    end: int,
    page_at,
    units: list[Unit],
    unassigned: dict[int, int],
    roles: dict[int, list] | None = None,
) -> None:
    """Walk one section's lines in order and append its paragraph units.

    ``end`` is the last 0-based page the section owns (its clamped parse
    end); a heading line for a different section ends the walk early, since
    the next section takes over the page. With ``roles``, each kept line
    also gets its :class:`LineRole` in ``roles[page][line]`` (first writer
    wins; the caller pre-allocates one slot per kept line).
    """
    char_cache: dict[int, list | None] = {}

    def line_chars_for(page: Page) -> list | None:
        if page.index not in char_cache:
            char_cache[page.index] = _kept_line_chars(page)
        return char_cache[page.index]

    def assign(index: int, li: int, role: str, unit_id: str | None = None) -> None:
        if roles is not None and roles[index][li] is None:
            roles[index][li] = LineRole(role, unit_id)

    open_number: int | None = None
    open_ptype: str | None = None
    open_pieces: list[_Piece] = []
    open_refs: list[tuple[int, int, str]] = []  # the open paragraph's (page, line, role)
    cur_ptype: str | None = None

    def flush() -> None:
        nonlocal open_number, open_pieces, open_refs
        if open_number is None:
            return
        unit = _build_unit(sec, open_number, open_ptype, open_pieces, page_at)
        if unit is not None:
            units.append(unit)
            for index, li, role in open_refs:
                assign(index, li, role, unit.id)
        else:
            # The paragraph built no text; its lines joined no unit.
            for index, li, _role in open_refs:
                assign(index, li, "unassigned")
        open_number = None
        open_pieces = []
        open_refs = []

    heading_y = locate_heading(page_at(sec.start_page), sec.id)
    for index in range(sec.start_page, end + 1):
        page = page_at(index)
        lchars = line_chars_for(page)
        for li, line in enumerate(page.lines):
            if index == sec.start_page and heading_y is not None and line.bbox[1] < heading_y:
                continue
            num = _is_number_line(line)
            if num is not None:
                flush()
                open_number = num
                open_ptype = cur_ptype
                open_pieces = []
                open_refs = []
                # The number sits at the front of the line's live text (it is
                # printed, never struck); base skips it in the live text.
                live = line.live_text
                number = line.text[:2]
                base = 0
                if live.startswith(number):
                    base = len(number)
                    while base < len(live) and live[base].isspace():
                        base += 1
                piece = _make_piece(index, line, base, lchars[li] if lchars else None)
                if piece is not None:
                    open_pieces.append(piece)
                    open_refs.append((index, li, "number"))
                continue
            ptype = _is_ptype_heading(line)
            if ptype is not None:
                flush()
                cur_ptype = ptype
                unassigned[index] = unassigned.get(index, 0) + 1
                assign(index, li, "ptype_heading")
                continue
            hid = _section_heading_id(line)
            if hid is not None:
                flush()
                if hid != sec.id:
                    break  # the next section takes over this page
                unassigned[index] = unassigned.get(index, 0) + 1
                assign(index, li, "section_heading")
                continue
            if _is_break(line):
                flush()
                unassigned[index] = unassigned.get(index, 0) + 1
                assign(index, li, "break")
                continue
            if _is_body_line(line) and open_number is not None:
                piece = _make_piece(index, line, 0, lchars[li] if lchars else None)
                if piece is not None:
                    open_pieces.append(piece)
                    open_refs.append((index, li, "paragraph"))
                continue
            unassigned[index] = unassigned.get(index, 0) + 1
            assign(index, li, "unassigned")
    flush()


def extract_paragraphs_with_roles(
    doc: pymupdf.Document,
    sections: list[Section],
    page_cache: dict[int, Page] | None = None,
) -> tuple[list[Unit], dict[int, int], dict[int, list[LineRole]]]:
    """Every numbered paragraph as a Unit, plus the role of every kept line.

    Returns ``(units, unassigned, roles)``: the units in section order;
    ``unassigned`` the per-page count (0-based page index) of lines inside a
    section's parse range that join no paragraph (see
    :func:`extract_paragraphs`); and ``roles`` one :class:`LineRole` per
    kept line (in the page's line order) for every page inside a section's
    parse range. A line that still has no role after the walks (the lines
    before a section's own heading on a page the previous section did not
    walk) is unassigned. Pages outside every parse range have no entry:
    their lines are skipped. ``page_cache``, when given, is filled with and
    read from so the structure walk and the extraction share loaded pages.
    """
    stops = stop_pages(doc)
    pages: dict[int, Page] = dict(page_cache) if page_cache else {}

    def page_at(index: int) -> Page:
        if index not in pages:
            pages[index] = load_page(doc, index)
        return pages[index]

    roles: dict[int, list] = {}
    for sec in sections:
        end = section_parse_end(sec, stops)
        for index in range(sec.start_page, end + 1):
            roles.setdefault(index, [None] * len(page_at(index).lines))

    units: list[Unit] = []
    unassigned: dict[int, int] = {}

    for sec in sections:
        end = section_parse_end(sec, stops)
        if end < sec.start_page:
            continue
        _walk_section(sec, end, page_at, units, unassigned, roles)
    for role_list in roles.values():
        for li, role in enumerate(role_list):
            if role is None:
                role_list[li] = LineRole("unassigned")
    if page_cache is not None:
        page_cache.update(pages)
    return units, unassigned, roles


def extract_paragraphs(
    doc: pymupdf.Document, sections: list[Section]
) -> tuple[list[Unit], dict[int, int]]:
    """Every numbered paragraph of the manual as a Unit.

    Returns ``(units, unassigned)``: the units in section order, and
    ``unassigned`` the per-page count (0-based page index) of lines inside a
    section's parse range that join no paragraph (captions, sign labels,
    table cells, margin labels). Pages past a section's clamped parse end
    (the appendices and back matter) are skipped and not counted; see
    :func:`section_parse_end`. The Typical Application figures and their
    numbered notes (Chapter 6P) are not paragraphs: notes use "1." markers,
    not the number column, so they never open one.
    """
    units, unassigned, _roles = extract_paragraphs_with_roles(doc, sections)
    return units, unassigned
