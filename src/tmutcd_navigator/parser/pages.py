"""Page model: one PDF page as lines of styled spans, with page furniture set aside (not lost).

Text is kept exactly as PyMuPDF gives it; `normalize_text` is applied later by callers, and every
rule it applies is listed in `NORMALIZATIONS`.
"""

import re
from dataclasses import dataclass, field
from os import PathLike

import pymupdf

type BBox = tuple[float, float, float, float]

# Bands, in points from the page edges (every page is 612 x 792). Found by printing every line with
# its bbox on index 128 (label 87) and the revised 4L.02 pages (index 866-868), then over all pages:
# running headers lie within y 10.2-27.6 and body text starts at y >= 37.7.
HEADER_BAND = 32.0
# Running footers start at y >= 752.5 (height - 39.5); the lowest body line before them ends at
# y ~ 751, but a few figure footnotes reach y 782, so the band alone never decides.
FOOTER_BAND = 42.0
# Margin "Rev. 1" labels sit at x <= 27.3 or x >= 579.7, revision bars at x 30-44 or 566-582; the
# body column spans x 54-561.
MARGIN_BAND = 50.0

# Lines whose centres are this close (points) form one visual row, ordered left to right.
ROW_TOLERANCE = 3.0

# Revision bars are dark 1 pt stroked vertical lines. Texas-content bars (Section 1A.04A, Par. 6)
# are ~4 pt wide, table borders 0.5-0.7 pt, so the width range separates them.
REVISION_BAR_WIDTH = (0.8, 1.5)
REVISION_BAR_MIN_HEIGHT = 5.0

# Strike-through lines mark federal text that Texas deleted. Measured over the whole manual (PDF
# pages 58 and 141 first): every strike is a stroked, single-segment horizontal line in the body
# text colour #231F20, 0.54 pt wide in the table of contents and 1.05-1.26 pt in the body, that
# crosses its characters at 50-52 % of their box height from the top. Underlines (the Section
# 2B.24 title, dark and blue) sit at 88 %, below the band.
STRIKE_BAND = (0.30, 0.75)
STRIKE_WIDTH = (0.4, 1.5)
# A strike runs over text from end to end: the characters under it cover at least this share of
# its length. Figure lines that cross a label are mostly empty space: without this test 18,669
# lines pass, with it 112, all of them strikes.
STRIKE_MIN_COVER = 0.8

_MONTH_YEAR = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November"
    r"|December) \d{4}"
)
_EDITION = r"TMUTCD \d{4}(?: Revision \d+)?"

# (name, pattern) for running headers and footers; each must match the whole line, and only a line
# inside the header or footer band is tested.
RUNNING_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("edition", re.compile(rf"(?:{_MONTH_YEAR} )?{_EDITION}")),
    ("page number", re.compile(r"Page (?:\d+|TC-\d+|[ivxlcdm]+)")),
    ("issue date", re.compile(_MONTH_YEAR)),
    ("section range", re.compile(r"Sect\s*\.?\s*\d+[A-Z]\S*\s+to\s+(?:Sect\.\s*)?\d+[A-Z]\S*")),
    ("table of contents footer", re.compile(r"Table of Contents")),
    ("draft notice", re.compile(r"REVISION \d+ FINAL DRAFT FOR PUBLIC COMMENTS")),
    # Appendix B is a browser printout of the FHWA Known Errors page.
    ("printout timestamp", re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}, \d{1,2}:\d{2} [AP]M")),
    ("printout title", re.compile(r"MUTCD .*Known Errors.* - FHWA - MUTCD")),
    ("printout address", re.compile(r"https?://\S+")),
    ("printout page count", re.compile(r"\d+/\d+")),
]

# (name, pattern) for labels in the side margins, tested only on lines outside the body column.
MARGIN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("revision label", re.compile(r"Rev\. ?\d+")),
]

