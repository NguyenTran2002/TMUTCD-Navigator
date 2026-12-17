"""Table sheets: every sheet of every table as a citable unit with exact cells.

The core extractor reads a sheet's grid with PyMuPDF's find_tables and builds its cells from
the page's styled characters; a small per-table recipe (table_recipes.py) describes the header
shape and the row keys where the default settings cannot. A sheet passes when the word check
finds that no word inside the table's box was lost or invented; a sheet that does not pass is
marked failed in the status file, never guessed.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

from tmutcd_navigator.parser.inventory import InventoryItem
from tmutcd_navigator.parser.pages import (
    BBox,
    is_blue,
    is_struck,
    normalize_text,
    revision_bar_rects,
    strike_rects,
)
from tmutcd_navigator.parser.sentences import find_refs
from tmutcd_navigator.parser.table_recipes import Recipe, recipe_for
from tmutcd_navigator.parser.units import Flags, Region, Unit

# Table text is read with /ActualText ignored, so the visible text is held: the default
# extraction reports the marker (a space) instead of the glyphs drawn in it. Over every table
# grid in the manual the two readings differ in whitespace only, so the page model and the
# accounting (which strip whitespace) stay consistent with what the units hold.
_TEXT_FLAGS = (
    pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES | pymupdf.TEXT_IGNORE_ACTUALTEXT
)

# Footnote markers are smaller, raised digits glued to a word ("Delineators5"); measured over
# the manual they are 4.64 pt against 7.5 pt cells, their baseline 2.47 pt above the line's.
MARKER_SIZE_GAP = 2.0
MARKER_RAISE = 1.0
# Font boxes reach about 3 pt past the ruled lines (ascent above the first rule, descent below
# the last), and a few cells print 3 pt or less past a side border; such characters and lines
# still belong to the sheet.
EDGE_REACH = 3.0
# A margin revision bar overlapping the sheet by at least this much (points) marks it revised.
REVISION_MIN_OVERLAP = 3.0

# A sign designation: one code like R8-1, R1-2aP, W11-15P or M1-5PT. A cell may hold several
# codes, the later ones abbreviated to the trailing part ("R7-201P, 201aP").
_SIGN_CODE = re.compile(r"[A-Z]\d+-\d+[A-Za-z]*")
_CODE_CONTINUATION = re.compile(r"\d+[A-Za-z]*")
_CODE_SPLIT = re.compile(r"[\s,]+")


class TableError(RuntimeError):
    """The sheet cannot be extracted cleanly; it is marked failed, never guessed."""


@dataclass(frozen=True)
class _Char:
    """One visible character of the sheet, classified."""

    c: str
    size: float
    origin_y: float
    color: int
    bbox: BBox
    marker: bool = False  # a raised, smaller footnote digit
    struck: bool = False  # printed with a line through it: deleted text


@dataclass(frozen=True)
class _Line:
    """One line of the sheet: its box (as the page model prints it) and its characters."""

    bbox: BBox
    chars: list[_Char]


def _hidden(color: int, alpha: int) -> bool:
    """White or fully transparent text, never shown to a reader."""
    r, g, b = (color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF
    return alpha == 0 or min(r, g, b) >= 0xF0


def _key(bbox: BBox) -> tuple:
    return tuple(round(v, 3) for v in bbox)


def _walk(pdf_page: pymupdf.Page, bbox: BBox, strikes: list[BBox]) -> list[_Line]:
    """The sheet's lines as styled characters, in reading order.

    A line belongs to the sheet when its centre stands in the table's box and it runs no
    further than EDGE_REACH past it; its characters are classified (footnote marker, struck).
    The page is read whole, the way the page model reads it: a clipped reading can report a
    broken ligature cut at the clip edge as a fresh zero-width character standing where
    another line ends (PDF pages 212-213), which the page model does not hold.
    """
    raw = pdf_page.get_text("rawdict", flags=_TEXT_FLAGS)["blocks"]
    lines: list[_Line] = []
    for block in raw:
        for rl in block.get("lines", []):
            lb = tuple(rl["bbox"])
            cx = (lb[0] + lb[2]) / 2
            cy = (lb[1] + lb[3]) / 2
            if not (bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]):
                continue
            if not (
                lb[0] >= bbox[0] - EDGE_REACH
                and lb[1] >= bbox[1] - EDGE_REACH
                and lb[2] <= bbox[2] + EDGE_REACH
                and lb[3] <= bbox[3] + EDGE_REACH
            ):
                continue
            # The line's dominant span (most characters, ties to the larger size) sets the
            # size and baseline a footnote marker is measured against.
            lsize, loy, lcount = 0.0, 0.0, -1
            for s in rl["spans"]:
                n = len("".join(ch["c"] for ch in s["chars"]))
                if n > lcount or (n == lcount and s["size"] > lsize):
                    lsize, loy, lcount = s["size"], s["origin"][1], n
            chars: list[_Char] = []
            for s in rl["spans"]:
                for ch in s["chars"]:
                    if _hidden(s["color"], s.get("alpha", 255)):
                        continue
                    # A character whose box collapsed to zero width is the rest of a broken
                    # ligature: PyMuPDF gives the following letters of an ffi no box of their
                    # own (measured over the manual, every one is an f or an i standing where
                    # the previous character ends), and the page model holds the same
                    # character, so the sheet keeps it.
                    chars.append(
                        _Char(
                            c=ch["c"],
                            size=s["size"],
                            origin_y=s["origin"][1],
                            color=s["color"],
                            bbox=tuple(ch["bbox"]),
                            marker=lcount > 0
                            and s["size"] < lsize - MARKER_SIZE_GAP
                            and s["origin"][1] < loy - MARKER_RAISE,
                            struck=bool(strikes) and is_struck(tuple(ch["bbox"]), strikes),
                        )
                    )
            lines.append(_Line(lb, chars))
    return lines


# The grid


@dataclass(frozen=True)
class _Grid:
    """The sheet's grid: every (row, col) position and the rect of the cell covering it."""

    bbox: BBox
    rects: dict[tuple[int, int], BBox]
    anchor: dict[tuple[int, int], tuple[int, int]]  # position -> top-left of its merged cell
    rows: int
    cols: int
    row_ys: list[float]
    col_xs: list[float]


