"""Tables: every table sheet of the manual as one citable unit with exact cells.

PyMuPDF's `find_tables` draws the grid; the text is read here, character by character, so that
footnote markers, struck text and Texas blue are seen. Each character goes to the cell whose box
holds its centre; a cell's lines are joined in reading order (horizontal or rotated). Footnote
markers (smaller, raised digits glued to a cell's text, e.g. "Delineators5") are taken out of the
cell text by their size and baseline and kept on the row; struck text is kept on the row's
`struck` list. Notes printed directly under the grid belong to the sheet.

Every sheet is checked: the words printed inside its region (grid and notes, less the caption)
must equal the words of its cells, notes, footnote markers and struck text, as multisets.
`tables-status.json` records the result for every table sheet in the inventory; a sheet that
fails is reported and gets no unit.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

from tmutcd_navigator.parser.accounting import PageLines
from tmutcd_navigator.parser.ids import table_id
from tmutcd_navigator.parser.inventory import InventoryItem
from tmutcd_navigator.parser.pages import Page, is_blue, is_struck, load_page, normalize_text
from tmutcd_navigator.parser.paragraphs import REVISION_MIN_OVERLAP
from tmutcd_navigator.parser.sentences import find_refs
from tmutcd_navigator.parser.structure import Section
from tmutcd_navigator.parser.table_recipes import RECIPES, Recipe, recipe_for
from tmutcd_navigator.parser.units import BBox, Flags, Region, Unit
from tmutcd_navigator.parser.verify import chars

# Text is read with /ActualText ignored: a figure's /ActualText marker (a single space) would
# otherwise stand in for the text drawn under it. In every table region the visible text equals
# the default text after `normalize_text` (the only difference, on PDF page 1121, is U+2011 for
# "-"), so the page model and the line accounting keep the default text and the lossless check
# compares the two.
VISIBLE_FLAGS = (pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES) | (
    pymupdf.TEXT_IGNORE_ACTUALTEXT
)
WORD_FLAGS = pymupdf.TEXTFLAGS_WORDS | pymupdf.TEXT_IGNORE_ACTUALTEXT

# Footnote markers, measured over every table page: set at 0.61-0.62 of the size of the text they
# follow (4.6 pt after 7.5 pt, 5.6 pt after 9 pt, 7.4 pt after 12 pt) with the baseline raised
# by 0.33 of that size (2.47, 2.97, 3.96 pt). Text at full size on its own baseline is not one.
SUPERSCRIPT_MAX_RATIO = 0.75
SUPERSCRIPT_MIN_RAISE = 0.2
# Lines of one cell whose centres are this close (points, across the text direction) form one
# visual line; pieces of one visual line further apart than SPACE_MIN_GAP get a space.
ROW_TOLERANCE = 3.0
SPACE_MIN_GAP = 1.5
# Table notes are set at 7-8 pt (labels of other table blocks at 8.5-9 pt, body text at 9.8 pt or
# more). The first line starts 1.5-22 pt under the grid (1.5 under Table 2B-1, 9 under 2A-2, 22
# under 2E-5); the lines of the notes then stand at most NOTE_MAX_GAP apart.
NOTE_MAX_SIZE = 8.25
NOTE_MAX_FIRST_GAP = 24.0
NOTE_MAX_GAP = 8.0
# A table found by `find_tables` belongs to a caption when it overlaps the inventory's table box
# by this share (intersection over union), or else lies at most CAPTION_MAX_GAP points from it.
TABLE_MATCH_MIN_IOU = 0.5
CAPTION_MAX_GAP = 40.0
# Leading rows are header rows when their usual (most common) type size is at least this much
# larger (points) than the body rows' usual size: 9 pt headings over 7.5 pt rows.
HEADER_MIN_SIZE_STEP = 0.5
# Grid checks, measured over every sheet the default reads. Inside one cell, consecutive characters
# of a line stand less than CELL_MAX_GAP times the type size apart (gaps of 5 to 18 times mark a
# missed column border, Tables 2A-5, 2E-5, 2N-1), and a wrapped cell's lines overlap (7.5 pt type
# on a 9 pt pitch, boxes 10.7 pt tall). A gap of more than BAND_MIN_GAP points that runs across two
# cells of a row, with text of both cells above and below it, separates two rows the grid merged:
# about 4 pt where rows are told apart by shading only (Tables 1D-1, 2E-5).
CELL_MAX_GAP = 3.0
BAND_MIN_GAP = 1.0

# Sign designations as the tables print them: R8-1, R1-2aP, W11-15P, M1-5PT, SW16-2aP, EM-1, and
# the Texas D71 series (D71-PT).
SIGN_CODE = re.compile(r"[A-Z]{1,4}\d{0,3}-(?:\d{1,3}[A-Za-z]{0,4}|[A-Z]{2,3})")
_DESIGNATION = re.compile(r"designation", re.IGNORECASE)
# A note starts at a marker: asterisks, "1." or "1 ", "a.", "Note:" / "Notes:" or a dagger.
_NOTE_START = re.compile(r"\s*(?:\*+|\d{1,2}[.)]?(?=\s)|Notes?:|[a-z][.)](?=\s)|[\u2020\u2021#])")
# Characters after which a word may continue on the next line without a space, as in paragraphs.
_JOIN_TIGHT = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212/"
_TOKEN_BREAK = re.compile(r"(?<=[-\u2010-\u2015\u2212/])(?=\S)")
_WHITESPACE = re.compile(r"\s+")


class TableError(Exception):
    """A table sheet that cannot be extracted at all (no grid found, nothing inside it)."""


@dataclass
class Char:
    """One character of the page with what the table reader needs to know about it."""

    c: str
    bbox: BBox
    origin: tuple[float, float]
    size: float
    color: int
    line: int  # the index of its PyMuPDF line on the page
    line_bbox: BBox
    direction: tuple[float, float] = (1.0, 0.0)
    struck: bool = False
    superscript: bool = False

    @property
    def centre(self) -> tuple[float, float]:
        return ((self.bbox[0] + self.bbox[2]) / 2, (self.bbox[1] + self.bbox[3]) / 2)


@dataclass
class Cell:
    """The text of one cell (or note): live text, struck fragments, footnote markers, blues."""

    text: str = ""
    struck: list[str] = field(default_factory=list)
    footnotes: list[str] = field(default_factory=list)
    colors: list[str] = field(default_factory=list)  # Texas blues seen, "#005cab"

    @property
    def empty(self) -> bool:
        return not (self.text or self.struck or self.footnotes)


@dataclass
class SheetResult:
    """One table sheet of the inventory: its unit when it passed, and the check's verdict."""

    item: InventoryItem
    unit: Unit | None
    status: str  # "pass", "fail" or "deleted"
    reasons: list[str]
    rows: int = 0
    cols: int = 0
    region: BBox | None = None  # grid, a title above it and notes under it; None without a grid

    def to_json(self) -> dict:
        return {
            "status": self.status,
            "reasons": self.reasons,
            "rows": self.rows,
            "cols": self.cols,
            "pdf_page": self.item.pdf_page,
            "bbox": None if self.region is None else [round(v, 2) for v in self.region],
        }


