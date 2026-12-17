"""Inventory: every table and figure sheet of the manual, found by its caption.

A caption is a line that opens with "Table 2B-1." or "Figure 6P-12." set in the caption type
(bold Arial or, for Texas additions, bold Verdana), so a body sentence that starts with a
reference ("Table 2B-1 shows ...") or a bold Times reference at a line start is not one. A caption
may wrap over several lines, with "(Sheet n of m)" on any of them. "Notes for Figure 6P-2" pages
are listed as figure notes, and a table PyMuPDF finds on a page with no table caption is listed
as an untitled table, so nothing is missed silently.
"""

import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field

import pymupdf

from tmutcd_navigator.parser.ids import figure_id, table_id
from tmutcd_navigator.parser.pages import FOOTER_BAND, Line, Page, load_page, normalize_text
from tmutcd_navigator.parser.paragraphs import body_pages
from tmutcd_navigator.parser.structure import Section, locate_heading

type BBox = tuple[float, float, float, float]

KINDS = ("table", "figure", "figure_notes", "table_untitled")

# Captions are bold Arial at 11.5-12 pt; Texas captions bold Verdana at 10-11 pt. Measured over
# every line that opens with "Table|Figure <number>." on the body pages: the only other bold
# lines that do are body text in Times New Roman (a reference wrapped to a line start).
CAPTION_MIN_SIZE = 9.5
# "Notes for Figure 6P-n" titles are bold Times at 12 pt.
NOTES_MIN_SIZE = 11.5
# A wrapped caption line starts at most WRAP_MAX_GAP caption sizes below the bottom of the line
# above it and no more than WRAP_MAX_OVERLAP sizes above that bottom (wrapped lines overlap by 2-4
# pt; a stray 12 pt glyph of the drawing under Figure 8E-2 overlaps by 10), in a size within
# WRAP_SIZE_TOLERANCE points of one of the caption's sizes (table headings under a caption are
# 9-10 pt against the caption's 12), and overlaps the caption horizontally by at least
# WRAP_MIN_OVERLAP of the narrower of the two.
WRAP_MAX_GAP = 0.6
WRAP_MAX_OVERLAP = 0.5
WRAP_SIZE_TOLERANCE = 0.6
WRAP_MIN_OVERLAP = 0.5
# Lines whose tops are this close (points) sit on one row: a caption PyMuPDF splits in two.
SAME_ROW = 3.0
# No caption in the manual runs past four lines.
MAX_CAPTION_LINES = 4
# A table and its caption touch: the gap between them (points) is at most this.
TABLE_CAPTION_GAP = 40.0
# A table found on a page with no table caption must have at least this many rows and columns to
# be listed; a single cell is a box drawn round a sign or a note, not a table.
UNTITLED_MIN_ROWS = 2
UNTITLED_MIN_COLS = 2

# A figure or table number; a few captions print an en dash for the hyphen ("Table 8B\u20131").
_DASH = r"[-\u2010-\u2015]"
_NUMBER = rf"\d[A-Z]{_DASH}\d+[A-Za-z]?"
_CAPTION = re.compile(rf"\s*(?P<kind>Table|Figure) (?P<number>{_NUMBER})\.(?=\s|$)")
_SHEET = re.compile(r"\(\s*Sheet\s+(?P<sheet>\d+)\s+of\s+(?P<sheets>\d+)\s*\)", re.IGNORECASE)
_NOTES = re.compile(
    rf"\s*Notes for Figure (?P<number>{_NUMBER})\s*(?:{_DASH}\s*)?(?P<title>.*)", re.DOTALL
)
_CAPTION_ANYWHERE = re.compile(rf"(?P<kind>Table|Figure) (?P<number>{_NUMBER})\.")
_TOC_LABEL = re.compile(r"TC-|[ivxlcdm]+$")
_PLAIN_CANDIDATE = re.compile(rf"(?:Table|Figure) {_NUMBER}\.|Notes for Figure")
_WHITESPACE = re.compile(r"\s+")
_VISIBLE_TEXT = pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_IGNORE_ACTUALTEXT
_DELETED = re.compile(r"\bDELETED\b")