def _band_start(v: float, bounds: list[float]) -> int:
    for i in range(len(bounds) - 1):
        if bounds[i] - 0.5 <= v <= bounds[i] + 0.5:
            return i
    for i in range(len(bounds) - 1):
        if bounds[i] < v <= bounds[i + 1]:
            return i
    raise TableError(f"cell edge {v:g} stands outside the grid")


def _band_end(v: float, bounds: list[float]) -> int:
    for i in range(len(bounds) - 1):
        if bounds[i + 1] - 0.5 <= v <= bounds[i + 1] + 0.5:
            return i + 1
    for i in range(len(bounds) - 1):
        if bounds[i] < v <= bounds[i + 1]:
            return i + 1
    raise TableError(f"cell edge {v:g} stands outside the grid")


def _grid(table: pymupdf.table.Table) -> _Grid:
    """Anchor the table's cell rects to the grid bands their edges define.

    PyMuPDF's cell list holds only the cells as found (the positions a merged cell covers are
    absent, and the order is detection order, not row order), so each rect is anchored to the
    top-left band it starts in and every position it covers takes the same rect.
    """
    rect_list = [tuple(c) for c in table.cells]
    row_ys = sorted({round(v, 3) for c in rect_list for v in (c[1], c[3])})
    col_xs = sorted({round(v, 3) for c in rect_list for v in (c[0], c[2])})
    if len(row_ys) < 2 or len(col_xs) < 2:
        raise TableError("the table's cell rects do not form a grid")
    rows, cols = len(row_ys) - 1, len(col_xs) - 1
    if rows != table.row_count or cols != table.col_count:
        raise TableError(
            f"the cell rects form a {rows} x {cols} grid, find_tables counts "
            f"{table.row_count} x {table.col_count}"
        )
    rects: dict[tuple[int, int], BBox] = {}
    for c in rect_list:
        r0, r1 = _band_start(c[1], row_ys), _band_end(c[3], row_ys)
        c0, c1 = _band_start(c[0], col_xs), _band_end(c[2], col_xs)
        for rr in range(r0, r1):
            for cc in range(c0, c1):
                if (rr, cc) in rects:
                    raise TableError(f"cell rects overlap at grid row {rr + 1}, column {cc + 1}")
                rects[(rr, cc)] = c
    if len(rects) != rows * cols:
        raise TableError("the cell rects do not tile the grid")
    by_rect: dict[BBox, tuple[int, int]] = {}
    for pos, rect in rects.items():
        if rect not in by_rect or pos < by_rect[rect]:
            by_rect[rect] = pos
    anchor = {pos: by_rect[rect] for pos, rect in rects.items()}
    return _Grid(tuple(table.bbox), rects, anchor, rows, cols, row_ys, col_xs)


