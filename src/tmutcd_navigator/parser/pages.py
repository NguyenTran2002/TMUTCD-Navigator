"""Page model for the TMUTCD: one page as lines of styled spans, running headers moved aside."""

import re
from dataclasses import dataclass

import pymupdf


@dataclass
class Span:
    text: str
    bbox: tuple[float, float, float, float]
    font: str
    size: float
    bold: bool
    italic: bool
    color: int
    struck: bool = False
    chars: list[tuple[str, tuple[float, float, float, float]]] | None = None


@dataclass
class Line:
    spans: list[Span]
    bbox: tuple[float, float, float, float]
    text: str

    @property
    def live_text(self) -> str:
        """The line's text without the struck spans (the full text stays in text)."""
        return "".join(sp.text for sp in self.spans if not sp.struck)


@dataclass
class Page:
    index: int
    label: str
    width: float
    height: float
    lines: list[Line]
    removed: list[Line]
    revision_bars: list[tuple[float, float]]


# A line is dropped only when it sits in one of these margin bands AND matches a
# running-header/footer pattern; a pattern alone never removes body text.
# Bands measured on the pinned manual: header lines end at y1 <= 28.24 while the
# first body line starts at y0 >= 40.33 (index 128); footers start at y0 >= H - 39.44,
# and body content can dip to H - 54.9 (contents, figure captions), so the bottom
# band cannot be widened without the pattern guard.
TOP_BAND = 30.0
BOTTOM_BAND = 40.0

_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
HEADER_FOOTER_PATTERNS = (
    re.compile(r"^TMUTCD 2025( Revision 1)?$"),
    re.compile(r"^Page \S+$"),
    re.compile(rf"^(?:{_MONTHS}) \d{{4}}$"),
    re.compile(r"^Sect\.?\s*\d+[A-Z]\.\d+A?(?: to \d+[A-Z]\.\d+A?)?$"),
    # The "Known Errors" appendix was printed from a browser: date stamp, page
    # title and URL in the top band, page counter and URL in the bottom band.
    re.compile(r"^\d{1,2}/\d{1,2}/\d{2}, \d{1,2}:\d{2} [AP]M$"),
    re.compile(r"^MUTCD 11th Edition Known Errors As of .+ - FHWA - MUTCD$"),
    re.compile(r"^https?://\S+$"),
    re.compile(r"^\d+/\d+$"),
)

# Every normalization normalize_text applies, in order: (name, pattern, replacement).
# The broken-ffi rule must run first so "Traﬃ  c" becomes "Traffic", not "ffi  c".
NORMALIZATIONS: list[tuple[str, str, str]] = [
    ("broken ffi ligature with trailing spaces", "ﬃ\\s+([a-z])", "ffi\\1"),
    ("ff ligature", "ﬀ", "ff"),
    ("fi ligature", "ﬁ", "fi"),
    ("fl ligature", "ﬂ", "fl"),
    ("ffi ligature", "ﬃ", "ffi"),
    ("ffli ligature", "ﬄ", "ffli"),
    ("soft hyphen", "\u00ad", ""),
    ("non-breaking space", "\u00a0", " "),
    ("backspace control character", "\u0008", ""),
]


def normalize_text(s: str) -> str:
    """Apply every rule in NORMALIZATIONS, in order."""
    for _name, pattern, replacement in NORMALIZATIONS:
        s = re.sub(pattern, replacement, s)
    return s


def open_manual(path) -> pymupdf.Document:
    """Open the pinned manual PDF."""
    return pymupdf.open(path)


# A revision bar is the thin dark vertical line in the outer margin (body column
# spans x 54..561 on this manual) next to a "Rev. 1" label; the bar spans the
# y-range of the revised text, from one line (~8 pt) to the whole page (~700 pt).
# The label is what distinguishes these from other margin rules and photo
# content, so a mark only counts when a label sits beside it.
_MARGIN_RIGHT = 555.0
_MARGIN_LEFT = 65.0
_REV_LABEL = "Rev.1"  # the label, spaces removed
_BAR_X_GAP = (-12.0, 30.0)  # label-to-bar horizontal gap, measured in points
_BAR_MIN_HEIGHT = 4.0
_BAR_MIN_Y_OVERLAP = 2.0


def _in_outer_margin(x0: float, x1: float) -> bool:
    return x0 > _MARGIN_RIGHT or x1 < _MARGIN_LEFT


