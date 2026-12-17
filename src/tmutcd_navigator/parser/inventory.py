"""Table and figure inventory: every table sheet, figure sheet and figure-notes page in the manual.

A caption is a bold sans-serif line that starts with the number and a period, "Table 2B-1." or
"Figure 6P-2."; body sentences that start the same way are references, not captions (a wrapped
paragraph line can be nothing but "Figure 3B-9.", in bold or regular Times). A caption may wrap
over two lines, and "(Sheet n of m)" may sit on the second one. One caption prints an en dash
(Table 8B–1), and numbers may carry an upper-case letter suffix (6B-4A). Tables and figures are
vector drawings with no raster images; a table with no caption is found by the grid of its thin
ruled lines. "Notes for Figure ..." pages are figure notes, listed separately.
"""

import json
import re
from dataclasses import asdict, dataclass

import pymupdf

from tmutcd_navigator.parser.ids import figure_id, table_id
from tmutcd_navigator.parser.pages import BBox, Line, Page, load_page, normalize_text
from tmutcd_navigator.parser.structure import Section

# A caption: "Table 2B-1." / "Figure 6B-4A." at the start of the line. The number may carry a
# letter suffix (upper case in 6B-4A, 2H-11A) and one caption in the manual prints an en dash
# (Table 8B–1), so every dash the manual uses is accepted and normalized to a hyphen.
_CAPTION = re.compile(
    r"^(?P<kind>Table|Figure) (?P<chapter>\d[A-Z])(?P<dash>[‐‑‒–—−-])(?P<serial>\d+)"
    r"(?P<suffix>[A-Za-z]?)\."
)
_SHEET = re.compile(r"\(Sheet (?P<n>\d+) of (?P<m>\d+)\)")
_NOTES = re.compile(r"^Notes for Figure (\d[A-Z])[‐‑‒–—−-](\d+[A-Za-z]?)\b")
_ROMAN = re.compile(r"^[ivxlcdm]+$")
# A legend entry under a figure caption ("A – Typical position"): it looks like a wrapped title
# but belongs to the figure below.
_LEGEND = re.compile(r"^[A-Za-z]\s*[–—-]")
_HEADING = re.compile(r"^Section \d[A-Z]\.\d{2}[A-Z]?(?=[ \t]|$)")
_NUMBER_FONT = re.compile(r"^Arial(?!.*Bold)", re.IGNORECASE)
_TWO_DIGITS = re.compile(r"\s*(\d{2})\s*")
_WHITESPACE = re.compile(r"\s+")

# Measured over the manual: caption spans run 10.0-12.8 pt (Texas pages set some at 10.0) while
# figure labels are 9 pt or less, and table header cells below a caption are 10 pt or less; a
# wrapped title line is set at the caption's own size.
CAPTION_MIN_SIZE = 9.5
CONT_SIZE = 10.0
# Top-to-top distance (points) from a caption line to its wrapped continuation line; the
# manual's largest is ~29 pt.
PITCH_MAX = 30.0
# find_tables: a table is a cluster of thin ruled lines (0.3-1.0 pt) whose rows sit at most
# 80 pt apart (table rows are ~12-25 pt; graph grids and figure frames are farther apart).
TABLE_STROKE = (0.3, 1.0)
TABLE_MAX_ROW_GAP = 80.0
TABLE_MIN_SIZE = (40.0, 12.0)  # width x height in points
TABLE_MIN_ROWS = 4  # distinct ruled lines: 4 across the width, 3 down the height


@dataclass
class InventoryItem:
    """One sheet of a table or figure, or a figure-notes page."""

    kind: str  # "table", "figure", "figure_notes" or "table_untitled"
    number: str | None  # "2B-1", "6B-4A"; None for untitled tables
    title: str | None  # normalized caption text, without the "(Sheet n of m)" part
    sheet: int | None  # 1-based, from "(Sheet n of m)"; None when the caption has no marker
    sheets: int | None  # m of "(Sheet n of m)"
    pdf_page: int  # 1-based PDF page
    page_label: str  # printed page label
    caption_bbox: BBox | None  # the caption lines' box, or the table's box for untitled tables
    section: Section | None  # the Section whose page range holds it
    id: str | None  # via ids.py; None for untitled tables and figure notes