def _cell_of(ch: _Char, grid: _Grid) -> tuple[int, int] | None:
    """The position holding the character: the grid band its centre stands in, else the
    nearest edge band within EDGE_REACH (merged characters go to the cell's top-left)."""
    cx = (ch.bbox[0] + ch.bbox[2]) / 2
    cy = (ch.bbox[1] + ch.bbox[3]) / 2
    rows = [i for i in range(grid.rows) if grid.row_ys[i] - 0.5 <= cy <= grid.row_ys[i + 1] + 0.5]
    cols = [i for i in range(grid.cols) if grid.col_xs[i] - 0.5 <= cx <= grid.col_xs[i + 1] + 0.5]
    if rows and cols:
        return min(grid.anchor[(r, c)] for r in rows for c in cols)
    r = min(range(grid.rows), key=lambda i: abs(cy - (grid.row_ys[i] + grid.row_ys[i + 1]) / 2))
    c = min(range(grid.cols), key=lambda j: abs(cx - (grid.col_xs[j] + grid.col_xs[j + 1]) / 2))
    rect = grid.rects[(r, c)]
    dx = max(rect[0] - cx, 0.0, cx - rect[2])
    dy = max(rect[1] - cy, 0.0, cy - rect[3])
    if max(dx, dy) > EDGE_REACH:
        return None
    return grid.anchor[(r, c)]


@dataclass
class _Cell:
    """One cell: its text (markers and struck text removed) and what was removed from it."""

    text: str = ""
    footnotes: list[str] = field(default_factory=list)
    struck: list[str] = field(default_factory=list)
    blues: set[int] = field(default_factory=set)
    entries: list[tuple[int, str, str]] = field(default_factory=list)  # (line, kind, char)


def _cells(grid: _Grid, lines: list[_Line]) -> dict[tuple[int, int], _Cell]:
    """The sheet's cells from its lines: every character of the owned lines must land in a
    cell, or the sheet does not extract cleanly."""
    cells: dict[tuple[int, int], _Cell] = {}
    for n, line in enumerate(lines):
        for ch in line.chars:
            pos = _cell_of(ch, grid)
            if pos is None:
                raise TableError(f"character {ch.c!r} stands outside every cell of the grid")
            cell = cells.setdefault(pos, _Cell())
            if not ch.c.isspace() and is_blue(ch.color):
                cell.blues.add(ch.color)
            cell.entries.append((n, _kind(ch), ch.c))
    for cell in cells.values():
        _finalize(cell)
    return cells


def _kind(ch: _Char) -> str:
    return "foot" if ch.marker else ("struck" if ch.struck else "text")