@dataclass
class InventoryItem:
    """One table or figure sheet, a page of figure notes, or a table found without a caption."""

    kind: str  # "table", "figure", "figure_notes" or "table_untitled"
    number: str | None  # "2B-1", "6B-4A"; None for an untitled table
    title: str  # normalized caption title, without "Table 2B-1." or the sheet part
    sheet: int | None  # n of "(Sheet n of m)", None for a single sheet
    sheets: int | None  # m of "(Sheet n of m)"
    pdf_page: int  # 1-based
    page_label: str
    caption_bbox: BBox | None  # every caption line; the table's own box for an untitled table
    section: str | None  # the Section whose page range holds it
    id: str | None  # table-2B-1-sheet-5, figure-2B-1; None for notes and untitled tables
    caption_position: str | None = None  # "above" or "below" the table it names, when found
    table_bbox: BBox | None = None  # the table PyMuPDF finds next to the caption, if any
    deleted: bool = False  # the caption carries "DELETED" (Texas deleted the table or figure)
    texas: bool = False  # a Texas addition: "(TX)" in the caption

    @property
    def part(self) -> int | None:
        return int(self.number[0]) if self.number else None

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class Inventory:
    """The items in document order and the problems the checks found (reported, not raised)."""

    items: list[InventoryItem]
    problems: list[str] = field(default_factory=list)
    pages: int = 0  # pages scanned
    whole: bool = True  # the whole body was scanned (else numbering and contents go unchecked)
    # Tables PyMuPDF finds on a page with a table caption that no caption is paired with: in this
    # manual, further blocks of the captioned table (e.g. "Condition B" of Table 4C-1).
    other_blocks: list[dict] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        c = Counter(item.kind for item in self.items)
        numbered = {(i.kind, i.number) for i in self.items if i.kind in ("table", "figure")}
        return {
            "tables": sum(1 for kind, _ in numbered if kind == "table"),
            "table_sheets": c["table"],
            "figures": sum(1 for kind, _ in numbered if kind == "figure"),
            "figure_sheets": c["figure"],
            "figure_notes": c["figure_notes"],
            "untitled_tables": c["table_untitled"],
            "deleted": sum(1 for i in self.items if i.deleted),
        }

    def by_part(self) -> dict[str, dict[str, int]]:
        out: dict[str, Counter[str]] = defaultdict(Counter)
        for item in self.items:
            if item.number is not None:
                out[str(item.part)][item.kind] += 1
        return {part: dict(sorted(c.items())) for part, c in sorted(out.items())}

    def to_json(self) -> dict:
        return {
            "summary": {
                "pages_scanned": self.pages,
                "counts": self.counts(),
                "by_part": self.by_part(),
                "problems": self.problems,
                "other_table_blocks": self.other_blocks,
            },
            "items": [item.to_json() for item in self.items],
        }


def build_inventory(
    doc: pymupdf.Document,
    sections: list[Section],
    pages: range | None = None,
    untitled: bool = True,
) -> list[InventoryItem]:
    """Every table and figure sheet, figure-notes page and untitled table, in document order."""
    return inventory_report(doc, sections, pages, untitled).items


def inventory_report(
    doc: pymupdf.Document,
    sections: list[Section],
    pages: range | None = None,
    untitled: bool = True,
) -> Inventory:
    """The inventory with its checks. `pages` (0-based) limits the scan to part of the body.

    `untitled=False` skips the search for tables without a caption (PyMuPDF's `find_tables`,
    about a minute and a half over the whole manual).
    """
    body = body_pages(doc, sections)
    scan = [i for i in (pages if pages is not None else body) if i in body]
    items: list[InventoryItem] = []
    other_blocks: list[dict] = []
    for index in scan:
        pdf_page = doc[index]
        if _TOC_LABEL.match(pdf_page.get_label() or ""):
            continue
        # Captions are read from the visible text: two are hidden behind an /ActualText marker.
        captioned = _PLAIN_CANDIDATE.search(pdf_page.get_text("text", flags=_VISIBLE_TEXT))
        page = load_page(doc, index, visible_text=True) if captioned else None
        found = _captions(page, sections) if page is not None else []
        has_table = any(item.kind == "table" for item in found)
        tables = _find_tables(pdf_page) if has_table or untitled else []
        free = _place_captions(found, tables if has_table else [], pdf_page)
        for bbox, rows, cols in free if has_table else tables:
            if rows < UNTITLED_MIN_ROWS or cols < UNTITLED_MIN_COLS:
                continue
            page = page or load_page(doc, index, visible_text=True)
            if has_table:
                captions = [f"Table {i.number}" for i in found if i.kind == "table"]
                other_blocks.append(
                    {"pdf_page": index + 1, "bbox": _round(bbox), "rows": rows, "cols": cols}
                    | {"captions_on_page": captions}
                )
            else:
                found.append(_untitled(page, bbox, sections, rows, cols, found))
        found.sort(key=lambda item: ((item.caption_bbox or (0, 0, 0, 0))[1], item.kind))
        items.extend(found)
    whole = pages is None or set(body) <= set(pages)
    problems = check(items, numbering=whole)
    if whole:
        problems += check_contents(items, contents_numbers(doc, body.start))
    return Inventory(items, problems, len(scan), whole, other_blocks)


