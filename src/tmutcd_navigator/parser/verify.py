"""Checks that prove a parse lossless: every character accounted for, every unit's text on its
pages, ids unique, every Section covered or explained, every box on its page.

Pure functions over text and units: the caller reads the PDF and passes text in, with the
normalization to apply (`pages.normalize_text`), so nothing here needs PyMuPDF.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from tmutcd_navigator.parser.accounting import PageLines
from tmutcd_navigator.parser.units import Region, Unit

type Normalize = Callable[[str], str]

# Check names, as the report shows them.
PAGE_MODEL = "Page text = page model lines"
ACCOUNTING = "Line accounting adds up"
LOSSLESS = "Units lossless (text = claimed lines)"
SUBSTRING = "Unit text in its claimed lines, in order"
PAGE_ORDER = "Unit text in page text, PyMuPDF order"
PDFTOTEXT = "pdftotext cross-check"
UNIQUE_IDS = "Unique ids, sentences 1..n"
BBOXES = "Boxes inside their pages"

# Roles whose text no unit holds yet: figure and table text, figure notes.
UNEXTRACTED_ROLES = ("unassigned", "break", "skipped")

# A box may stick out of its page by this much (points): PyMuPDF line boxes include the glyphs'
# ascent and descent, which can reach past a page edge by a fraction of a point.
BBOX_TOLERANCE = 0.5

_SPACE = re.compile(r"\s")


def _same(text: str) -> str:
    return text


@dataclass
class Finding:
    """One failure (or informational item) of a check."""

    check: str
    page: int | None  # 1-based PDF page, when the finding is about one page
    subject: str  # a unit or Section id, or ""
    detail: str


def chars(text: str, normalize: Normalize = _same) -> Counter[str]:
    """The multiset of non-space characters of `text`, after `normalize`."""
    return Counter(_SPACE.sub("", normalize(text)))


def squeeze(text: str, normalize: Normalize = _same) -> str:
    """`text` normalized, with every whitespace character removed."""
    return _SPACE.sub("", normalize(text))


def describe(missing: Counter[str], extra: Counter[str], limit: int = 8) -> str:
    """A short account of a character difference: what is missing, what is extra."""
    parts = []
    for name, diff in (("missing", missing), ("extra", extra)):
        if diff:
            top = ", ".join(f"{c!r} x{n}" for c, n in diff.most_common(limit))
            more = len(diff) - limit
            parts.append(
                f"{name} {sum(diff.values())}: {top}" + (f" (+{more} more)" if more > 0 else "")
            )
    return "; ".join(parts)


def _diff(page: int | None, check: str, subject: str, want: Counter, got: Counter, what: str):
    missing, extra = want - got, got - want
    if not missing and not extra:
        return []
    return [Finding(check, page, subject, f"{what}: {describe(missing, extra)}")]


def check_page_model(acc: PageLines, page_text: str, normalize: Normalize = _same) -> list[Finding]:
    """The page's own text (PyMuPDF) holds exactly the characters of its body and furniture
    lines."""
    lines = chars("".join(acc.lines + acc.removed), normalize)
    return _diff(acc.page, PAGE_MODEL, "", chars(page_text, normalize), lines, "lines vs page text")


def check_accounting(acc: PageLines, normalize: Normalize = _same) -> list[Finding]:
    """The pieces of a page hold exactly the characters of its lines: every line is accounted
    for, once."""
    want: Counter[str] = Counter()
    for line in acc.lines + acc.removed:
        want += chars(line, normalize)
    got: Counter[str] = Counter()
    for piece in acc.pieces:
        got += chars(piece.text, normalize)
    return _diff(acc.page, ACCOUNTING, "", want, got, "pieces vs lines")


def claimed(pages: Iterable[PageLines]) -> dict[str, list[tuple[int, str, str]]]:
    """For each unit id, its paragraph and table pieces in reading order as (page, text, live
    text)."""
    out: dict[str, list[tuple[int, str, str]]] = {}
    for acc in pages:
        for piece in acc.pieces:
            if piece.unit is not None and piece.role in ("paragraph", "table"):
                out.setdefault(piece.unit, []).append((acc.page, piece.text, piece.live))
    return out


def unit_chars(unit: Unit, normalize: Normalize = _same) -> Counter[str]:
    """Every character a unit holds: its live text and its struck fragments.

    A table unit's text joins cells with " | ", so its characters are counted from the
    structured fields instead: the header rows, the cells, the footnote markers, the struck
    fragments and the notes.
    """
    if unit.kind == "table_sheet":
        total: Counter[str] = Counter()
        for row in unit.header_rows or []:
            for cell in row:
                total += chars(cell, normalize)
        for row in unit.rows or []:
            for cell in row["cells"]:
                total += chars(cell, normalize)
            for piece in row.get("footnotes") or []:
                total += chars(piece, normalize)
            for piece in row.get("struck") or []:
                total += chars(piece, normalize)
        for note in unit.notes or []:
            total += chars(note, normalize)
        return total
    total = chars(unit.text, normalize)
    for fragment in unit.struck:
        total += chars(fragment, normalize)
    return total


def check_lossless(
    units: Sequence[Unit], pages: Iterable[PageLines], normalize: Normalize = _same
) -> list[Finding]:
    """Each unit holds exactly the characters of the lines it claimed (less the paragraph
    number): nothing lost, nothing invented."""
    by_unit = claimed(pages)
    findings: list[Finding] = []
    for unit in units:
        pieces = by_unit.get(unit.id)
        page = unit.pdf_pages[0] if unit.pdf_pages else None
        if not pieces:
            findings.append(Finding(LOSSLESS, page, unit.id, "claimed no lines"))
            continue
        want: Counter[str] = Counter()
        for _, text, _ in pieces:
            want += chars(text, normalize)
        findings += _diff(page, LOSSLESS, unit.id, want, unit_chars(unit, normalize), "unit")
    return findings


def check_substrings(
    units: Sequence[Unit], pages: Iterable[PageLines], normalize: Normalize = _same
) -> list[Finding]:
    """Each paragraph unit's live text is one contiguous run of the live text of its claimed
    lines. Table units hold their cells, not a run, so they are out of this check."""
    by_unit = claimed(pages)
    findings = []
    for unit in units:
        if unit.kind != "paragraph":
            continue
        source = "".join(squeeze(live, normalize) for _, _, live in by_unit.get(unit.id, []))
        text = squeeze(unit.text, normalize)
        if text not in source:
            page = unit.pdf_pages[0] if unit.pdf_pages else None
            where = _first_difference(text, source)
            findings.append(Finding(SUBSTRING, page, unit.id, where))
    return findings


def check_page_order(
    units: Sequence[Unit], page_texts: dict[int, str], normalize: Normalize = _same
) -> list[Finding]:
    """Informational: each paragraph unit's text (each sentence, where text is struck) appears
    as one run in its pages' text in PyMuPDF's own reading order. Figure labels printed between
    two lines of a paragraph break the run without anything being wrong; table units hold their
    cells, not a run, so they are out of this check."""
    findings = []
    for unit in units:
        if unit.kind != "paragraph":
            continue
        source = "".join(squeeze(page_texts.get(p, ""), normalize) for p in unit.pdf_pages)
        if unit.struck and unit.sentences:
            texts = [s.text for s in unit.sentences if not s.struck]
        else:
            texts = [unit.text]
        for text in texts:
            text = squeeze(text, normalize)
            if text not in source:
                page = unit.pdf_pages[0] if unit.pdf_pages else None
                findings.append(Finding(PAGE_ORDER, page, unit.id, _first_difference(text, source)))
                break
    return findings


def _first_difference(text: str, source: str) -> str:
    """Where `text` stops matching `source`: the longest prefix of it found there."""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text[:mid] in source:
            lo = mid
        else:
            hi = mid - 1
    return f"matches {lo} of {len(text)} characters, then {text[lo : lo + 30]!r}"


def check_unique_ids(units: Sequence[Unit]) -> list[Finding]:
    """Unit ids are unique and each unit's sentences are numbered 1..n."""
    findings = []
    for uid, n in sorted(Counter(u.id for u in units).items()):
        if n > 1:
            findings.append(Finding(UNIQUE_IDS, None, uid, f"id used by {n} units"))
    for unit in units:
        if unit.sentences is None:
            continue
        numbers = [s.n for s in unit.sentences]
        if numbers != list(range(1, len(numbers) + 1)):
            page = unit.pdf_pages[0] if unit.pdf_pages else None
            findings.append(Finding(UNIQUE_IDS, page, unit.id, f"sentence numbers {numbers}"))
    return findings