def _finalize(cell: _Cell) -> None:
    """The cell's text (lines joined with a space) and its footnote markers and struck
    fragments, in order: a run of one kind ends at whitespace or a kind change."""
    by_line: dict[int, list[tuple[str, str]]] = {}
    for line, kind, c in cell.entries:
        by_line.setdefault(line, []).append((kind, c))
    texts: list[str] = []
    for line in sorted(by_line):
        seg = ""
        run = ""
        run_kind = ""

        def push_run(kind: str, text: str) -> None:
            if not text:
                return
            if kind == "foot":
                cell.footnotes.extend(normalize_text(text).split())
            elif text.strip():
                cell.struck.append(normalize_text(text).strip())

        for kind, c in by_line[line]:
            if kind == "text":
                if run:
                    push_run(run_kind, run)
                    run = ""
                seg += c
            else:
                if seg:
                    if t := normalize_text(seg).strip():
                        texts.append(t)
                    seg = ""
                if kind != run_kind and run:
                    push_run(run_kind, run)
                    run = ""
                run_kind = kind
                run += c
        push_run(run_kind, run)
        if seg and (t := normalize_text(seg).strip()):
            texts.append(t)
    cell.text = " ".join(texts)
    cell.entries = []


# Row keys


def _code_tokens(cell: str) -> list[str]:
    """The designations a cell holds, split on whitespace and commas."""
    return [t for t in _CODE_SPLIT.split(cell) if t]


def _full_codes(cell: str) -> list[str]:
    """The full sign codes of a cell (the later codes of a list may be abbreviated)."""
    return [t for t in _code_tokens(cell) if _SIGN_CODE.fullmatch(t)]


def _is_code_cell(cell: str) -> bool:
    """Whether the cell holds sign codes, full or abbreviated, and nothing else."""
    toks = _code_tokens(cell)
    return bool(toks) and all(
        _SIGN_CODE.fullmatch(t) or _CODE_CONTINUATION.fullmatch(t) for t in toks
    )


def find_key_column(rows: list[list[str]]) -> int | None:
    """The designation column: the one with at least two full codes whose non-empty cells
    hold only sign codes, or None."""
    for c in range(len(rows[0]) if rows else 0):
        full = 0
        for r in rows:
            if c >= len(r) or not r[c]:
                continue
            if not _is_code_cell(r[c]):
                break
            full += len(_full_codes(r[c]))
        else:
            if full >= 2:
                return c
    return None


def row_keys(rows: list[list[str]], column: int | None) -> list[str]:
    """Each row's key: its designation when it is one sign code unique in the sheet, else its
    1-based row number as a string. A code is never invented."""
    if column is None:
        column = find_key_column(rows)
    counts: Counter[str] = Counter()
    if column is not None:
        for r in rows:
            if column < len(r) and r[column]:
                counts[r[column]] += 1
    keys = []
    for n, r in enumerate(rows, 1):
        key = str(n)
        if column is not None and column < len(r):
            cell = r[column]
            toks = _code_tokens(cell)
            if len(toks) == 1 and _SIGN_CODE.fullmatch(toks[0]) and counts[cell] == 1:
                key = toks[0]
        keys.append(key)
    return keys


def sheet_text(
    header_rows: list[list[str]] | None, rows: list[dict] | None, notes: list[str] | None
) -> str:
    """A table unit's text: header rows, then rows, then notes, one per line, cells joined
    with " | "."""
    lines = [" | ".join(row) for row in header_rows or []]
    lines += [" | ".join(row["cells"]) for row in rows or []]
    lines += list(notes or [])
    return "\n".join(lines)


# Word check


def _unit_tokens(unit: Unit) -> Counter[str]:
    """The unit's words: every cell, header row, note, footnote marker and struck fragment."""
    tokens: Counter[str] = Counter()
    for row in unit.header_rows or []:
        for cell in row:
            tokens.update(normalize_text(cell).split())
    for row in unit.rows or []:
        for cell in row["cells"]:
            tokens.update(normalize_text(cell).split())
        for piece in row.get("footnotes") or []:
            tokens.update(normalize_text(piece).split())
        for piece in row.get("struck") or []:
            tokens.update(normalize_text(piece).split())
    for note in unit.notes or []:
        tokens.update(normalize_text(note).split())
    return tokens