def build_inventory(doc: pymupdf.Document, sections: list[Section]) -> list[InventoryItem]:
    """Every table sheet, figure sheet and figure-notes page, in document order."""
    section_at = {p: s for s in sections for p in range(s.start_page, s.end_page + 1)}
    items: list[InventoryItem] = []
    table_caption_pages: set[int] = set()
    for index in range(len(doc)):
        label = doc[index].get_label()
        if label.startswith("TC-") or _ROMAN.match(label):
            continue  # the table of contents
        page = load_page(doc, index)
        section = section_at.get(index)
        for n, _line in enumerate(page.lines):
            if not _is_caption_start(page, n):
                continue
            caption = _caption_lines(page, n)
            item = _caption_item(page, caption, section)
            items.append(item)
            if item.kind == "table":
                table_caption_pages.add(index)
        if index not in table_caption_pages:
            for bbox in find_tables(doc[index], page.lines):
                items.append(
                    InventoryItem(
                        kind="table_untitled",
                        number=None,
                        title=None,
                        sheet=None,
                        sheets=None,
                        pdf_page=index + 1,
                        page_label=label,
                        caption_bbox=bbox,
                        section=section,
                        id=None,
                    )
                )
    for page_no, number in _figure_notes_pages(doc, sections).items():
        section = section_at.get(page_no - 1)
        items.append(
            InventoryItem(
                kind="figure_notes",
                number=number,
                title=None,
                sheet=None,
                sheets=None,
                pdf_page=page_no,
                page_label=doc[page_no - 1].get_label(),
                caption_bbox=None,
                section=section,
                id=None,
            )
        )
    return sorted(items, key=lambda i: (i.pdf_page, (i.caption_bbox[1] if i.caption_bbox else 0)))


def check_inventory(items: list[InventoryItem]) -> list[str]:
    """The consistency problems of an inventory, as report lines (nothing is raised).

    Every sheeted table or figure must print sheets 1..m exactly once, with one sheet count; a
    number with the same sheet number on two pages is a problem. A caption without a sheet
    marker that repeats on the next page is a table or figure that spans pages (Table 1D-2),
    not a problem.
    """
    problems: list[str] = []
    by_number: dict[tuple[str, str], list[InventoryItem]] = {}
    for item in items:
        if item.kind in ("table", "figure") and item.number:
            by_number.setdefault((item.kind, item.number), []).append(item)
    for (kind, number), occ in sorted(by_number.items()):
        label = f"{'Table' if kind == 'table' else 'Figure'} {number}"
        sheeted = [i.sheet for i in occ if i.sheet is not None]
        if not sheeted:
            continue
        totals = sorted({i.sheets for i in occ if i.sheets is not None})
        if len(totals) > 1:
            problems.append(f"{label}: inconsistent sheet counts {totals}")
            continue
        total = totals[0]
        have = sorted(sheeted)
        missing = [n for n in range(1, total + 1) if n not in have]
        repeated = [n for n in range(1, total + 1) if have.count(n) > 1]
        beyond = [n for n in have if n > total]
        if missing:
            problems.append(f"{label}: sheet(s) {missing} missing from the printed 1-{total}")
        if repeated:
            problems.append(f"{label}: sheet(s) {repeated} printed more than once")
        if beyond:
            problems.append(f"{label}: sheet(s) {beyond} printed beyond 1-{total}")
        unmarked = [i.pdf_page for i in occ if i.sheet is None]
        if unmarked:
            problems.append(f"{label}: also printed without a sheet marker on page(s) {unmarked}")
    return problems


def inventory_summary(items: list[InventoryItem], problems: list[str]) -> dict:
    """The summary block of inventory.json: counts by kind and Part, and the problems."""
    by_kind = {kind: 0 for kind in ("table", "figure", "figure_notes", "table_untitled")}
    by_part: dict[str, dict[str, int]] = {}
    for item in items:
        by_kind[item.kind] = by_kind.get(item.kind, 0) + 1
        if item.kind not in ("table", "figure"):
            continue
        part = item.section.part if item.section is not None else None
        counts = by_part.setdefault(str(part), {"tables": 0, "figures": 0})
        counts["tables" if item.kind == "table" else "figures"] += 1
    return {"counts_by_kind": by_kind, "counts_by_part": by_part, "problems": problems}