def check_bboxes(units: Sequence[Unit], sizes: dict[int, tuple[float, float]]) -> list[Finding]:
    """Every paragraph and sentence box lies on one of its unit's pages, inside the page."""
    findings = []
    for unit in units:
        regions: list[tuple[str, Region]] = [("paragraph", r) for r in unit.spans]
        for s in unit.sentences or []:
            regions += [(f"sentence {s.n}", r) for r in s.spans]
        for what, region in regions:
            problem = _box_problem(unit, region, sizes)
            if problem:
                findings.append(Finding(BBOXES, region.page, unit.id, f"{what} box {problem}"))
    return findings


def _box_problem(unit: Unit, region: Region, sizes: dict[int, tuple[float, float]]) -> str:
    x0, y0, x1, y1 = region.bbox
    box = f"({x0:.1f}, {y0:.1f}, {x1:.1f}, {y1:.1f})"
    if region.page not in unit.pdf_pages:
        return f"{box} on page {region.page}, not one of the unit's pages {unit.pdf_pages}"
    if region.page not in sizes:
        return f"{box} on page {region.page}, which has no known size"
    width, height = sizes[region.page]
    t = BBOX_TOLERANCE
    if not (x0 <= x1 and y0 <= y1):
        return f"{box} is inverted"
    if x0 < -t or y0 < -t or x1 > width + t or y1 > height + t:
        return f"{box} is outside the {width:g} x {height:g} page"
    return ""