def _page_tokens(pdf_page: pymupdf.Page, bbox: BBox) -> Counter[str]:
    """The sheet's words read fresh from the page: one run of one kind per token, so a
    footnote marker glued to a word splits off the same way the unit keeps it."""
    tokens: Counter[str] = Counter()
    for line in _walk(pdf_page, bbox, strike_rects(pdf_page)):
        run: list[str] = []
        kind = ""
        for ch in line.chars:
            k = _kind(ch)
            if ch.c.isspace() or (k != kind and run):
                if run:
                    tokens.update(normalize_text("".join(run)).split())
                    run = []
            if ch.c.isspace():
                continue
            kind = k
            run.append(ch.c)
        if run:
            tokens.update(normalize_text("".join(run)).split())
    return tokens


def word_check(page: pymupdf.Page, bbox: BBox, unit: Unit) -> list[str]:
    """Each word the page's table holds that the unit does not, and each word the unit holds
    that the page does not, with its count; an empty list is a pass.

    Dash variants stay distinct (a hyphen is not an em dash); words are whitespace-split
    tokens after normalize_text.
    """
    page_tokens = _page_tokens(page, bbox)
    unit_tokens = _unit_tokens(unit)
    out = [f"missing {tok!r} x{n}" for tok, n in sorted((page_tokens - unit_tokens).items())]
    out += [f"extra {tok!r} x{n}" for tok, n in sorted((unit_tokens - page_tokens).items())]
    return out


# Extraction


@dataclass
class SheetResult:
    """A sheet extracted cleanly: its unit, its table box and the lines it claims."""

    unit: Unit
    bbox: BBox
    rows: int  # the data rows, the header not counted
    cols: int
    claims: list[tuple[int, BBox]]  # (1-based page, the line's box)


def _find_tables(pdf_page: pymupdf.Page, recipe: Recipe) -> list[pymupdf.table.Table]:
    kwargs = {
        name: getattr(recipe, name)
        for name in ("tolerance", "lap_tolerance", "min_text_area")
        if getattr(recipe, name) is not None
    }
    return pdf_page.find_tables(strategy=recipe.strategy, **kwargs).tables


def _gap(bbox: BBox, caption_bbox: BBox | None) -> float:
    """The vertical gap between the table's box and the caption's, 0 when they touch."""
    if caption_bbox is None:
        return 0.0
    return max(bbox[1] - caption_bbox[3], caption_bbox[1] - bbox[3], 0.0)


def _nearest(tables: list[pymupdf.table.Table], caption_bbox: BBox | None):
    """The table standing closest to the caption."""
    return min(tables, key=lambda t: _gap(tuple(t.bbox), caption_bbox))


def extract_sheet(
    doc: pymupdf.Document,
    inv_item: InventoryItem,
    recipe: Recipe | None = None,
    table: pymupdf.table.Table | None = None,
) -> SheetResult:
    """One table sheet extracted: its unit, table box and claimed lines.

    `table` (from `page.find_tables`) is the grid the sheet is read from; where not given,
    the table nearest the sheet's caption is used. Raises TableError when the sheet cannot be
    extracted cleanly.
    """
    if inv_item.id is None:
        raise TableError(f"{inv_item.kind} has no id")
    recipe = recipe_for(inv_item.number or "") if recipe is None else recipe
    pdf_page = doc[inv_item.pdf_page - 1]
    if table is None:
        tables = _find_tables(pdf_page, recipe)
        if not tables:
            raise TableError("find_tables found no table on the page")
        table = _nearest(tables, inv_item.caption_bbox)
    grid = _grid(table)
    bbox = tuple(table.bbox)
    lines = _walk(pdf_page, bbox, strike_rects(pdf_page))
    unit = _build_unit(pdf_page, inv_item, recipe, grid, lines)
    # A space-only line (a figure's /ActualText stands in for its content) is no line of the
    # page model, so it cannot be claimed; it holds no characters of the sheet either.
    claims = [
        (inv_item.pdf_page, line.bbox)
        for line in lines
        if any(not c.c.isspace() for c in line.chars)
    ]
    return SheetResult(
        unit,
        bbox,
        grid.rows - min(max(recipe.header_rows, 0), grid.rows),
        grid.cols,
        claims,
    )