def _revision_bar_rects(page: pymupdf.Page, drawings: list | None = None) -> list[pymupdf.Rect]:
    labels = []
    for block in page.get_text("dict")["blocks"]:
        for ln in block.get("lines", []):
            bbox = ln["bbox"]
            text = "".join(sp["text"] for sp in ln["spans"])
            if text.replace(" ", "") == _REV_LABEL and _in_outer_margin(bbox[0], bbox[2]):
                labels.append(bbox)
    if drawings is None:
        drawings = page.get_drawings()
    marks = []
    for drawing in drawings:
        for item in drawing["items"]:
            if item[0] != "l":
                continue
            start, end = item[1], item[2]
            if abs(start.x - end.x) > 1.0:
                continue
            x = start.x
            y0, y1 = min(start.y, end.y), max(start.y, end.y)
            if y1 - y0 < _BAR_MIN_HEIGHT or not _in_outer_margin(x, x):
                continue
            stroke = drawing.get("color")
            if stroke is not None and max(stroke) >= 0.5:
                continue
            marks.append((x, y0, y1, float(drawing.get("width") or 1.0)))
    rects = []
    for lx0, ly0, lx1, ly1 in labels:
        # Nearest candidate wins: figure borders at the text edge can sit within
        # the gap window of a margin label, but the bar is always right beside it.
        best = None
        for mx, my0, my1, width in marks:
            y_overlap = min(my1, ly1) - max(my0, ly0)
            x_gap = lx0 - mx if mx < lx0 else mx - lx1
            if _BAR_X_GAP[0] <= x_gap <= _BAR_X_GAP[1] and y_overlap > _BAR_MIN_Y_OVERLAP:
                if best is None or x_gap < best[0]:
                    best = (x_gap, mx, my0, my1, width)
        if best is not None:
            _gap, mx, my0, my1, width = best
            rects.append(pymupdf.Rect(mx - width / 2, my0, mx + width / 2, my1))
    return sorted(set(rects), key=lambda r: r.y0)


def _revision_bars(page: pymupdf.Page, drawings: list | None = None) -> list[tuple[float, float]]:
    return [(float(r.y0), float(r.y1)) for r in _revision_bar_rects(page, drawings)]


# A strike is a thin horizontal segment in the manual's ink colours - the near
# black of the body text (#231f20) or the Texas-change blue (#005cab) - running
# through the middle of a text line (measured at ~52% of the line height; the
# underlines of live inserted text sit near the baseline, ~88%). Figure borders,
# table rules and dimension leaders use other colours or none, and a segment
# painted over by a fill drawn later in the content stream (a reverted strike)
# is not visible, so neither counts.
_STRIKE_BAND = (0.30, 0.75)  # of the line/char height, measured from the top
_STRIKE_FIT_TOL = 3.0  # a real strike fits its struck text to well under a point


def _is_strike_ink(color) -> bool:
    r, g, b = color
    dark = max(r, g, b) < 0.5 and (max(r, g, b) - min(r, g, b)) < 0.25
    blue = b > 0.5 and b > r + 0.4 and b > g + 0.2
    return dark or blue


def _strike_candidates(drawings: list) -> list[tuple[float, float, float, int]]:
    """Horizontal strike segments as (x0, x1, y, drawing index)."""
    out: list[tuple[float, float, float, int]] = []
    for i, drawing in enumerate(drawings):
        stroke = drawing.get("color")
        if stroke is not None and _is_strike_ink(stroke):
            for item in drawing["items"]:
                if item[0] != "l":
                    continue
                a, b = item[1], item[2]
                if abs(a.y - b.y) <= 1.0 and abs(a.x - b.x) > 5.0:
                    out.append((min(a.x, b.x), max(a.x, b.x), (a.y + b.y) / 2, i))
        fill = drawing.get("fill")
        if fill is not None and _is_strike_ink(fill):
            for item in drawing["items"]:
                if item[0] != "re":
                    continue
                r = item[1]
                if 0 < r.height <= 3.0 and r.width > 5.0:
                    out.append((float(r.x0), float(r.x1), (float(r.y0) + float(r.y1)) / 2, i))
    return out


def _fill_rects(drawings: list) -> list[tuple]:
    """Every filled rect with its drawing index: a later fill paints over earlier lines."""
    out: list[tuple] = []
    for i, drawing in enumerate(drawings):
        if drawing.get("fill") is None:
            continue
        for item in drawing["items"]:
            if item[0] == "re":
                out.append((item[1], i))
    return out


def _char_struck_at(cb: tuple, x0: float, x1: float, y: float) -> bool:
    """True when the strike at y runs through the middle of the char box."""
    ch = cb[3] - cb[1]
    if ch <= 0:
        return False
    cx = (cb[0] + cb[2]) / 2
    return x0 <= cx <= x1 and cb[1] + _STRIKE_BAND[0] * ch <= y <= cb[1] + _STRIKE_BAND[1] * ch