# Reading characters


def page_chars(pdf_page: pymupdf.Page, strikes: list[BBox]) -> list[Char]:
    """Every character of the page (visible text), with superscripts and struck text marked."""
    out: list[Char] = []
    n = 0
    for block in pdf_page.get_text("rawdict", flags=VISIBLE_FLAGS)["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            visible = [s for s in spans if any(ch["c"].strip() for ch in s["chars"])]
            ref = max(visible, key=lambda s: s["size"]) if visible else None
            ref_origin = (
                next(ch["origin"] for ch in ref["chars"] if ch["c"].strip()) if ref else None
            )
            dx, dy = line["dir"]
            for span in spans:
                small = ref is not None and span["size"] <= SUPERSCRIPT_MAX_RATIO * ref["size"]
                for ch in span["chars"]:
                    superscript = False
                    if small and ch["c"].strip():
                        # Distance of the baseline above the reference baseline, measured along
                        # the line's "up" direction (dy, -dx), so rotated text works too.
                        ox, oy = ch["origin"]
                        rx, ry = ref_origin
                        rise = (ox - rx) * dy - (oy - ry) * dx
                        superscript = rise >= SUPERSCRIPT_MIN_RAISE * ref["size"]
                    bbox = tuple(ch["bbox"])
                    out.append(
                        Char(
                            c=ch["c"],
                            bbox=bbox,
                            origin=tuple(ch["origin"]),
                            size=span["size"],
                            color=span["color"],
                            line=n,
                            line_bbox=tuple(line["bbox"]),
                            direction=(dx, dy),
                            struck=bool(strikes) and is_struck(bbox, strikes),
                            superscript=superscript,
                        )
                    )
            n += 1
    return out


def assemble(chars: list[Char], keep_superscripts: bool = False) -> Cell:
    """The text of a cell from its characters: lines in reading order, footnote markers and
    struck fragments taken out (`keep_superscripts` leaves superscripts in the text, as notes
    print them)."""
    if not chars:
        return Cell()
    lines: dict[int, list[Char]] = {}
    for ch in chars:
        lines.setdefault(ch.line, []).append(ch)
    visual = _visual_lines(list(lines.values()))
    # (character, kind): kind is "live", "struck", "sup" or "space" (a joint between pieces).
    seq: list[tuple[str, str]] = []
    for k, pieces in enumerate(visual):
        if k and seq:
            last = _last_visible(seq)
            spaced = len(last) >= 2 and last[-1] == "-" and last[-2] == " "
            tight = bool(last) and last[-1] in _JOIN_TIGHT and not spaced
            if tight or last[-1:] == "\u00ad":
                # The word goes on: no space, and none of the line's trailing spaces.
                while seq and seq[-1][1] == "space":
                    seq.pop()
            else:
                seq.append((" ", "space"))
        prev: list[Char] | None = None
        for piece in pieces:
            if prev is not None and _gap(prev, piece) >= SPACE_MIN_GAP:
                seq.append((" ", "space"))
            for ch in piece:
                if not ch.c.strip():
                    kind = "space"
                elif ch.superscript and not keep_superscripts:
                    kind = "sup"
                elif ch.struck:
                    kind = "struck"
                else:
                    kind = "live"
                seq.append((ch.c, kind))
            prev = piece
    colors = sorted(
        {f"#{ch.color:06x}" for ch in chars if ch.c.strip() and not ch.struck and is_blue(ch.color)}
    )
    live = "".join(c if kind in ("live", "space") else " " for c, kind in seq)
    return Cell(
        text=_clean(normalize_text(live)),
        struck=_runs(seq, "struck"),
        footnotes=_runs(seq, "sup"),
        colors=colors,
    )


def _visual_lines(groups: list[list[Char]]) -> list[list[list[Char]]]:
    """PyMuPDF lines grouped into visual lines, first to last across the text direction (top to
    bottom for horizontal text, left to right for text rotated to run upwards), each as its
    pieces in reading order."""
    direction = Counter(g[0].direction for g in groups).most_common(1)[0][0]

    def across(g: list[Char]) -> float:
        lo, hi = _project(g[0].line_bbox, (-direction[1], direction[0]))
        return (lo + hi) / 2

    def along(g: list[Char]) -> float:
        return min(_project(ch.bbox, direction)[0] for ch in g)

    rows: list[tuple[float, list[list[Char]]]] = []
    for g in sorted(groups, key=lambda g: (across(g), along(g))):
        if rows and across(g) - rows[-1][0] <= ROW_TOLERANCE:
            rows[-1][1].append(g)
        else:
            rows.append((across(g), [g]))
    return [sorted(pieces, key=along) for _, pieces in rows]


def _project(bbox: BBox, axis: tuple[float, float]) -> tuple[float, float]:
    """The interval a box covers along an axis (a unit vector)."""
    ax, ay = axis
    xs = sorted((bbox[0] * ax, bbox[2] * ax))
    ys = sorted((bbox[1] * ay, bbox[3] * ay))
    return xs[0] + ys[0], xs[1] + ys[1]


def _gap(a: list[Char], b: list[Char]) -> float:
    """The gap between two pieces of one visual line, along the text."""
    direction = a[0].direction
    end = max(_project(ch.bbox, direction)[1] for ch in a)
    start = min(_project(ch.bbox, direction)[0] for ch in b)
    return start - end


def _last_visible(seq: list[tuple[str, str]]) -> str:
    """The text of `seq` without trailing joints, as printed (struck and superscripts too)."""
    text = "".join(c for c, _ in seq).rstrip()
    return text


def _runs(seq: list[tuple[str, str]], kind: str) -> list[str]:
    """The runs of characters of one kind, in order (a space inside a run is kept)."""
    out: list[str] = []
    run: list[str] = []
    pending_space = False
    for c, k in seq:
        if k == kind:
            if pending_space and run:
                run.append(" ")
            run.append(c)
            pending_space = False
        elif k == "space" and run:
            pending_space = True
        else:
            if run:
                out.append(_clean(normalize_text("".join(run))))
            run, pending_space = [], False
    if run:
        out.append(_clean(normalize_text("".join(run))))
    return [r for r in out if r]


def _clean(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


# Extracting a sheet


@dataclass
class _PageData:
    page: Page  # visible text, with strikes and revision bars
    chars: list[Char]
    tables: dict[str, list] = field(default_factory=dict)  # recipe cache key -> found tables


class SheetCache:
    """Pages already read, so sheets that share a page read it once."""

    def __init__(self) -> None:
        self._pages: dict[int, _PageData] = {}
        # Page index -> the table boxes the inventory paired with captions on that page.
        self.claimed: dict[int, list[BBox | None]] = {}

    def get(self, doc: pymupdf.Document, index: int) -> _PageData:
        if index not in self._pages:
            page = load_page(doc, index, visible_text=True)
            self._pages[index] = _PageData(page, page_chars(doc[index], page.strikes))
        return self._pages[index]

    def tables(self, doc: pymupdf.Document, index: int, recipe: Recipe) -> list:
        data = self.get(doc, index)
        key = recipe.cache_key()
        if key not in data.tables:
            data.tables[key] = list(doc[index].find_tables(**recipe.find_kwargs()).tables)
        return data.tables[key]


@dataclass
class _Sheet:
    """A sheet as read, before it becomes a unit."""

    header_rows: list[list[Cell]]
    rows: list[list[Cell]]
    row_boxes: list[BBox]
    notes: list[Cell]
    grid: BBox
    region: BBox
    stray: list[Char]
    note_boxes: list[BBox]
    problems: list[str] = field(default_factory=list)


def extract_table_sheet(
    doc: pymupdf.Document,
    item: InventoryItem,
    recipe: Recipe | None = None,
    sections: list[Section] | None = None,
    cache: SheetCache | None = None,
) -> Unit:
    """One table sheet as a unit: header rows, rows (keyed by sign designation or row number)
    with their boxes, footnote markers and struck text, and the notes under the table.

    Raises TableError when no grid is found next to the caption. The unit is returned whatever
    the word check says: run `word_check` on it.
    """
    recipe = recipe or recipe_for(item.number)
    cache = cache or SheetCache()
    sheet = _read_sheet(doc, item, recipe, cache)
    return _unit(item, sheet, recipe, sections, cache.get(doc, item.pdf_page - 1).page)


def _read_sheet(
    doc: pymupdf.Document, item: InventoryItem, recipe: Recipe, cache: SheetCache
) -> _Sheet:
    index = item.pdf_page - 1
    data = cache.get(doc, index)
    tables = cache.tables(doc, index, recipe)
    table = _locate(tables, item)
    if table is None:
        raise TableError(
            f"no table found next to the caption (find_tables, strategy {recipe.strategy!r})"
        )
    grid = tuple(table.bbox)
    caption = item.caption_bbox
    cells: list[tuple[int, int, BBox]] = [
        (i, j, tuple(c))
        for i, row in enumerate(table.rows)
        for j, c in enumerate(row.cells)
        if c is not None
    ]
    buckets: dict[tuple[int, int], list[Char]] = {}
    stray: list[Char] = []
    for ch in data.chars:
        x, y = ch.centre
        if not _contains(grid, x, y) or (caption and _contains(caption, x, y)):
            continue
        for i, j, box in cells:
            if _contains(box, x, y):
                buckets.setdefault((i, j), []).append(ch)
                break
        else:
            if ch.c.strip():
                stray.append(ch)
    n_rows, n_cols = len(table.rows), table.col_count
    grid_cells = [[assemble(buckets.get((i, j), [])) for j in range(n_cols)] for i in range(n_rows)]
    visible = [
        [ch for j in range(n_cols) for ch in buckets.get((i, j), []) if ch.c.strip()]
        for i in range(n_rows)
    ]
    sizes = [[ch.size for ch in row] for row in visible]
    rotated = [sum(ch.direction != (1.0, 0.0) for ch in row) * 2 > len(row) for row in visible]
    boxes = [_row_box(table, i) for i in range(n_rows)]

    keep_rows = [
        i
        for i in range(n_rows)
        if not recipe.drop_empty_rows or any(not c.empty for c in grid_cells[i])
    ]
    keep_cols = [
        j
        for j in range(n_cols)
        if not recipe.drop_empty_columns or any(not grid_cells[i][j].empty for i in keep_rows)
    ]
    table_rows = [[grid_cells[i][j] for j in keep_cols] for i in keep_rows]
    if recipe.merge_split_columns:
        table_rows = merge_split_columns(table_rows)
    row_sizes = [sizes[i] for i in keep_rows]
    row_rotated = [rotated[i] for i in keep_rows]
    row_boxes = [boxes[i] for i in keep_rows]
    if not table_rows:
        raise TableError("the grid holds no text")
    n_header = recipe.header_rows
    if n_header is None:
        n_header = _header_count(row_sizes, row_rotated)

    title, title_boxes = _title(data, item, grid)
    if title is not None:
        table_rows.insert(0, [title] + [Cell() for _ in table_rows[0][1:]])
        row_boxes.insert(0, _union(title_boxes))
        n_header += 1
    others = [tuple(t.bbox) for t in tables if t is not table]
    notes, note_boxes = ([], [])
    if recipe.notes_below:
        notes, note_boxes = _notes(data, grid, item, others)
    region = _union([grid, *title_boxes, *note_boxes])
    problems = _layout_problems(table, buckets)
    problems += _other_blocks(tables, table, cache.claimed.get(index, [item.table_bbox]))
    problems += _text_below(data, grid, region, others)
    return _Sheet(
        header_rows=table_rows[:n_header],
        rows=table_rows[n_header:],
        row_boxes=row_boxes[n_header:],
        notes=notes,
        grid=grid,
        region=region,
        stray=stray,
        note_boxes=note_boxes,
        problems=problems,
    )


def merge_split_columns(rows: list[list[Cell]]) -> list[list[Cell]]:
    """Merge neighbouring columns that never both hold text in one row: one printed column the
    grid cut in two (a centred heading on one side of the cut, the left-aligned entries on the
    other, as in Table 1D-1)."""
    if not rows:
        return rows
    columns = [[row[j] for row in rows] for j in range(len(rows[0]))]
    merged = [columns[0]]
    for column in columns[1:]:
        last = merged[-1]
        if all(a.empty or b.empty for a, b in zip(last, column, strict=True)):
            merged[-1] = [b if a.empty else a for a, b in zip(last, column, strict=True)]
        else:
            merged.append(column)
    return [[column[i] for column in merged] for i in range(len(rows))]


def _layout_problems(table, buckets: dict[tuple[int, int], list[Char]]) -> list[str]:
    """Signs that the grid does not match the printed table: words of one cell standing far
    apart on one line (a column border missed), or a row whose cells hold text in separate bands
    with a gap across the whole row (a row border missed, as where rows are told apart by
    shading only)."""
    out: list[str] = []
    for i, row in enumerate(table.rows):
        bands: list[tuple[int, float, float]] = []  # (cell, top, bottom) of each visual line
        for j in range(len(row.cells)):
            chars = [
                ch
                for ch in buckets.get((i, j), [])
                if ch.c.strip() and not ch.superscript and ch.direction == (1.0, 0.0)
            ]
            if not chars:
                continue
            lines: dict[int, list[Char]] = {}
            for ch in chars:
                lines.setdefault(ch.line, []).append(ch)
            for pieces in _visual_lines(list(lines.values())):
                line = sorted((ch for piece in pieces for ch in piece), key=lambda ch: ch.bbox[0])
                size = max(ch.size for ch in line)
                for a, b in zip(line, line[1:], strict=False):
                    if b.bbox[0] - a.bbox[2] > CELL_MAX_GAP * size:
                        text = "".join(ch.c for ch in line)
                        out.append(
                            f"grid row {i + 1}: words of one cell stand far apart ({text!r}): "
                            "a column border may be missing"
                        )
                        break
                bands.append((j, min(ch.bbox[1] for ch in line), max(ch.bbox[3] for ch in line)))
        split = _split_cells(bands)
        if split:
            out.append(
                f"grid row {i + 1}: cells {split[0] + 1} and {split[1] + 1} hold text in separate "
                "bands at the same height: a row border may be missing"
            )
    return out


def _split_cells(bands: list[tuple[int, float, float]]) -> tuple[int, int] | None:
    """Two cells of a row whose lines leave a common gap with text of both above and below it:
    two rows the grid merged. A gap in one cell only (paragraphs inside a cell) is fine."""
    cells = sorted({c for c, _, _ in bands})
    for a in cells:
        for b in cells:
            if b <= a:
                continue
            pair = sorted((x for x in bands if x[0] in (a, b)), key=lambda x: x[1])
            bottom = pair[0][2]
            for k in range(1, len(pair)):
                top = pair[k][1]
                if top - bottom > BAND_MIN_GAP:
                    above = {c for c, _, _ in pair[:k]}
                    below = {c for c, _, _ in pair[k:]}
                    if above == below == {a, b}:
                        return a, b
                bottom = max(bottom, pair[k][2])
    return None


def _title(data: _PageData, item: InventoryItem, grid: BBox) -> tuple[Cell | None, list[BBox]]:
    """A title printed between the caption and the grid ("General Abbreviations", "A -
    Post-Mounted Signs"): it heads the table, so it becomes its first header row."""
    if item.caption_bbox is None:
        return None, []
    cap = item.caption_bbox
    lo, hi = (grid[3], cap[1]) if item.caption_position == "below" else (cap[3], grid[1])
    lines = [
        ln
        for ln in data.page.lines
        if lo < _middle(ln.bbox)[1] < hi
        and _overlap_x(ln.bbox, grid) > 0
        and not _contains(cap, *_middle(ln.bbox))
    ]
    if not lines:
        return None, []
    keys = {_key(ln.bbox) for ln in lines}
    cell = assemble([ch for ch in data.chars if _key(ch.line_bbox) in keys])
    return cell, [ln.bbox for ln in lines]


def _other_blocks(tables: list, table, claimed: list[BBox | None]) -> list[str]:
    """Other table blocks on the page that no caption names: further parts of this table (the
    "Condition B" block of Table 4C-1), which the sheet would leave out."""
    out = []
    for other in tables:
        if other is table or other.row_count < 2 or other.col_count < 2:
            continue
        if any(b is not None and _iou(tuple(other.bbox), b) > 0 for b in claimed):
            continue
        box = ", ".join(f"{v:.0f}" for v in other.bbox)
        out.append(f"another table block on the page is not read ({box})")
    return out


def _text_below(data: _PageData, grid: BBox, region: BBox, others: list[BBox]) -> list[str]:
    """Note-sized text just under the sheet that the notes did not take."""
    lines = [
        ln
        for ln in data.page.lines
        if region[3] < _middle(ln.bbox)[1]
        and ln.bbox[1] - region[3] <= NOTE_MAX_FIRST_GAP
        and _overlap_x(ln.bbox, grid) > 0
        and _is_note_size(ln)
        and not any(_contains(b, *_middle(ln.bbox)) for b in others)
    ]
    if not lines:
        return []
    text = _clean(" ".join(normalize_text(ln.text) for ln in lines))
    return [f"small text under the table is not read: {text[:80]!r}"]


def _locate(tables: list, item: InventoryItem):
    """The table the caption names: the one the inventory paired with it, else the nearest one
    under it (or over it, for a caption printed below its table)."""
    if item.table_bbox is not None:
        best = max(tables, key=lambda t: _iou(tuple(t.bbox), item.table_bbox), default=None)
        if best is not None and _iou(tuple(best.bbox), item.table_bbox) >= TABLE_MATCH_MIN_IOU:
            return best
    if item.caption_bbox is None:
        return None
    cx0, cy0, cx1, cy1 = item.caption_bbox
    found = []
    for t in tables:
        x0, y0, x1, y1 = t.bbox
        if min(x1, cx1) - max(x0, cx0) <= 0:
            continue
        below, above = y0 - cy1, cy0 - y1
        gap = above if item.caption_position == "below" else below
        if -ROW_TOLERANCE <= gap <= CAPTION_MAX_GAP:
            found.append((gap, t))
    return min(found, key=lambda f: f[0])[1] if found else None


def _row_box(table, i: int) -> BBox:
    """A row's box: the table's width, and the height of its shortest cell (a cell merged down
    over the rows below would make it too tall)."""
    row = table.rows[i]
    cells = [c for c in row.cells if c is not None]
    x0, _, x1, _ = table.bbox
    if not cells:
        return (x0, row.bbox[1], x1, row.bbox[3])
    return (x0, min(c[1] for c in cells), x1, min(c[3] for c in cells))


def _header_count(row_sizes: list[list[float]], rotated: list[bool]) -> int:
    """Leading rows set mostly in larger type than the body rows, or rotated (column headings set
    upright, as in Table 2A-2); at least one when there are two rows or more."""
    if len(row_sizes) < 2:
        return 0
    body = Counter(round(s, 1) for sizes in row_sizes[len(row_sizes) // 2 :] for s in sizes)
    if not body:
        return 1
    body_size = body.most_common(1)[0][0]
    n = 0
    for sizes, upright in zip(row_sizes[:-1], rotated, strict=False):
        # The row's usual size: a Texas dash set at 10 pt in a 7.5 pt row does not make a header.
        size = Counter(round(s, 1) for s in sizes).most_common(1)[0][0] if sizes else 0.0
        if sizes and (size >= body_size + HEADER_MIN_SIZE_STEP or upright):
            n += 1
        else:
            break
    return max(n, 1)


def _notes(
    data: _PageData, grid: BBox, item: InventoryItem, others: list[BBox]
) -> tuple[list[Cell], list[BBox]]:
    """The notes printed right under the grid, one per marker ("*", "1.", "Notes:"), and the
    boxes of their lines."""
    bottom = grid[3]
    candidates = sorted(
        (
            ln
            for ln in data.page.lines
            if _middle(ln.bbox)[1] > bottom and _overlap_x(ln.bbox, grid) > 0
        ),
        key=lambda ln: (ln.bbox[1], ln.bbox[0]),
    )
    taken = []
    for ln in candidates:
        if ln.bbox[1] - bottom > (NOTE_MAX_GAP if taken else NOTE_MAX_FIRST_GAP):
            break
        if not _is_note_size(ln):
            break
        if any(_contains(b, *_middle(ln.bbox)) for b in others):
            break
        if item.caption_bbox and _contains(item.caption_bbox, *_middle(ln.bbox)):
            break
        taken.append(ln)
        bottom = max(bottom, ln.bbox[3])
    if not taken:
        return [], []
    by_line: dict[tuple, list[Char]] = {}
    for ch in data.chars:
        by_line.setdefault(_key(ch.line_bbox), []).append(ch)
    entries: list[list[Char]] = []
    for ln in taken:
        chars = by_line.get(_key(ln.bbox), [])
        first = next((ch for ch in chars if ch.c.strip()), None)
        starts = bool(_NOTE_START.match(normalize_text(ln.text))) or (
            first is not None and first.superscript
        )
        if starts or not entries:
            entries.append(list(chars))
        else:
            entries[-1].extend(chars)
    notes = [assemble(chars, keep_superscripts=True) for chars in entries]
    return [n for n in notes if not n.empty], [ln.bbox for ln in taken]


def _unit(
    item: InventoryItem,
    sheet: _Sheet,
    recipe: Recipe,
    sections: list[Section] | None,
    page: Page,
) -> Unit:
    number = item.number or ""
    sheet_no = item.sheet or 1
    header_texts = [[c.text for c in row] for row in sheet.header_rows]
    key_col = _key_column(recipe, header_texts)
    keys = _row_keys(sheet.rows, key_col)

    flags = Flags()
    struck: list[str] = []
    header_footnotes: list[str] = []
    for row in sheet.header_rows:
        for cell in row:
            header_footnotes += cell.footnotes
            struck += cell.struck
            _add_colors(flags, cell.colors)
    rows: list[dict] = []
    for cells, key, box in zip(sheet.rows, keys, sheet.row_boxes, strict=True):
        row_flags = Flags()
        row_struck: list[str] = []
        footnotes: list[str] = []
        for cell in cells:
            row_struck += cell.struck
            footnotes += cell.footnotes
            _add_colors(row_flags, cell.colors)
        row_flags.revised = _revised(page, box)
        live = any(c.text for c in cells)
        rows.append(
            {
                "key": key,
                "id": table_id(number, item.sheet, key),
                "cells": [c.text for c in cells],
                "spans": [Region(item.pdf_page, box).to_json()],
                "flags": row_flags.to_json(),
                "footnotes": footnotes,
                "struck": row_struck,
                "deleted": bool(row_struck) and not live,
            }
        )
        struck += row_struck
        flags.merge(row_flags)
    notes = []
    for note in sheet.notes:
        notes.append(note.text)
        struck += note.struck
        _add_colors(flags, note.colors)
    flags.revised |= _revised(page, sheet.region)

    lines = [" | ".join(row) for row in header_texts]
    lines += [" | ".join(row["cells"]) for row in rows]
    lines += notes
    text = "\n".join(lines)
    section = next((s for s in sections or [] if s.id == item.section), None)
    chapter = number.split("-")[0] if number else (item.section or "")[:2]
    return Unit(
        id=item.id or table_id(number, item.sheet),
        kind="table_sheet",
        part=section.part if section else int(chapter[0]),
        chapter=section.chapter if section else chapter,
        section=item.section,
        section_title=section.title if section else None,
        number=sheet_no,
        ptype=None,
        text=text,
        sentences=None,
        rows=rows,
        labels=None,
        caption=_caption_text(page, item),
        pdf_pages=[item.pdf_page],
        page_labels=[item.page_label],
        spans=[Region(item.pdf_page, sheet.region)],
        flags=flags,
        refs=find_refs(text),
        struck=struck,
        header_rows=header_texts,
        header_footnotes=header_footnotes,
        notes=notes,
    )


def _key_column(recipe: Recipe, header: list[list[str]]) -> int | None:
    if recipe.key_column != "auto":
        return recipe.key_column
    for row in header:
        for j, text in enumerate(row):
            if _DESIGNATION.search(text):
                return j
    return None


def _row_keys(rows: list[list[Cell]], key_col: int | None) -> list[str]:
    """Each row's key: its sign designation when the cell holds exactly one code that no other
    row of the sheet holds, else its 1-based row number."""
    codes: list[str | None] = []
    for cells in rows:
        text = cells[key_col].text if key_col is not None and key_col < len(cells) else ""
        codes.append(text if SIGN_CODE.fullmatch(text) else None)
    counts = Counter(c for c in codes if c)
    keys = []
    for n, code in enumerate(codes, start=1):
        key = code if code and counts[code] == 1 else str(n)
        try:
            table_id("1A-1", None, key)
        except ValueError:
            key = str(n)
        keys.append(key)
    return keys


def _add_colors(flags: Flags, colors: list[str]) -> None:
    if colors:
        flags.texas_change = True
        for color in colors:
            if color not in flags.texas_colors:
                flags.texas_colors.append(color)


def _revised(page: Page, box: BBox) -> bool:
    return any(
        min(box[3], y1) - max(box[1], y0) >= REVISION_MIN_OVERLAP for y0, y1 in page.revision_bars
    )


def _caption_text(page: Page, item: InventoryItem) -> str | None:
    if item.caption_bbox is None:
        return None
    lines = [
        ln
        for ln in page.lines
        if _contains(
            item.caption_bbox, (ln.bbox[0] + ln.bbox[2]) / 2, (ln.bbox[1] + ln.bbox[3]) / 2
        )
    ]
    return _clean(" ".join(normalize_text(ln.live_text) for ln in lines)) or None


# The word check


def tokens(text: str) -> list[str]:
    """The words of `text` for the word check: whitespace-split after `normalize_text`, and split
    after a hyphen, dash or slash (a word broken over two lines of a cell is joined without a
    space, so "Multi-" + "Lane" reads "Multi-Lane"). Dashes keep their own characters."""
    out: list[str] = []
    for word in normalize_text(text).split():
        out += [w for w in _TOKEN_BREAK.split(word) if w]
    return out


def unit_words(unit: Unit) -> Counter[str]:
    """The words a table unit holds: cells, header rows, notes, footnote markers, struck text."""
    words: Counter[str] = Counter()
    for text in unit.table_texts() + list(unit.struck):
        words.update(tokens(text))
    return words


def page_words(page: pymupdf.Page, bbox: BBox, exclude: list[BBox] | tuple = ()) -> Counter[str]:
    """The words printed inside `bbox` (by their centre), less those inside `exclude`."""
    words: Counter[str] = Counter()
    for x0, y0, x1, y1, text, *_ in page.get_text("words", flags=WORD_FLAGS):
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        if _contains(bbox, x, y) and not any(_contains(b, x, y) for b in exclude):
            words.update(tokens(text))
    return words


def word_check(
    page: pymupdf.Page, bbox: BBox, unit: Unit, exclude: list[BBox] | tuple = ()
) -> list[str]:
    """Differences between the words printed in `bbox` (less `exclude`, e.g. the caption) and
    the words of the unit, one line per differing word with its count; empty means they match.

    A footnote marker printed glued to a word ("Delineators5") is one word on the page and two in
    the unit; such a word matches when it splits into a word and a marker the unit holds.
    """
    printed = page_words(page, bbox, exclude)
    held = unit_words(unit)
    only_page, only_unit = printed - held, held - printed
    markers = Counter(
        m
        for m in list(unit.header_footnotes or [])
        + [m for row in unit.rows or [] for m in row.get("footnotes", [])]
    )
    for word in sorted(only_page, key=len, reverse=True):
        for _ in range(only_page[word]):
            split = _split_marker(word, markers, only_unit)
            if split is None:
                break
            for part in split:
                only_unit[part] -= 1
            only_page[word] -= 1
    only_page, only_unit = +only_page, +only_unit
    out = [f"on the page, not in the cells: {w!r} x{n}" for w, n in sorted(only_page.items())]
    out += [f"in the cells, not on the page: {w!r} x{n}" for w, n in sorted(only_unit.items())]
    return out


def _split_marker(
    word: str, markers: Counter[str], available: Counter[str]
) -> tuple[str, str] | None:
    """`word` as (word, marker) or (marker, word), both still unmatched in the unit."""
    for marker in sorted(markers, key=len, reverse=True):
        if available[marker] <= 0 or len(marker) >= len(word):
            continue
        if word.endswith(marker) and available[word[: -len(marker)]] > 0:
            return word[: -len(marker)], marker
        if word.startswith(marker) and available[word[len(marker) :]] > 0:
            return marker, word[len(marker) :]
    return None


# Every sheet


def extract_tables(
    doc: pymupdf.Document, items: list[InventoryItem], sections: list[Section]
) -> list[SheetResult]:
    """Every table sheet of the inventory, extracted and word-checked."""
    cache = SheetCache()
    for item in items:
        if item.kind == "table":
            cache.claimed.setdefault(item.pdf_page - 1, []).append(item.table_bbox)
    results = []
    for item in items:
        if item.kind != "table":
            continue
        if item.deleted:
            results.append(
                SheetResult(item, None, "deleted", ["caption marked DELETED: no table printed"])
            )
            continue
        results.append(_sheet_result(doc, item, sections, cache))
    return results


def _sheet_result(
    doc: pymupdf.Document, item: InventoryItem, sections: list[Section], cache: SheetCache
) -> SheetResult:
    recipe = recipe_for(item.number)
    try:
        sheet = _read_sheet(doc, item, recipe, cache)
    except TableError as e:
        return SheetResult(item, None, "fail", [str(e)])
    page = cache.get(doc, item.pdf_page - 1).page
    unit = _unit(item, sheet, recipe, sections, page)
    exclude = [item.caption_bbox] if item.caption_bbox else []
    reasons = word_check(doc[item.pdf_page - 1], sheet.region, unit, exclude)
    reasons = sheet.problems + reasons
    if sheet.stray:
        text = _clean("".join(ch.c for ch in sheet.stray))
        reasons.insert(
            0, f"{len(sheet.stray)} characters inside the grid in no cell: {text[:60]!r}"
        )
    cols = max((len(r) for r in sheet.header_rows + sheet.rows), default=0)
    status = "fail" if reasons else "pass"
    return SheetResult(
        item,
        unit if status == "pass" else None,
        status,
        reasons,
        len(sheet.rows),
        cols,
        sheet.region,
    )


# Line accounting


def claim_lines(acc: PageLines, result: SheetResult) -> list[str]:
    """Give the sheet's lines on its page to its unit: lines in its region become `table`
    pieces, its caption lines `table_caption`. Returns the differences between the characters of
    the claimed lines and the unit (empty when they match; the claim is undone otherwise)."""
    unit, item = result.unit, result.item
    assert unit is not None and result.region is not None
    claimed = []
    for piece in acc.pieces:
        if piece.role not in ("unassigned", "break"):
            continue
        x, y = (piece.bbox[0] + piece.bbox[2]) / 2, (piece.bbox[1] + piece.bbox[3]) / 2
        if item.caption_bbox and _contains(item.caption_bbox, x, y):
            claimed.append((piece, piece.role))
            piece.role, piece.unit = "table_caption", unit.id
        elif _contains(result.region, x, y):
            claimed.append((piece, piece.role))
            piece.role, piece.unit = "table", unit.id
    want: Counter[str] = Counter()
    for piece, _ in claimed:
        if piece.role == "table":
            want += chars(piece.text, normalize_text)
    got: Counter[str] = Counter()
    for text in unit.table_texts() + list(unit.struck):
        got += chars(text, normalize_text)
    missing, extra = want - got, got - want
    if not missing and not extra:
        return []
    for piece, role in claimed:
        piece.role, piece.unit = role, None
    out = []
    if missing:
        out.append(f"claimed lines hold characters the cells do not: {dict(missing)}")
    if extra:
        out.append(f"cells hold characters the claimed lines do not: {dict(extra)}")
    return out


def markdown(results: list[SheetResult], max_reasons: int = 6) -> str:
    """The table section of the parse report: counts, recipes, and every sheet that failed."""
    c = Counter(r.status for r in results)
    out = [
        "## Table sheets",
        "",
        "Every table sheet of the inventory, read from PyMuPDF's grid and checked word by word "
        "against the page (grid, a title above it and the notes under it, less the caption); a "
        "sheet also fails when the grid looks wrong (words of one cell far apart, rows merged, "
        "a table block or note-sized text left unread). Failed sheets get no unit "
        "(tables-status.json has every reason).",
        "",
        "| Status | Sheets |",
        "| --- | --- |",
        f"| pass | {c['pass']} |",
        f"| fail | {c['fail']} |",
        f"| deleted (caption marked DELETED, no table) | {c['deleted']} |",
        f"| total | {len(results)} |",
        "",
    ]
    numbers = sorted({r.item.number for r in results if r.item.number in RECIPES})
    out.append(f"Recipes used: {', '.join(numbers) or 'none'} (the rest use the default).")
    failed = [r for r in results if r.status == "fail"]
    out += ["", f"### Failed table sheets ({len(failed)})", ""]
    for r in failed:
        reasons = r.reasons[:max_reasons]
        more = len(r.reasons) - len(reasons)
        text = "; ".join(reasons) + (f"; and {more} more" if more > 0 else "")
        out.append(f"- {r.item.id} (PDF page {r.item.pdf_page}): {text}")
    if not failed:
        out.append("None.")
    return "\n".join(out) + "\n"


def status_json(results: list[SheetResult]) -> dict[str, dict]:
    """tables-status.json: every table sheet by id, with its status, reasons and size."""
    return {r.item.id: r.to_json() for r in results if r.item.id}


# Helpers


def _is_note_size(line) -> bool:
    """Whether most of a line's characters are set at note size (a Texas comma in a note may be
    set at 10 pt)."""
    sizes: Counter[float] = Counter()
    for span in line.spans:
        sizes[span.size] += len(span.text.strip())
    return bool(+sizes) and sizes.most_common(1)[0][0] < NOTE_MAX_SIZE


def _overlap_x(a: BBox, b: BBox) -> float:
    return min(a[2], b[2]) - max(a[0], b[0])


def _middle(box: BBox) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _contains(box: BBox, x: float, y: float) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _iou(a: BBox, b: BBox) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / area if area > 0 else 0.0


def _union(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _key(bbox) -> tuple:
    return tuple(round(v, 3) for v in bbox)