def write_inventory(path, items: list[InventoryItem], problems: list[str]) -> None:
    """The inventory as JSON: the items as dicts, plus the summary block."""
    doc = {
        "items": [
            {**asdict(item), "section": asdict(item.section) if item.section else None}
            for item in items
        ],
        "summary": inventory_summary(items, problems),
    }
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")


def inventory_markdown(items: list[InventoryItem], problems: list[str]) -> str:
    """The Markdown section for report.md: the counts and every problem."""
    summary = inventory_summary(items, problems)
    kinds = summary["counts_by_kind"]
    tables = [i for i in items if i.kind == "table"]
    figures = [i for i in items if i.kind == "figure"]
    multi_page = {
        f"{'Table' if i.kind == 'table' else 'Figure'} {i.number}"
        for i in items
        if i.kind in ("table", "figure")
        and i.sheet is None
        and sum(1 for j in items if j.kind == i.kind and j.number == i.number and j.sheet is None)
        > 1
    }
    out = [
        f"- Table sheets: {kinds['table']} caption lines, for {len({i.number for i in tables})} "
        f"distinct tables",
        f"- Figure sheets: {kinds['figure']} caption lines, for {len({i.number for i in figures})} "
        f"distinct figures",
        f"- Tables or figures spanning pages without sheet markers: {len(multi_page)}",
        f"- Figure notes pages: {kinds['figure_notes']}",
        f"- Untitled tables: {kinds['table_untitled']}",
    ]
    if any(i.section is not None for i in items):
        parts = []
        for part in sorted(
            (i.section.part for i in items if i.kind in ("table", "figure") and i.section),
            key=lambda p: (p is None, p),
        ):
            counts = summary["counts_by_part"].get(str(part), {})
            if counts:
                parts.append(
                    f"Part {part}: {counts['tables']} table sheets, "
                    f"{counts['figures']} figure sheets"
                )
        if parts:
            out.append("- " + "; ".join(parts))
    if problems:
        out.append(f"- Problems: {len(problems)}")
        out += [f"  - {p}" for p in problems]
    else:
        out.append("- Problems: none")
    return "\n".join(out)


def find_tables(pdf_page: pymupdf.Page, lines: list[Line]) -> list[BBox]:
    """The boxes of the tables drawn on a page, found by their grid of thin ruled lines.

    A table is a cluster of 0.3-1.0 pt line segments with at least TABLE_MIN_ROWS ruled lines
    across and three down, compact rows (no gap over 80 pt), where most ruled lines run the
    length of the box (figure frames and callout boxes do not) and text runs down most of the
    box (graphs and signs mostly do not).
    """
    out: list[BBox] = []
    for xs0, ys0, xs1, ys1 in _table_clusters(pdf_page):
        width, height = xs1 - xs0, ys1 - ys0
        if width < TABLE_MIN_SIZE[0] or height < TABLE_MIN_SIZE[1]:
            continue
        inside = [
            ln.bbox
            for ln in lines
            if xs0 <= (ln.bbox[0] + ln.bbox[2]) / 2 <= xs1
            and ys0 <= (ln.bbox[1] + ln.bbox[3]) / 2 <= ys1
            and normalize_text(ln.text).strip()
        ]
        if not inside:
            continue
        top = min(b[1] for b in inside)
        bottom = max(b[3] for b in inside)
        if bottom - top < 0.5 * height:
            continue  # no text running down the box: a graph, a sign, a frame
        out.append((xs0, ys0, xs1, ys1))
    return out


# Captions


def _is_caption_start(page: Page, n: int) -> bool:
    """Whether page.lines[n] starts a caption: the number and period in the caption font."""
    line = page.lines[n]
    text = normalize_text(line.text).strip()
    if not _CAPTION.match(text):
        return False
    main = _main_span(line)
    # Body text is Times (bold or not): a wrapped paragraph line can be nothing but
    # "Figure 3B-9." (paragraph 3B.07, 07.03 and 6L.09 all end a sentence on the number), so
    # only the bold sans-serif caption font counts.
    return (
        main is not None
        and main.bold
        and not main.font.startswith("TimesNewRoman")
        and main.size >= CAPTION_MIN_SIZE
    )