class SectionLike(Protocol):
    id: str
    title: str
    deleted: bool


@dataclass
class EmptySection:
    """A Section with no unit, and whether the manual deleted it."""

    id: str
    title: str
    deleted: bool


def empty_sections(sections: Sequence[SectionLike], units: Sequence[Unit]) -> list[EmptySection]:
    """Sections that no unit belongs to, in document order. A Section counts as deleted when its
    title is struck through or reads "DELETED"."""
    found = {u.section for u in units}
    return [
        EmptySection(s.id, s.title, bool(s.deleted) or "DELETED" in s.title.upper())
        for s in sections
        if s.id not in found
    ]


@dataclass
class NumberGap:
    """A Section whose paragraph numbers do not run 1..n in order."""

    section: str
    numbers: list[int]
    missing: list[int]
    out_of_order: bool


def number_gaps(units: Sequence[Unit]) -> list[NumberGap]:
    """Sections whose paragraph numbers skip a number or run out of order, in document order."""
    by_section: dict[str, list[int]] = {}
    for unit in units:
        if unit.kind == "paragraph" and unit.section and isinstance(unit.number, int):
            by_section.setdefault(unit.section, []).append(unit.number)
    gaps = []
    for section, numbers in by_section.items():
        missing = sorted(set(range(1, max(numbers) + 1)) - set(numbers))
        out_of_order = numbers != sorted(numbers)
        if missing or out_of_order:
            gaps.append(NumberGap(section, numbers, missing, out_of_order))
    return gaps


def unextracted(acc: PageLines, normalize: Normalize = _same) -> dict[str, int]:
    """Non-space characters on a page that no unit holds yet, by role."""
    out = dict.fromkeys(UNEXTRACTED_ROLES, 0)
    for piece in acc.pieces:
        if piece.role in out:
            out[piece.role] += len(squeeze(piece.text, normalize))
    return out


def split_pdftotext(output: str, count: int) -> list[str]:
    """pdftotext's output for `count` pages, one string per page (it ends each page with a form
    feed)."""
    pages = output.split("\f")
    if len(pages) != count + 1 or pages[-1].strip():
        raise ValueError(f"pdftotext gave {len(pages) - 1} pages, expected {count}")
    return pages[:count]


@dataclass
class TextComparison:
    """PyMuPDF's text of a page against poppler's, with the explained differences set aside."""

    page: int
    only_pymupdf: Counter[str]  # unexplained
    only_poppler: Counter[str]  # unexplained
    explained: dict[str, int] = field(default_factory=dict)  # reason -> characters

    @property
    def beyond_tolerance(self) -> bool:
        return bool(self.only_pymupdf or self.only_poppler)


def compare_texts(
    page: int,
    pymupdf_text: Counter[str],
    poppler_text: Counter[str],
    pymupdf_extra: Sequence[tuple[str, Counter[str]]] = (),
    poppler_extra: Sequence[tuple[str, Counter[str]]] = (),
) -> TextComparison:
    """Compare two character multisets of one page.

    `pymupdf_extra` and `poppler_extra` are (reason, allowance) pairs, applied in order: up to its
    allowance of each character, a difference on that side is explained by the reason.
    """
    only = {"pymupdf": pymupdf_text - poppler_text, "poppler": poppler_text - pymupdf_text}
    explained: dict[str, int] = {}
    for side, extras in (("pymupdf", pymupdf_extra), ("poppler", poppler_extra)):
        for reason, allowance in extras:
            taken = only[side] & allowance
            if taken:
                explained[reason] = explained.get(reason, 0) + sum(taken.values())
                only[side] -= taken
    return TextComparison(page, only["pymupdf"], only["poppler"], explained)
