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


@dataclass
class Line:
    spans: list[Span]
    bbox: tuple[float, float, float, float]
    text: str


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


def _revision_bar_rects(page: pymupdf.Page) -> list[pymupdf.Rect]:
    labels = []
    for block in page.get_text("dict")["blocks"]:
        for ln in block.get("lines", []):
            bbox = ln["bbox"]
            text = "".join(sp["text"] for sp in ln["spans"])
            if text.replace(" ", "") == _REV_LABEL and _in_outer_margin(bbox[0], bbox[2]):
                labels.append(bbox)
    marks = []
    for drawing in page.get_drawings():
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


def _revision_bars(page: pymupdf.Page) -> list[tuple[float, float]]:
    return [(float(r.y0), float(r.y1)) for r in _revision_bar_rects(page)]


def _line_from_dict(ln: dict) -> Line:
    # Bold/italic come from the span flags: across all 1,304 pages they agree with
    # the font names, including "Bd"/"Hv" abbreviations the names do not reveal.
    spans = [
        Span(
            text=sp["text"],
            bbox=tuple(sp["bbox"]),
            font=sp["font"],
            size=float(sp["size"]),
            bold=bool(sp["flags"] & 16),
            italic=bool(sp["flags"] & 2),
            color=int(sp["color"]),
        )
        for sp in ln["spans"]
    ]
    return Line(spans=spans, bbox=tuple(ln["bbox"]), text="".join(sp.text for sp in spans))


def _is_header_footer(line: Line, height: float) -> bool:
    # Inverted bboxes (upside-down browser chrome) are handled: y1 is the top edge
    # and y0 the bottom edge in either orientation.
    y0, y1 = line.bbox[1], line.bbox[3]
    if not (y1 <= TOP_BAND or y0 >= height - BOTTOM_BAND):
        return False
    text = "".join(ch for ch in line.text if ch >= " ").strip()
    return any(rx.match(text) for rx in HEADER_FOOTER_PATTERNS)


def load_page(doc: pymupdf.Document, index: int) -> Page:
    """Load one page: kept lines in reading order, headers/footers in removed."""
    page = doc[index]
    lines: list[Line] = []
    removed: list[Line] = []
    for block in page.get_text("dict")["blocks"]:
        for ln in block.get("lines", []):
            line = _line_from_dict(ln)
            if not line.text.strip():
                continue
            (removed if _is_header_footer(line, page.rect.height) else lines).append(line)
    return Page(
        index=index,
        label=page.get_label(),
        width=float(page.rect.width),
        height=float(page.rect.height),
        lines=lines,
        removed=removed,
        revision_bars=_revision_bars(page),
    )