def _caption_lines(page: Page, n: int) -> list[Line]:
    """The lines of the caption that starts at page.lines[n], including its wrapped lines.

    A continuation is the nearest bold sans-serif line a little further down, centred on the
    same axis (a centred wrap can start to the left of the first line's start, so the window
    is centred, not the first line's box), set at the caption's own size (table header cells
    below a caption are 2 pt or more smaller).
    """
    first = page.lines[n]
    lines = [first]
    taken = {id(first)}
    main0 = _main_span(first)
    centre = (first.bbox[0] + first.bbox[2]) / 2
    reach = (first.bbox[2] - first.bbox[0]) / 2 + 10.0
    while True:
        best, best_pitch = None, 0.0
        for line in page.lines:
            if id(line) in taken:
                continue
            pitch = line.bbox[1] - lines[-1].bbox[1]
            if not 0 < pitch <= PITCH_MAX:
                continue
            if abs((line.bbox[0] + line.bbox[2]) / 2 - centre) > reach:
                continue
            text = normalize_text(line.text).strip()
            if _CAPTION.match(text) or _LEGEND.match(text):
                continue
            if _SHEET.fullmatch(text):
                # A lone "(Sheet n of m)" line: the marker of a caption whose title
                # wrapped onto its own line, printed in the roman caption font.
                if best is None or pitch < best_pitch:
                    best, best_pitch = line, pitch
                continue
            main = _main_span(line)
            min_size = max(CONT_SIZE, main0.size - 1.0)
            if (
                main is None
                or not main.bold
                or main.font.startswith("TimesNewRoman")
                or main.size < min_size
            ):
                continue
            if _has_sibling(line, page.lines):
                continue
            if best is None or pitch < best_pitch:
                best, best_pitch = line, pitch
        if best is None:
            return lines
        lines.append(best)
        taken.add(id(best))


def _has_sibling(line: Line, lines: list[Line]) -> bool:
    """Whether another line stands on the same row apart horizontally: table header cells
    and figure subplot titles do, wrapped caption lines do not."""
    for other in lines:
        if other is line or not normalize_text(other.text).strip():
            continue
        if abs(other.bbox[1] - line.bbox[1]) < 2.0 and abs(other.bbox[0] - line.bbox[0]) > 30.0:
            return True
    return False


def _caption_item(page: Page, caption: list[Line], section: Section | None) -> InventoryItem:
    raw = " ".join(normalize_text(line.text).strip() for line in caption)
    m = _CAPTION.match(raw)
    number = f"{m['chapter']}-{m['serial']}{m['suffix']}"
    body = raw[m.end() :]
    sm = _SHEET.search(body)
    sheet = int(sm["n"]) if sm else None
    sheets = int(sm["m"]) if sm else None
    title = _WHITESPACE.sub(" ", _SHEET.sub("", body)).strip() or None
    kind = "table" if m["kind"] == "Table" else "figure"
    id = None
    if kind == "table":
        id = table_id(number, sheet)
    else:
        id = figure_id(number, sheet)
    bbox = _union([line.bbox for line in caption])
    return InventoryItem(
        kind=kind,
        number=number,
        title=title,
        sheet=sheet,
        sheets=sheets,
        pdf_page=page.index + 1,
        page_label=page.label,
        caption_bbox=bbox,
        section=section,
        id=id,
    )


# Figure notes


def _figure_notes_pages(doc: pymupdf.Document, sections: list[Section]) -> dict[int, str]:
    """1-based body pages of figure notes, each with its figure number.

    A "Notes for Figure ..." title starts the notes and a real paragraph number or Section
    heading ends them, the same way the paragraph extractor does; a page counts when a line of
    it is notes, so continuation pages without a title are in too.
    """
    if not sections:
        return {}
    notes = False
    number: str | None = None
    out: dict[int, str] = {}
    for index in range(sections[0].start_page, len(doc)):
        for line in load_page(doc, index).lines:
            main = _main_span(line)
            if main is None or not main.bold:
                continue
            m = _NOTES.match(normalize_text(line.text).strip())
            if m:
                notes, number = True, f"{m[1]}-{m[2]}"
                out.setdefault(index + 1, number)
                continue
            if notes:
                out.setdefault(index + 1, number)
                if _is_heading_line(line) or _paragraph_number(line) is not None:
                    notes = False
    return out


def _is_heading_line(line: Line) -> bool:
    if line.bbox[0] > 58.0:
        return False
    first = next((s for s in line.spans if s.text.strip()), None)
    return (
        first is not None
        and first.bold
        and bool(_HEADING.match(normalize_text(line.text).lstrip()))
    )


