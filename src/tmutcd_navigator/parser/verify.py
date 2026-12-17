"""Lossless-parse checks: pure functions over extracted text and boxes.

The checks take plain strings, counters and rectangles - no PDF file and no
PyMuPDF objects - so the same functions verify the whole manual and the tiny
synthetic cases in the tests. A character is "accounted for" when it survives
the recorded normalizations and is not a space: that is what gets compared,
multiset-wise (counts only) for the lossless checks and order-wise for the
substring checks.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from tmutcd_navigator.parser.pages import normalize_text


def normalized_non_space(s: str) -> str:
    """normalize_text(s) with every whitespace character removed."""
    return "".join(ch for ch in normalize_text(s) if not ch.isspace())


def multiset(s: str) -> Counter:
    """The non-space characters of s, after the recorded normalizations."""
    return Counter(normalized_non_space(s))


def counter_diff(a: Counter, b: Counter) -> tuple[Counter, Counter]:
    """(a - b, b - a): each side's characters that the other lacks."""
    return a - b, b - a


def describe(counter: Counter, limit: int = 8) -> str:
    """The counter's items as 'x'xa, 'y'xb, most common first."""
    return ", ".join(f"{ch!r}x{n}" for ch, n in counter.most_common(limit))


def fmt_page(page: int, label: str) -> str:
    """A page number as the report prints it: 1-based, label in parentheses."""
    return f"{page} ({label})"


@dataclass
class PageCheck:
    """One page's accounting: the page's own text vs the sum of its lines."""

    page: int  # 1-based
    label: str
    only_own: Counter  # in the page's own text, in no line
    only_lines: Counter  # in the page's lines, in no part of the page's own text

    @property
    def ok(self) -> bool:
        return not self.only_own and not self.only_lines


def check_page_text(
    page: int, label: str, own_text: str, kept: list[str], removed: list[str] = ()
) -> PageCheck:
    """Check 1: every character on the page is accounted for by its lines.

    ``own_text`` is the page's full text as PyMuPDF reads it; ``kept`` and
    ``removed`` are the page model's line texts (the stripped
    headers/footers in removed). Both sides are normalized and compared as
    non-space character multisets.
    """
    own = multiset(own_text)
    lines = sum((multiset(t) for t in (*kept, *removed)), start=Counter())
    a, b = counter_diff(own, lines)
    return PageCheck(page, label, a, b)


def check_role_accounting(
    kept: list[str], by_role: dict[str, list[str]]
) -> tuple[Counter, Counter]:
    """The self-check of the line roles: the kept lines partition exactly.

    ``by_role`` maps each role to the kept lines that carry it; the two
    multisets differ only when a line has two roles or none.
    """
    all_kept = sum((multiset(t) for t in kept), start=Counter())
    all_roles = sum((multiset(t) for lines in by_role.values() for t in lines), start=Counter())
    return counter_diff(all_kept, all_roles)


@dataclass(frozen=True)
class UnitLine:
    """A line claimed by a unit: its full text and its live text, with the
    paragraph number already removed from both (number lines only)."""

    full: str
    live: str


@dataclass
class UnitCheck:
    """One unit's losslessness against the lines it claimed.

    ``only_text``/``only_lines`` are the check-1b multiset difference: the
    unit's text plus its struck fragments vs the claimed lines' characters
    (number removed). ``not_substring`` are the pages where the unit's text
    is not a contiguous run of the claimed lines' characters in reading
    order. ``not_in_own`` is informational: the pages where the unit's text
    is not even a substring of the page's whole text (figure labels between
    the lines interleave in PyMuPDF's reading order).
    """

    unit_id: str
    only_text: Counter = field(default_factory=Counter)
    only_lines: Counter = field(default_factory=Counter)
    not_substring: list[int] = field(default_factory=list)
    first_gap: tuple[int, str, str] | None = None  # (page, line char, expected char)
    not_in_own: list[int] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.only_text or self.only_lines or self.not_substring or self.first_gap)