def _mark_struck(lines: list[Line], candidates: list, fillers: list) -> None:
    """Split each line's spans at strike boundaries, setting Span.struck.

    A character is struck when its x-centre sits under a candidate whose y is
    in the character's middle band; the candidate must fit the text it strikes
    (figure leaders run far past their labels) and must not be occluded by a
    fill drawn after it. A span ends up wholly struck or wholly live.
    """
    for line in lines:
        if not line.spans or any(sp.chars is None for sp in line.spans):
            continue
        bbox = line.bbox
        h = bbox[3] - bbox[1]
        if h <= 0:
            continue
        lo = bbox[1] + _STRIKE_BAND[0] * h
        hi = bbox[1] + _STRIKE_BAND[1] * h
        rel = [c for c in candidates if lo <= c[2] <= hi and c[1] > bbox[0] and c[0] < bbox[2]]
        if not rel:
            continue
        boxes = [cb for sp in line.spans for _ch, cb in sp.chars]
        flags = [False] * len(boxes)
        for x0, x1, y, di in rel:
            hit = [
                i
                for i, cb in enumerate(boxes)
                if _char_struck_at(cb, x0, x1, y)
                and not any(
                    fi > di and r.x0 <= (cb[0] + cb[2]) / 2 <= r.x1 and r.y0 <= y <= r.y1
                    for r, fi in fillers
                )
            ]
            if not hit:
                continue
            overhang = max(min(boxes[i][0] for i in hit) - x0, x1 - max(boxes[i][2] for i in hit))
            if overhang > _STRIKE_FIT_TOL:
                continue
            for i in hit:
                flags[i] = True
        if not any(flags):
            continue
        pos = 0
        new_spans: list[Span] = []
        for sp in line.spans:
            n = len(sp.chars)
            k = 0
            while k < n:
                state = flags[pos + k]
                j = k
                while j + 1 < n and flags[pos + j + 1] == state:
                    j += 1
                if k == 0 and j == n - 1:
                    sp.struck = state
                    new_spans.append(sp)
                else:
                    run = sp.chars[k : j + 1]
                    boxes = [cb for _ch, cb in run]
                    new_spans.append(
                        Span(
                            text="".join(ch for ch, _cb in run),
                            bbox=(
                                min(b[0] for b in boxes),
                                min(b[1] for b in boxes),
                                max(b[2] for b in boxes),
                                max(b[3] for b in boxes),
                            ),
                            font=sp.font,
                            size=sp.size,
                            bold=sp.bold,
                            italic=sp.italic,
                            color=sp.color,
                            struck=state,
                            chars=run,
                        )
                    )
                k = j + 1
            pos += n
        line.spans = new_spans


def _line_from_dict(ln: dict) -> Line:
    # Bold/italic come from the span flags: across all 1,304 pages they agree with
    # the font names, including "Bd"/"Hv" abbreviations the names do not reveal.
    spans = []
    for sp in ln["spans"]:
        chars = [(c["c"], tuple(float(v) for v in c["bbox"])) for c in sp.get("chars", [])]
        spans.append(
            Span(
                text="".join(ch for ch, _bbox in chars),
                bbox=tuple(sp["bbox"]),
                font=sp["font"],
                size=float(sp["size"]),
                bold=bool(sp["flags"] & 16),
                italic=bool(sp["flags"] & 2),
                color=int(sp["color"]),
                chars=chars or None,
            )
        )
    return Line(spans=spans, bbox=tuple(ln["bbox"]), text="".join(sp.text for sp in spans))


def _is_header_footer(line: Line, height: float) -> bool:
    # Inverted bboxes (upside-down browser chrome) are handled: y1 is the top edge
    # and y0 the bottom edge in either orientation.
    y0, y1 = line.bbox[1], line.bbox[3]
    if not (y1 <= TOP_BAND or y0 >= height - BOTTOM_BAND):
        return False
    text = "".join(ch for ch in line.text if ch >= " ").strip()
    return any(rx.match(text) for rx in HEADER_FOOTER_PATTERNS)


def _is_blue(color: int) -> bool:
    """True for the Texas-change blues and their antialiased blends.

    Values seen in the manual: #005cab (most of them), #0000ff, #1e5e9e,
    #1057a8, #0056a9, and blends around them (#005caa, #0d5dab, #1159a7,
    #3853a4, ...). The blue channel dominates the red and green channels.
    """
    r = (color >> 16) & 0xFF
    g = (color >> 8) & 0xFF
    b = color & 0xFF
    return b >= 0x80 and b > r + 0x40 and b > g + 0x20


def load_page(doc: pymupdf.Document, index: int) -> Page:
    """Load one page: kept lines in reading order, headers/footers in removed.

    Spans carry their characters' boxes so that strike-through detection can
    split them; a span is wholly struck or wholly live.
    """
    page = doc[index]
    drawings = page.get_drawings()
    lines: list[Line] = []
    removed: list[Line] = []
    for block in page.get_text("rawdict")["blocks"]:
        for ln in block.get("lines", []):
            line = _line_from_dict(ln)
            if not line.text.strip():
                continue
            (removed if _is_header_footer(line, page.rect.height) else lines).append(line)
    _mark_struck(lines, _strike_candidates(drawings), _fill_rects(drawings))
    return Page(
        index=index,
        label=page.get_label(),
        width=float(page.rect.width),
        height=float(page.rect.height),
        lines=lines,
        removed=removed,
        revision_bars=_revision_bars(page, drawings),
    )