def _paragraph_number(line: Line) -> int | None:
    """The paragraph number printed at the start of `line`, by position and font (as the
    paragraph extractor finds it)."""
    first = next((s for s in line.spans if s.text.strip()), None)
    if first is None or not 52.0 <= first.bbox[0] <= 57.0:
        return None
    if not 6.5 <= first.size <= 7.5 or first.bold or not _NUMBER_FONT.match(first.font):
        return None
    m = _TWO_DIGITS.fullmatch(first.text)
    return int(m[1]) if m else None


# Helpers


def _main_span(line: Line):
    spans = [s for s in line.spans if s.text.strip()]
    return max(spans, key=lambda s: len(s.text.strip())) if spans else None


def _union(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


# find_tables


def _table_clusters(pdf_page: pymupdf.Page) -> list[tuple[float, float, float, float]]:
    """The boxes of clusters of thin ruled lines that could be a table grid."""
    segments: list[tuple[float, float, float, float]] = []
    for drawing in pdf_page.get_drawings():
        if drawing["type"] != "s":
            continue
        stroke = drawing.get("width") or 0.0
        if not TABLE_STROKE[0] <= stroke <= TABLE_STROKE[1]:
            continue
        for item in drawing["items"]:
            if item[0] != "l":
                continue
            a, b = item[1], item[2]
            if abs(a.y - b.y) < 0.5:
                segments.append((min(a.x, b.x), a.y, max(a.x, b.x), a.y))
            elif abs(a.x - b.x) < 0.5:
                segments.append((a.x, min(a.y, b.y), a.x, max(a.y, b.y)))
    parent = list(range(len(segments)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    # Segments whose ends stand close are one drawn structure; a grid of a table is one
    # cluster, and so is one figure.
    for i in range(len(segments)):
        ax0, ay0, ax1, ay1 = segments[i]
        for j in range(i + 1, len(segments)):
            bx0, by0, bx1, by1 = segments[j]
            if (ax0 - 2 <= bx0 <= ax1 + 2 or ax0 - 2 <= bx1 <= ax1 + 2) and (
                ay0 - 2 <= by0 <= ay1 + 2 or ay0 - 2 <= by1 <= ay1 + 2
            ):
                union(i, j)
    clusters: dict[int, list[int]] = {}
    for i in range(len(segments)):
        clusters.setdefault(find(i), []).append(i)
    out: list[tuple[float, float, float, float]] = []
    for idxs in clusters.values():
        box = _union([segments[i] for i in idxs])
        rows = {round(segments[i][1], 1) for i in idxs if segments[i][1] == segments[i][3]}
        cols = {round(segments[i][0], 1) for i in idxs if segments[i][0] == segments[i][2]}
        if len(rows) < TABLE_MIN_ROWS or len(cols) < 3:
            continue
        width, height = box[2] - box[0], box[3] - box[1]
        ys = sorted(rows)
        if max(b - a for a, b in zip(ys, ys[1:], strict=False)) > TABLE_MAX_ROW_GAP:
            continue
        # Each ruled line of a table row runs most of the way across the box; the table's
        # grid is often drawn cell by cell, so the row's segments are united, not measured
        # one by one. Figure frames and graphs mostly leave their rows and columns ragged.
        row_cover = [
            _union_length(
                [
                    (segments[i][0], segments[i][2])
                    for i in idxs
                    if round(segments[i][1], 1) == y and segments[i][1] == segments[i][3]
                ]
            )
            for y in ys
        ]
        col_cover = [
            _union_length(
                [
                    (segments[i][1], segments[i][3])
                    for i in idxs
                    if round(segments[i][0], 1) == x and segments[i][0] == segments[i][2]
                ]
            )
            for x in sorted(cols)
        ]
        if sum(1 for c in row_cover if c >= 0.6 * width) < 0.6 * len(row_cover):
            continue
        if sum(1 for c in col_cover if c >= 0.6 * height) < 0.6 * len(col_cover):
            continue
        out.append(box)
    return out


def _union_length(intervals: list[tuple[float, float]]) -> float:
    """The length covered by the united intervals."""
    if not intervals:
        return 0.0
    total = 0.0
    start, end = sorted(intervals)[0]
    for nxt_start, nxt_end in sorted(intervals)[1:]:
        if nxt_start > end:
            total += end - start
            start, end = nxt_start, nxt_end
        else:
            end = max(end, nxt_end)
    return total + (end - start)