def check_unit_text(
    unit_id: str,
    unit_text: str,
    struck: list[str],
    pages: list[tuple[int, list[UnitLine]]],
    own_texts: dict[int, str] | None = None,
) -> UnitCheck:
    """Check 1b and 3: the unit's text is exactly its claimed lines' live text.

    ``pages`` are the unit's claimed lines per page (1-based page number,
    lines in reading order). The unit's text - plus its struck fragments,
    which sit on the lines but out of the text - is compared to the lines'
    characters as a multiset, and the live characters are walked in order:
    the text must be a contiguous run of them on every page.
    """
    check = UnitCheck(unit_id)
    left = multiset(unit_text) + sum((multiset(f) for f in struck), start=Counter())
    right = sum((multiset(line.full) for _page, lines in pages for line in lines), start=Counter())
    check.only_text, check.only_lines = counter_diff(left, right)

    # The order check: the text is the lines' live characters in reading
    # order; the greedy walk consumes it. A character the walk skips on a
    # page breaks the contiguity of that page's run.
    t = normalized_non_space(unit_text)
    ti = 0
    matched: dict[int, list[str]] = {}
    for page_no, lines in pages:
        page_matched: list[str] = []
        matched[page_no] = page_matched
        live_chars = "".join(normalized_non_space(line.live) for line in lines)
        for ch in live_chars:
            if ti < len(t) and ch == t[ti]:
                ti += 1
                page_matched.append(ch)
            elif check.first_gap is None:
                check.first_gap = (page_no, ch, t[ti] if ti < len(t) else "<end>")
        run = "".join(page_matched)
        if live_chars and run and run not in live_chars:
            check.not_substring.append(page_no)
    for page_no, page_matched in matched.items():
        own = (own_texts or {}).get(page_no)
        if own is None or not page_matched:
            continue
        if "".join(page_matched) not in normalized_non_space(own):
            check.not_in_own.append(page_no)
    return check


def check_bboxes(
    unit_id: str, spans: list[dict], page_rects: dict[int, tuple[float, float]]
) -> list[str]:
    """Findings for every span that is not inside its page (0 <= x0 <= x1 <= width,
    0 <= y0 <= y1 == height in PDF points)."""
    out: list[str] = []
    for sp in spans:
        rect = page_rects.get(sp["page"])
        x0, y0, x1, y1 = sp["bbox"]
        if rect is None:
            out.append(f"{unit_id}: span on unknown page {sp['page']}")
            continue
        w, h = rect
        if not (0 <= x0 <= x1 <= w and 0 <= y0 <= y1 <= h):
            out.append(
                f"{unit_id}: bbox ({x0:.1f}, {y0:.1f})-({x1:.1f}, {y1:.1f}) "
                f"outside page {sp['page']} ({w:.0f}x{h:.0f})"
            )
    return out


def duplicate_ids(ids: list[str]) -> list[str]:
    """The ids that occur more than once, sorted, one entry per id."""
    counts = Counter(ids)
    return sorted(i for i, n in counts.items() if n > 1)


def number_gaps(numbers: list[int]) -> list[int]:
    """The paragraph numbers missing from 1..max(numbers); empty for no units."""
    if not numbers:
        return []
    have = set(numbers)
    return [n for n in range(1, max(have) + 1) if n not in have]


def pdftotext_tolerance(page_chars: int) -> int:
    """How many differing characters a page may have in the cross-check.

    The two extractors differ at glyph level on a few dozen characters:
    ligature boundaries, hidden white text, and duplicated figure layers that
    poppler reads twice where PyMuPDF reads once. A page with a percent of
    its characters unaccounted for is not that, so the tolerance is
    max(10, 1% of the page's character count).
    """
    return max(10, page_chars // 100)


@dataclass
class PopplerDiff:
    """A page whose pdftotext text differs from PyMuPDF's beyond tolerance."""

    page: int  # 1-based
    label: str
    diff: int  # total characters differing on the two sides
    only_own: Counter  # in PyMuPDF's text, not poppler's
    only_poppler: Counter  # in poppler's text, not PyMuPDF's


def check_poppler(page: int, label: str, own_text: str, poppler_text: str) -> PopplerDiff | None:
    """The cross-check of check 1: the page's text as poppler's pdftotext
    reads it, normalized the same way. None when within tolerance."""
    own, pop = multiset(own_text), multiset(poppler_text)
    a, b = counter_diff(own, pop)
    total = sum(a.values()) + sum(b.values())
    if total <= pdftotext_tolerance(len(own)):
        return None
    return PopplerDiff(page, label, total, a, b)