# (name, pattern, replacement), applied in order by `normalize_text`. Patterns are regular
# expressions, written with escapes so no invisible character hides in the source.
NORMALIZATIONS: list[tuple[str, str, str]] = [
    ("control characters removed", r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", ""),
    # PyMuPDF emits one space per extra letter inside a broken ligature's glyph box, so "Traffic"
    # comes out as "Tra\ufb03  c" and "Buffer" as "Bu\ufb00 er".
    (
        "broken ligature ffi/ffl: two phantom spaces removed before a lowercase, hyphen or space",
        r"(?<=[\ufb03\ufb04])  (?=[a-z\- ])",
        "",
    ),
    (
        "broken ligature ff/fi/fl: one phantom space removed before a lowercase, hyphen or space",
        r"(?<=[\ufb00-\ufb02]) (?=[a-z\- ])",
        "",
    ),
    ("ligature ff (U+FB00) -> ff", r"\ufb00", "ff"),
    ("ligature fi (U+FB01) -> fi", r"\ufb01", "fi"),
    ("ligature fl (U+FB02) -> fl", r"\ufb02", "fl"),
    ("ligature ffi (U+FB03) -> ffi", r"\ufb03", "ffi"),
    ("ligature ffl (U+FB04) -> ffl", r"\ufb04", "ffl"),
    ("soft hyphen (U+00AD) removed", r"\u00ad", ""),
    ("no-break space (U+00A0) -> space", r"\u00a0", " "),
    (
        "en, em, thin and hair spaces (U+2002/2003/2009/200A) -> space",
        r"[\u2002\u2003\u2009\u200a]",
        " ",
    ),
    ("non-breaking hyphen (U+2011) -> hyphen", r"\u2011", "-"),
]

_COMPILED_NORMALIZATIONS = [(re.compile(p), r) for _, p, r in NORMALIZATIONS]

# PyMuPDF's span flags carry bold/italic for every body font; two figure fonts (Arial-Black,
# HelveticaNeueLTPro-Bd) are bold by name only.
_BOLD_NAME = re.compile(r"bold|black|heavy|-bd$|-hv$", re.IGNORECASE)
_ITALIC_NAME = re.compile(r"ital|oblique", re.IGNORECASE)

# Raw text: keep ligatures and whitespace as drawn, clip to the page, skip images.
_TEXT_FLAGS = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class Span:
    """A run of text in one font, size and colour."""

    text: str
    bbox: BBox
    font: str
    size: float
    bold: bool
    italic: bool
    color: int  # sRGB as PyMuPDF gives it, e.g. 0x231F20
    struck: bool = False  # printed with a line through it: deleted text, not in force


@dataclass
class Line:
    """One line as PyMuPDF gives it; `text` is its spans' raw text joined, struck text included."""

    spans: list[Span]
    bbox: BBox
    text: str

    @property
    def live_text(self) -> str:
        """The line's text without its struck spans."""
        return "".join(s.text for s in self.spans if not s.struck)


@dataclass
class Page:
    """One page: body lines in reading order, and the page furniture moved to `removed`."""

    index: int  # 0-based PDF page index
    label: str  # printed page label, e.g. "87", "iii", "TC-26"
    width: float
    height: float
    lines: list[Line]
    removed: list[Line]  # running headers, footers and margin revision labels
    revision_bars: list[tuple[float, float]]  # (y0, y1) of each margin revision bar
    strikes: list[BBox] = field(default_factory=list)  # strike-through lines, as thin boxes


def open_manual(path: str | PathLike[str]) -> pymupdf.Document:
    """Open the manual PDF."""
    return pymupdf.open(path)


def load_page(doc: pymupdf.Document, index: int, *, visible_text: bool = False) -> Page:
    """Load page `index` (0-based) as styled lines, with headers and footers set aside.

    `visible_text=True` reads the text drawn inside an /ActualText marker instead of the marker
    (a single space that hides, for example, a few figure captions from the default extraction).
    """
    pdf_page = doc[index]
    width, height = pdf_page.rect.width, pdf_page.rect.height
    drawings = pdf_page.get_drawings()
    flags = _TEXT_FLAGS | pymupdf.TEXT_IGNORE_ACTUALTEXT if visible_text else _TEXT_FLAGS
    blocks = pdf_page.get_text("rawdict", flags=flags)["blocks"]
    strikes = _strikes(drawings, blocks)
    lines: list[Line] = []
    removed: list[Line] = []
    for line in _reading_order(_extract_lines(blocks, strikes)):
        (removed if _is_furniture(line, width, height) else lines).append(line)
    return Page(
        index=index,
        label=pdf_page.get_label(),
        width=width,
        height=height,
        lines=lines,
        removed=removed,
        revision_bars=[(y0, y1) for _, y0, _, y1 in _revision_bars(drawings, width)],
        strikes=strikes,
    )


def revision_bar_rects(pdf_page: pymupdf.Page) -> list[BBox]:
    """The revision bars in the side margins of a page, top to bottom, as (x0, y0, x1, y1)."""
    return _revision_bars(pdf_page.get_drawings(), pdf_page.rect.width)


def strike_rects(pdf_page: pymupdf.Page) -> list[BBox]:
    """The strike-through lines of a page, top to bottom, as thin (x0, y0, x1, y1) boxes."""
    blocks = pdf_page.get_text("rawdict", flags=_TEXT_FLAGS)["blocks"]
    return _strikes(pdf_page.get_drawings(), blocks)


def is_struck(char_bbox: BBox, strikes: list[BBox]) -> bool:
    """Whether a character is struck: its x-centre lies under a strike that crosses its middle."""
    x0, y0, x1, y1 = char_bbox
    if y1 <= y0:
        return False
    xc = (x0 + x1) / 2
    for sx0, sy0, sx1, sy1 in strikes:
        if sx0 <= xc <= sx1:
            fraction = ((sy0 + sy1) / 2 - y0) / (y1 - y0)
            if STRIKE_BAND[0] <= fraction <= STRIKE_BAND[1]:
                return True
    return False


def _revision_bars(drawings: list[dict], width: float) -> list[BBox]:
    filled = [d["rect"] for d in drawings if d.get("fill") is not None]
    bars: list[BBox] = []
    for d in drawings:
        if "s" not in d["type"] or len(d["items"]) != 1 or d["items"][0][0] != "l":
            continue
        color = d.get("color")
        stroke = d.get("width") or 0.0
        if color is None or max(color) > 0.5:
            continue
        if not REVISION_BAR_WIDTH[0] <= stroke <= REVISION_BAR_WIDTH[1]:
            continue
        p1, p2 = d["items"][0][1], d["items"][0][2]
        if abs(p1.x - p2.x) > 0.5:
            continue
        x = (p1.x + p2.x) / 2
        y0, y1 = sorted((p1.y, p2.y))
        if y1 - y0 < REVISION_BAR_MIN_HEIGHT:
            continue
        if not (0 <= x <= MARGIN_BAND or width - MARGIN_BAND <= x <= width):
            continue
        # A line along the edge of a filled shape is part of a figure (e.g. a signal head).
        if any(
            (abs(r.x0 - x) <= 1 or abs(r.x1 - x) <= 1) and r.y0 < y1 and r.y1 > y0 for r in filled
        ):
            continue
        bars.append((x - stroke / 2, y0, x + stroke / 2, y1))
    return sorted(bars, key=lambda b: (b[1], b[0]))


def normalize_text(s: str) -> str:
    """Apply every rule in `NORMALIZATIONS`, in order."""
    for pattern, replacement in _COMPILED_NORMALIZATIONS:
        s = pattern.sub(replacement, s)
    return s


def _strikes(drawings: list[dict], blocks: list[dict]) -> list[BBox]:
    """Strike-through lines: thin dark or blue horizontal strokes over the middle of text."""
    candidates: list[BBox] = []
    for d in drawings:
        if d["type"] != "s" or len(d["items"]) != 1 or d["items"][0][0] != "l":
            continue
        color = d.get("color")
        stroke = d.get("width") or 0.0
        if color is None or not STRIKE_WIDTH[0] <= stroke <= STRIKE_WIDTH[1]:
            continue
        if not (max(color) <= 0.5 or is_blue(_rgb(color))):
            continue
        p1, p2 = d["items"][0][1], d["items"][0][2]
        if abs(p1.y - p2.y) > 0.5 or abs(p1.x - p2.x) < 2.0:
            continue
        y = (p1.y + p2.y) / 2
        candidates.append((min(p1.x, p2.x), y - stroke / 2, max(p1.x, p2.x), y + stroke / 2))
    if not candidates:
        return []
    lines = [line for block in blocks for line in block.get("lines", [])]
    strikes = []
    for strike in candidates:
        x0, sy0, x1, sy1 = strike
        y = (sy0 + sy1) / 2
        under: list[tuple[float, float]] = []
        for line in lines:
            lx0, ly0, lx1, ly1 = line["bbox"]
            if not (ly0 < y < ly1 and lx0 < x1 and lx1 > x0):
                continue
            for span in line["spans"]:
                for ch in span["chars"]:
                    b = ch["bbox"]
                    if is_struck(b, [strike]):
                        under.append((max(b[0], x0), min(b[2], x1)))
        under.sort()
        covered, reach = 0.0, x0
        for a, b in under:
            if b > reach:
                covered += b - max(a, reach)
                reach = b
        if covered >= STRIKE_MIN_COVER * (x1 - x0):
            strikes.append(strike)
    return sorted(strikes, key=lambda b: (b[1], b[0]))


def is_blue(color: int) -> bool:
    """Whether an sRGB colour is one of the Texas blues: blue clearly dominates red and green."""
    r, g, b = (color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF
    return b >= 0x80 and b - r >= 0x50 and b - g >= 0x30


def _rgb(color: tuple[float, ...]) -> int:
    """A PyMuPDF drawing colour (0-1 floats, RGB or grey) as a 0xRRGGBB integer."""
    if len(color) == 1:
        color = color * 3
    if len(color) != 3:
        return 0
    r, g, b = (round(max(0.0, min(1.0, c)) * 255) for c in color)
    return (r << 16) | (g << 8) | b


def _extract_lines(blocks: list[dict], strikes: list[BBox]) -> list[Line]:
    lines: list[Line] = []
    for block in blocks:
        for raw in block.get("lines", []):
            spans = [piece for s in raw["spans"] for piece in _spans(s, strikes)]
            text = "".join(s.text for s in spans)
            if not text.strip():
                continue
            lines.append(Line(spans=spans, bbox=tuple(raw["bbox"]), text=text))
    return lines


def _spans(raw: dict, strikes: list[BBox]) -> list[Span]:
    """One raw span as Spans, split where a strike starts or ends: each is wholly struck or not."""
    font, flags = raw["font"], raw["flags"]
    chars = raw["chars"]

    def span(text: str, bbox: BBox, struck: bool) -> Span:
        return Span(
            text=text,
            bbox=bbox,
            font=font,
            size=raw["size"],
            bold=bool(flags & pymupdf.TEXT_FONT_BOLD) or bool(_BOLD_NAME.search(font)),
            italic=bool(flags & pymupdf.TEXT_FONT_ITALIC) or bool(_ITALIC_NAME.search(font)),
            color=raw["color"],
            struck=struck,
        )

    text = "".join(ch["c"] for ch in chars)
    bbox = tuple(raw["bbox"])
    marks = [bool(strikes) and is_struck(tuple(ch["bbox"]), strikes) for ch in chars]
    if not any(marks):
        return [span(text, bbox, False)]
    if all(marks):
        return [span(text, bbox, True)]
    pieces: list[Span] = []
    start = 0
    for i in range(1, len(chars) + 1):
        if i == len(chars) or marks[i] != marks[start]:
            group = chars[start:i]
            x0 = group[0]["bbox"][0] if start else bbox[0]
            x1 = group[-1]["bbox"][2] if i < len(chars) else bbox[2]
            piece = "".join(ch["c"] for ch in group)
            pieces.append(span(piece, (x0, bbox[1], x1, bbox[3]), marks[start]))
            start = i
    return pieces


def _reading_order(lines: list[Line]) -> list[Line]:
    """Top to bottom by row, left to right within a row."""

    def centre(line: Line) -> float:
        return (line.bbox[1] + line.bbox[3]) / 2

    rows: list[tuple[float, list[Line]]] = []
    for line in sorted(lines, key=lambda ln: (centre(ln), ln.bbox[0])):
        if rows and centre(line) - rows[-1][0] <= ROW_TOLERANCE:
            rows[-1][1].append(line)
        else:
            rows.append((centre(line), [line]))
    return [line for _, row in rows for line in sorted(row, key=lambda ln: ln.bbox[0])]


def _is_furniture(line: Line, width: float, height: float) -> bool:
    """A running header/footer or margin label: inside its band and matching a pattern."""
    x0, y0, x1, y1 = line.bbox
    text = _CONTROL.sub("", line.text).strip()
    if y1 <= HEADER_BAND or y0 >= height - FOOTER_BAND:
        if any(p.fullmatch(text) for _, p in RUNNING_PATTERNS):
            return True
    if x1 <= MARGIN_BAND or x0 >= width - MARGIN_BAND:
        return any(p.fullmatch(text) for _, p in MARGIN_PATTERNS)
    return False