def contents_numbers(doc: pymupdf.Document, body_start: int) -> set[tuple[str, str]]:
    """("table" | "figure", number) for every entry in the lists of tables and figures."""
    found: set[tuple[str, str]] = set()
    for index in range(body_start):
        if not _TOC_LABEL.match(doc[index].get_label() or ""):
            continue
        for m in _CAPTION_ANYWHERE.finditer(doc[index].get_text("text", flags=_VISIBLE_TEXT)):
            found.add((m["kind"].lower(), _number(m["number"])))
    return found


def check_contents(items: list[InventoryItem], listed: set[tuple[str, str]]) -> list[str]:
    """Numbers the table of contents lists that have no caption, and the other way round."""
    captioned = {(i.kind, i.number) for i in items if i.kind in ("table", "figure")}
    problems = []
    if missing := sorted(listed - captioned):
        names = ", ".join(f"{kind.title()} {number}" for kind, number in missing)
        problems.append(f"In the table of contents but no caption found: {names}")
    if extra := sorted(captioned - listed):
        names = ", ".join(f"{kind.title()} {number}" for kind, number in extra)
        problems.append(f"Captioned but not in the table of contents: {names}")
    return problems


def check(items: list[InventoryItem], numbering: bool = True) -> list[str]:
    """Problems with the numbering: sheets missing, repeated or out of step, numbers repeated.

    `numbering` also reports numbers missing from a Chapter's run (Figure 2G-4 between 2G-3 and
    2G-5); leave it off for part of the manual.
    """
    problems: list[str] = []
    groups: dict[tuple[str, str], list[InventoryItem]] = defaultdict(list)
    for item in items:
        if item.kind in ("table", "figure", "figure_notes") and item.number is not None:
            groups[(item.kind, item.number)].append(item)
    for (kind, number), group in groups.items():
        where = ", ".join(f"PDF page {i.pdf_page}" for i in group)
        name = f"{'Notes for Figure' if kind == 'figure_notes' else kind.title()} {number}"
        if kind == "figure_notes":
            if len(group) > 1:
                problems.append(f"{name}: printed {len(group)} times ({where})")
            continue
        sheeted = [i for i in group if i.sheet is not None]
        single = [i for i in group if i.sheet is None]
        if len(single) > 1:
            problems.append(f"{name}: {len(single)} captions without a sheet ({where})")
        if sheeted and single:
            problems.append(f"{name}: captions with and without a sheet number ({where})")
        if not sheeted:
            continue
        counts = {i.sheets for i in sheeted}
        if len(counts) > 1:
            problems.append(f"{name}: sheet counts disagree {sorted(counts)} ({where})")
        m = max(counts)
        seen = Counter(i.sheet for i in sheeted)
        missing = [n for n in range(1, m + 1) if n not in seen]
        repeated = sorted(n for n, c in seen.items() if c > 1)
        extra = sorted(n for n in seen if not 1 <= n <= m)
        if missing:
            problems.append(f"{name}: sheet(s) {missing} of {m} missing ({where})")
        if repeated:
            problems.append(f"{name}: sheet(s) {repeated} printed more than once ({where})")
        if extra:
            problems.append(f"{name}: sheet(s) {extra} outside 1-{m} ({where})")
        pages = [i.pdf_page for i in sorted(sheeted, key=lambda i: i.sheet or 0)]
        if pages != sorted(pages):
            problems.append(f"{name}: sheets out of page order ({where})")
    if not numbering:
        return problems
    serials: dict[tuple[str, str], set[int]] = defaultdict(set)
    for kind, number in groups:
        if kind != "figure_notes":
            chapter, serial = number.split("-")
            serials[(kind, chapter)].add(int(serial.rstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")))
    for (kind, chapter), found in sorted(serials.items()):
        missing = [n for n in range(1, max(found) + 1) if n not in found]
        if missing:
            numbers = ", ".join(f"{chapter}-{n}" for n in missing)
            problems.append(f"{kind.title()} numbers missing in Chapter {chapter}: {numbers}")
    return problems


def markdown(inventory: Inventory) -> str:
    """The inventory section of the parse report: counts by kind and Part, then every problem."""
    c = inventory.counts()
    scope = (
        "the whole body, every number checked against the lists of tables and figures in the "
        "table of contents"
        if inventory.whole
        else "part of the body only: sheets cut by the range edges show as missing, and the "
        "numbering and the table of contents are not checked"
    )
    out = [
        "## Tables and figures",
        "",
        f"Captions on {inventory.pages} pages, {scope} (every item is in inventory.json). "
        "Problems are reported, not raised.",
        "",
        "| Item | Count |",
        "| --- | --- |",
        f"| Tables | {c['tables']} |",
        f"| Table sheets | {c['table_sheets']} |",
        f"| Figures | {c['figures']} |",
        f"| Figure sheets | {c['figure_sheets']} |",
        f"| Figure notes pages | {c['figure_notes']} |",
        f"| Untitled tables (found by PyMuPDF on pages with no table caption) | "
        f"{c['untitled_tables']} |",
        f"| Captions marked DELETED (counted above) | {c['deleted']} |",
        "",
        "| Part | Table sheets | Figure sheets | Figure notes |",
        "| --- | --- | --- | --- |",
    ]
    for part, kinds in inventory.by_part().items():
        out.append(
            f"| {part} | {kinds.get('table', 0)} | {kinds.get('figure', 0)} | "
            f"{kinds.get('figure_notes', 0)} |"
        )
    out += ["", f"### Inventory problems ({len(inventory.problems)})", ""]
    out += [f"- {p}" for p in inventory.problems] or ["None."]
    untitled = [i for i in inventory.items if i.kind == "table_untitled"]
    out += ["", f"### Untitled tables ({len(untitled)})", ""]
    out += [
        f"- PDF page {i.pdf_page} ({i.page_label}), Section {i.section or '-'}: "
        f"{', '.join(f'{v:.0f}' for v in i.caption_bbox or ())}; {i.title}"
        for i in untitled
    ] or ["None."]
    blocks = inventory.other_blocks
    out += ["", f"### Other table blocks on pages with a table caption ({len(blocks)})", ""]
    out += [
        f"- PDF page {b['pdf_page']}: {b['rows']} x {b['cols']} cells at "
        f"{', '.join(f'{v:.0f}' for v in b['bbox'])}; captions on the page: "
        f"{', '.join(b['captions_on_page'])}"
        for b in blocks
    ] or ["None."]
    return "\n".join(out) + "\n"


# Captions


def _captions(page: Page, sections: list[Section]) -> list[InventoryItem]:
    items: list[InventoryItem] = []
    used: set[int] = set()
    for n, line in enumerate(page.lines):
        if n in used:
            continue
        text = normalize_text(line.text)
        notes = _NOTES.match(text)
        if notes and _is_notes_title(line):
            used.add(n)
            items.append(
                InventoryItem(
                    kind="figure_notes",
                    number=_number(notes["number"]),
                    title=_clean(notes["title"]),
                    sheet=None,
                    sheets=None,
                    pdf_page=page.index + 1,
                    page_label=page.label,
                    caption_bbox=_round(line.bbox),
                    section=_section_at(sections, page, line.bbox[1]),
                    id=None,
                )
            )
            continue
        match = _CAPTION.match(text)
        if match is None or not _in_caption_type(line):
            continue
        group = _caption_lines(page, n, used)
        used.update(group)
        lines = [page.lines[k] for k in group]
        full = _clean(" ".join(normalize_text(ln.text) for ln in lines))
        title = _clean(_DELETED.sub(" ", full[_CAPTION.match(full).end() :]))
        live = _clean(" ".join(normalize_text(ln.live_text) for ln in lines))
        struck = any(s.struck and s.text.strip() for ln in lines for s in ln.spans)
        # Texas deletes a table or figure by striking its caption title and adding "DELETED".
        live_title = _DELETED.sub(" ", _SHEET.sub(" ", live[len(match.group(0).strip()) :]))
        deleted = bool(_DELETED.search(full)) or (
            struck and not any(ch.isalnum() for ch in live_title)
        )
        sheet = sheets = None
        if m := _SHEET.search(title):
            sheet, sheets = int(m["sheet"]), int(m["sheets"])
            title = _clean(title[: m.start()] + " " + title[m.end() :])
        kind, number = match["kind"].lower(), _number(match["number"])
        if sheets == 1:
            sheet = sheets = None
        bbox = _union([ln.bbox for ln in lines])
        items.append(
            InventoryItem(
                kind=kind,
                number=number,
                title=title,
                sheet=sheet,
                sheets=sheets,
                pdf_page=page.index + 1,
                page_label=page.label,
                caption_bbox=_round(bbox),
                section=_section_at(sections, page, bbox[1]),
                id=(table_id(number, sheet) if kind == "table" else figure_id(number, sheet)),
                deleted=deleted,
                texas="(TX)" in title,
            )
        )
    return items


def _caption_lines(page: Page, first: int, used: set[int]) -> list[int]:
    """The caption's line and the lines it wraps onto, as indexes into `page.lines`."""
    lines = page.lines
    head = lines[first]
    sizes = _sizes(head)
    group = [first]
    if _SHEET.search(normalize_text(head.text)):
        return group
    left, right = head.bbox[0], head.bbox[2]
    last = head
    while len(group) < MAX_CAPTION_LINES:
        nxt = None
        for k, line in enumerate(lines):
            if k in group or k in used:
                continue
            text = normalize_text(line.text)
            # "(Sheet n of m)" or "DELETED" alone on a line is often set in another font or weight.
            if not (_SHEET.fullmatch(text.strip()) or text.strip() == "DELETED"):
                if not _in_caption_type(line, min_size=0.0):
                    continue
                if _CAPTION.match(text) or _NOTES.match(text):
                    continue
                if not any(abs(s - t) <= WRAP_SIZE_TOLERANCE for s in _sizes(line) for t in sizes):
                    continue
            x0, y0, x1, _ = line.bbox
            size = max(sizes)
            same_row = abs(y0 - last.bbox[1]) < SAME_ROW and x0 >= last.bbox[0]
            below = -WRAP_MAX_OVERLAP * size <= y0 - last.bbox[3] <= WRAP_MAX_GAP * size
            overlap = min(x1, right) - max(x0, left)
            beside = same_row and 0 <= x0 - last.bbox[2] <= size
            if not (beside or (below and overlap >= WRAP_MIN_OVERLAP * min(x1 - x0, right - left))):
                continue
            if nxt is None or line.bbox[1] < lines[nxt].bbox[1]:
                nxt = k
        if nxt is None:
            break
        group.append(nxt)
        last = lines[nxt]
        left, right = min(left, last.bbox[0]), max(right, last.bbox[2])
        if _SHEET.search(normalize_text(last.text)):
            break
    return group


def _in_caption_type(line: Line, min_size: float = CAPTION_MIN_SIZE) -> bool:
    """Bold sans-serif (Arial, Verdana, Helvetica) at caption size: not a bold Times reference."""
    first = next((s for s in line.spans if s.text.strip()), None)
    if first is None or not first.bold or first.font.startswith("TimesNewRoman"):
        return False
    return max(_sizes(line)) >= min_size


def _is_notes_title(line: Line) -> bool:
    first = next((s for s in line.spans if s.text.strip()), None)
    return first is not None and first.bold and first.size >= NOTES_MIN_SIZE


def _sizes(line: Line) -> list[float]:
    return [s.size for s in line.spans if s.text.strip()] or [0.0]


# Sections


def _section_at(sections: list[Section], page: Page, y: float) -> str | None:
    """The Section open at height `y` of `page`: the last one whose heading comes before it."""
    found = None
    for section in sections:
        if section.start_page > page.index:
            break
        if section.end_page < page.index:
            continue
        if section.start_page == page.index:
            top = locate_heading(page, section.id)
            if top is not None and top > y:
                continue
        found = section.id
    return found


# Tables


def _find_tables(pdf_page: pymupdf.Page) -> list[tuple[BBox, int, int]]:
    return [(tuple(t.bbox), t.row_count, t.col_count) for t in pdf_page.find_tables().tables]


def _place_captions(
    items: list[InventoryItem], tables: list[tuple[BBox, int, int]], pdf_page: pymupdf.Page
) -> list[tuple[BBox, int, int]]:
    """Say on which side of its table or figure each caption sits, and pair tables with captions.

    A table PyMuPDF finds just below (or above) a table caption is paired with it, each table with
    one caption, captions above a table first. Any other caption is above its content when
    drawings lie between it and the next caption below (or the page foot), else below it when
    drawings lie above it. A DELETED caption has nothing under it and no position. Returns the
    tables no caption took.
    """
    free = list(tables)
    for side in ("above", "below"):
        for item in items:
            if item.kind != "table" or item.deleted or item.caption_position is not None:
                continue
            cx0, cy0, cx1, cy1 = item.caption_bbox
            best = None
            for table in free:
                x0, y0, x1, y1 = table[0]
                if min(x1, cx1) - max(x0, cx0) <= 0:
                    continue
                if side == "above" and y0 >= cy1 - SAME_ROW:
                    gap = y0 - cy1
                elif side == "below" and y1 <= cy0 + SAME_ROW:
                    gap = cy0 - y1
                else:
                    continue
                if gap <= TABLE_CAPTION_GAP and (best is None or gap < best[0]):
                    best = (gap, table)
            if best is not None:
                free.remove(best[1])
                item.caption_position, item.table_bbox = side, _round(best[1][0])
    todo = [
        i
        for i in items
        if i.kind in ("table", "figure") and i.caption_position is None and not i.deleted
    ]
    if not todo:
        return free
    drawn = _drawn(pdf_page)
    floor = pdf_page.rect.height - FOOTER_BAND
    for item in todo:
        cx0, cy0, cx1, cy1 = item.caption_bbox
        later = [
            i.caption_bbox[1]
            for i in items
            if i is not item
            and i.caption_bbox[1] > cy1 - SAME_ROW
            and min(i.caption_bbox[2], cx1) - max(i.caption_bbox[0], cx0) > 0
        ]
        limit = min(later, default=floor)

        column = [r for r in drawn if min(r[2], cx1) - max(r[0], cx0) > 0]
        if any(r[1] >= cy1 - SAME_ROW and r[3] <= limit for r in column):
            item.caption_position = "above"
        elif any(r[3] <= cy0 + SAME_ROW for r in column):
            item.caption_position = "below"
    return free


def _drawn(pdf_page: pymupdf.Page) -> list[BBox]:
    """The boxes of the page's vector drawings, less white fills and full-page frames."""
    out = []
    for d in pdf_page.get_drawings():
        r = d["rect"]
        if d.get("color") is None and d.get("fill") in (None, (1.0, 1.0, 1.0)):
            continue
        if r.width >= pdf_page.rect.width - 20 and r.height >= pdf_page.rect.height - 20:
            continue
        out.append((r.x0, r.y0, r.x1, r.y1))
    return out


def _untitled(
    page: Page,
    bbox: BBox,
    sections: list[Section],
    rows: int,
    cols: int,
    captions: list[InventoryItem],
) -> InventoryItem:
    """A table with no caption, described by its size, the figure above it and its first words."""
    inside = " ".join(normalize_text(ln.text) for ln in page.lines if _inside(ln.bbox, bbox))
    title = f"{rows} x {cols} cells"
    above = [i for i in captions if i.kind == "figure" and i.caption_bbox[3] <= bbox[1] + SAME_ROW]
    if above:
        title += f" under Figure {max(above, key=lambda i: i.caption_bbox[3]).number}"
    if words := _clean(inside):
        title += f"; starts {words[:60]!r}"
    return InventoryItem(
        kind="table_untitled",
        number=None,
        title=title,
        sheet=None,
        sheets=None,
        pdf_page=page.index + 1,
        page_label=page.label,
        caption_bbox=_round(bbox),
        section=_section_at(sections, page, bbox[1]),
        id=None,
        table_bbox=_round(bbox),
    )


# Helpers


def _number(raw: str) -> str:
    """A printed number as ids write it: a hyphen for any dash, an upper-case letter suffix."""
    number = re.sub(_DASH, "-", raw)
    return number[:-1] + number[-1].upper() if number[-1].isalpha() else number


def _clean(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _union(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _inside(inner: BBox, outer: BBox) -> bool:
    """Whether the centre of `inner` lies in `outer`."""
    x, y = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= x <= outer[2] and outer[1] <= y <= outer[3]


def _round(bbox: BBox) -> BBox:
    return tuple(round(v, 2) for v in bbox)