def extract_table_sheet(
    doc: pymupdf.Document, inv_item: InventoryItem, recipe: Recipe | None = None
) -> Unit:
    """One table sheet as a `table_sheet` unit: the header rows, the rows with their keys and
    notes, and the table's box; TableError when the sheet does not extract cleanly."""
    return extract_sheet(doc, inv_item, recipe).unit


def _header_cell(cell: _Cell) -> str:
    """A header cell: its text, with any footnote markers and struck fragments kept in it
    (a header row has no fields of their own)."""
    parts = [cell.text, *cell.footnotes, *cell.struck]
    return " ".join(p for p in parts if p)


def _build_unit(
    pdf_page: pymupdf.Page,
    item: InventoryItem,
    recipe: Recipe,
    grid: _Grid,
    lines: list[_Line],
) -> Unit:
    if recipe.header_rows < 0 or recipe.header_rows > grid.rows:
        raise TableError(
            f"the recipe counts {recipe.header_rows} header rows, the sheet has {grid.rows}"
        )
    if recipe.columns is not None and len(recipe.columns) != grid.cols:
        raise TableError(
            f"the recipe names {len(recipe.columns)} columns, the sheet has {grid.cols}"
        )
    cells = _cells(grid, lines)
    header_rows = [
        [_header_cell(cells.get((r, c), _Cell())) for c in range(grid.cols)]
        for r in range(recipe.header_rows)
    ]
    data = [
        [(cells.get((r, c)) or _Cell()).text for c in range(grid.cols)]
        for r in range(recipe.header_rows, grid.rows)
    ]
    keys = row_keys(data, recipe.row_key_column)
    rows: list[dict] = []
    for n in range(len(data)):
        r = recipe.header_rows + n
        cell_row = [cells.get((r, c), _Cell()) for c in range(grid.cols)]
        struck = [s for cell in cell_row for s in cell.struck]
        rows.append(
            {
                "key": keys[n],
                "cells": data[n],
                "spans": [
                    {
                        "page": item.pdf_page,
                        "bbox": [
                            round(v, 2)
                            for v in (
                                grid.bbox[0],
                                grid.row_ys[r],
                                grid.bbox[2],
                                grid.row_ys[r + 1],
                            )
                        ],
                    }
                ],
                "footnotes": [f for cell in cell_row for f in cell.footnotes],
                "struck": struck,
                "deleted": not any(data[n]) and bool(struck),
            }
        )
    flags = Flags()
    blues = {b for cell in cells.values() for b in cell.blues}
    if blues:
        flags.texas_change = True
        flags.texas_colors = sorted(f"#{b:06x}" for b in blues)
    for _x0, y0, _x1, y1 in revision_bar_rects(pdf_page):
        if min(y1, grid.bbox[3]) - max(y0, grid.bbox[1]) >= REVISION_MIN_OVERLAP:
            flags.revised = True
            break
    struck_all = [s for row in rows for s in row["struck"]]
    if struck_all:
        flags.deleted = all(row["deleted"] for row in rows)
    section = item.section
    text = sheet_text(header_rows, rows, None)
    return Unit(
        id=item.id,
        kind="table_sheet",
        part=section.part if section else 0,
        chapter=section.chapter if section else (item.number or "")[:2],
        section=section.id if section else None,
        section_title=section.title if section else None,
        number=item.sheet if item.sheet is not None else 1,
        ptype=None,
        text=text,
        sentences=None,
        rows=rows,
        header_rows=header_rows,
        notes=None,
        labels=None,
        caption=item.title,
        pdf_pages=[item.pdf_page],
        page_labels=[item.page_label],
        spans=[Region(item.pdf_page, grid.bbox)],
        flags=flags,
        refs=find_refs(text),
        struck=struck_all,
    )


# The run


def run_tables(
    doc: pymupdf.Document,
    inventory: list[InventoryItem],
    accounts: dict | None = None,
) -> tuple[list[Unit], dict[str, dict]]:
    """Every table sheet of the inventory: the units of the sheets that pass the word check,
    and the status of every sheet.

    With `accounts` (the line accounting, 1-based page -> PageLines) the passing sheets
    re-role their lines as `table` so the accounting and the lossless check keep adding up;
    a line another unit already holds fails the sheet.
    """
    units: list[Unit] = []
    statuses: dict[str, dict] = {}
    by_page: dict[int, list[InventoryItem]] = {}
    for item in inventory:
        if item.kind == "table" and item.id:
            by_page.setdefault(item.pdf_page, []).append(item)
    for page_no in sorted(by_page):
        pdf_page = doc[page_no - 1]
        items = by_page[page_no]
        # The page's tables, each used by at most one sheet: the nearest caption first.
        found: dict[tuple, pymupdf.table.Table] = {}
        for item in items:
            for t in _find_tables(pdf_page, recipe_for(item.number or "")):
                found.setdefault(tuple(t.bbox), t)
        pairs = [
            (_gap(key, item.caption_bbox), item.id, item, key, t)
            for item in items
            for key, t in found.items()
        ]
        pairs.sort(key=lambda p: (p[0], p[1]))
        assigned: dict[str, pymupdf.table.Table] = {}
        used: set[tuple] = set()
        for _, id_, _item, key, t in pairs:
            if id_ in assigned or key in used:
                continue
            assigned[id_] = t
            used.add(key)
        for item in items:
            t = assigned.get(item.id)
            result: SheetResult | None = None
            try:
                if t is None:
                    raise TableError("find_tables found no table near the caption on the page")
                result = extract_sheet(doc, item, recipe_for(item.number or ""), table=t)
                reasons = word_check(pdf_page, result.bbox, result.unit)
            except TableError as e:
                reasons = [str(e)]
            if not reasons and accounts is not None:
                reasons = _claim_lines(accounts, page_no, item.id, result.claims)
            if reasons:
                statuses[item.id] = {
                    "status": "fail",
                    "reasons": reasons,
                    "rows": result.rows if result else 0,
                    "cols": result.cols if result else 0,
                }
            else:
                statuses[item.id] = {
                    "status": "pass",
                    "reasons": [],
                    "rows": result.rows,
                    "cols": result.cols,
                }
                units.append(result.unit)
    return units, statuses


def _claim_lines(
    accounts: dict, page_no: int, unit_id: str, claims: list[tuple[int, BBox]]
) -> list[str]:
    """Re-role the claimed lines as `table`; the problems, when any."""
    acc = accounts.get(page_no)
    if acc is None:
        return [f"PDF page {page_no} is outside the accounting"]
    problems: list[str] = []
    for _, bbox in claims:
        pieces = [p for p in acc.pieces if p.bbox == bbox]
        if not pieces:
            problems.append(
                f"no line piece for the box ({bbox[0]:.1f}, {bbox[1]:.1f}, "
                f"{bbox[2]:.1f}, {bbox[3]:.1f})"
            )
            continue
        held = [p for p in pieces if p.unit is not None]
        if held:
            problems.append(
                f"line {normalize_text(held[0].text).strip()[:40]!r} already held by {held[0].unit}"
            )
            continue
        for p in pieces:
            p.role = "table"
            p.unit = unit_id
    return problems
