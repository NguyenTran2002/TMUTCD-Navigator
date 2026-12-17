"""Citation ids: build, parse, normalize and label the ids every citation uses.

Canonical ids are written in words:

    section-2B.04-paragraph-4
    section-2B.04-paragraph-4-sentence-2
    figure-2B-1                         figure-6P-12-sheet-2
    table-2C-3                          table-2B-1-sheet-5
    table-2B-1-sheet-5-row-R8-1         figure-6P-2-note-3

The model picks ids and code resolves them, so `normalize_id` accepts the ways a model writes an id
(any case, brackets, a "Paragraph [...]" wrapper, spaces for hyphens, "04" for "4") and returns the
canonical form, or None when the text is not an id or, given the known ids, names nothing that
exists. This module imports nothing outside the standard library: the API depends on it.
"""

import re
from dataclasses import dataclass, replace

KINDS = ("paragraph", "sentence", "figure", "table", "table_row", "note")


@dataclass(frozen=True)
class ParsedId:
    """The parts of a citation id; `canonical` rebuilds the id from them."""

    kind: str
    section: str | None = None  # "2B.04", "2B.43A"
    paragraph: int | None = None
    sentence: int | None = None
    number: str | None = None  # figure or table number: "2B-1", "6B-4A"
    sheet: int | None = None
    row_key: str | None = None  # a sign code ("R8-1", "R1-2aP") or a row number ("3")
    note: str | None = None  # "3", "13A"

    @property
    def canonical(self) -> str:
        if self.kind in ("paragraph", "sentence"):
            out = f"section-{self.section}-paragraph-{self.paragraph}"
            if self.kind == "sentence":
                out += f"-sentence-{self.sentence}"
            return out
        if self.kind == "note":
            return f"figure-{self.number}-note-{self.note}"
        out = f"{'figure' if self.kind == 'figure' else 'table'}-{self.number}"
        if self.sheet is not None:
            out += f"-sheet-{self.sheet}"
        if self.kind == "table_row":
            out += f"-row-{self.row_key}"
        return out


# Grammar of an id once separators are collapsed to single hyphens; matched case-insensitively.
_SECTION = r"(?P<section>\d[a-z]\.\d{2}[a-z]?)"
_NUMBER = r"(?P<number>\d[a-z])-(?P<serial>\d+)(?P<suffix>[a-z]?)"
_SHEET = r"(?:-sheet-(?P<sheet>\d+))?"
_PARAGRAPH = re.compile(
    rf"section-{_SECTION}-paragraph-(?P<paragraph>\d+)(?:-sentence-(?P<sentence>\d+))?", re.I
)
_FIGURE = re.compile(rf"figure-{_NUMBER}{_SHEET}", re.I)
_NOTE = re.compile(rf"figure-{_NUMBER}-note-(?P<note>\d+)(?P<note_suffix>[a-z]?)", re.I)
_TABLE = re.compile(
    rf"table-{_NUMBER}{_SHEET}(?:-row-(?P<row_key>[a-z0-9]+(?:[-.][a-z0-9]+)*))?", re.I
)
# Words that mark id parts; a row key made of one of them is a misordered id, not a sign code.
_KEYWORDS = {"section", "paragraph", "sentence", "figure", "table", "sheet", "row", "note"}

# Normalization of raw text.
_QUOTES = "\"'`*“”‘’"
_TRAILING = ".,;:"
_DASHES = str.maketrans(dict.fromkeys("‐‑‒–—−", "-"))
_PAIRS = {"[": "]", "(": ")", "{": "}", "<": ">"}
# "[id]", "Paragraph [id]", "Figure: (id)": up to two words, then the id in brackets.
_BRACKETED = re.compile(
    r"(?:[a-z]+(?:\s+[a-z]+)?\s*[:#=]?\s*)?(?P<open>[\[({<])(?P<inner>.*)(?P<close>[\])}>])",
    re.I | re.S,
)
# "ID: id", "Citation: id", "Paragraph id": a leading label, but only before a word an id starts
# with, so "Section: 2B.04 Paragraph 4" keeps its first word.
_LABEL = re.compile(
    r"(?:(?:[a-z]+\s*){1,2}[:#=]\s*|(?:paragraph|sentence|figure|table|note|row|id)\s+)"
    r"(?=(?:section|figure|table)(?:[-\s_]|$))",
    re.I,
)
_SEPARATORS = re.compile(r"[\s_,:\-]+")


def _positive(digits: str) -> int | None:
    n = int(digits)
    return n if n > 0 else None


def _figure_number(m: re.Match[str]) -> str | None:
    serial = _positive(m["serial"])
    if serial is None:
        return None
    return f"{m['number'].upper()}-{serial}{m['suffix'].upper()}"


def _row_key(raw: str) -> str | None:
    if raw.isdigit():
        n = _positive(raw)
        return None if n is None else str(n)
    if any(part.lower() in _KEYWORDS for part in re.split(r"[-.]", raw)):
        return None
    return raw


def _parse(s: str) -> ParsedId | None:
    """Parse an id whose separators are single hyphens; any case, leading zeros allowed."""
    if m := _PARAGRAPH.fullmatch(s):
        section = m["section"].upper()
        paragraph = _positive(m["paragraph"])
        if paragraph is None:
            return None
        if m["sentence"] is None:
            return ParsedId("paragraph", section=section, paragraph=paragraph)
        sentence = _positive(m["sentence"])
        if sentence is None:
            return None
        return ParsedId("sentence", section=section, paragraph=paragraph, sentence=sentence)

    if m := _NOTE.fullmatch(s):
        number, note = _figure_number(m), _positive(m["note"])
        if number is None or note is None:
            return None
        return ParsedId("note", number=number, note=f"{note}{m['note_suffix'].upper()}")

    for pattern, kind in ((_FIGURE, "figure"), (_TABLE, "table")):
        if m := pattern.fullmatch(s):
            number = _figure_number(m)
            sheet = None if m["sheet"] is None else _positive(m["sheet"])
            if number is None or (m["sheet"] is not None and sheet is None):
                return None
            row_key = m.groupdict().get("row_key")
            if row_key is None:
                return ParsedId(kind, number=number, sheet=sheet)
            row_key = _row_key(row_key)
            if row_key is None:
                return None
            return ParsedId("table_row", number=number, sheet=sheet, row_key=row_key)
    return None


def parse_id(s: str) -> ParsedId | None:
    """Parse a canonical id; None for anything else (use `normalize_id` on model output)."""
    if not isinstance(s, str):
        return None
    parsed = _parse(s)
    return parsed if parsed is not None and parsed.canonical == s else None


def _unwrap(raw: str) -> str:
    """Strip quotes, brackets and label wrappers around an id until nothing changes."""
    s = raw.translate(_DASHES)
    previous = None
    while s != previous:
        previous = s
        s = s.strip().strip(_QUOTES).strip().rstrip(_TRAILING).strip()
        if m := _LABEL.match(s):
            s = s[m.end() :]
        elif (m := _BRACKETED.fullmatch(s)) and _PAIRS[m["open"]] == m["close"]:
            s = m["inner"]
    return s


def _lookup(candidate: str, known: set[str] | frozenset[str]) -> str | None:
    """The known id equal to `candidate`, or the only one equal to it ignoring case."""
    if candidate in known:
        return candidate
    folded = candidate.casefold()
    matches = [k for k in known if k.casefold() == folded]
    return matches[0] if len(matches) == 1 else None


def normalize_id(raw: str, known: set[str] | frozenset[str] | None = None) -> str | None:
    """Return the canonical form of an id as a model may write it, or None.

    With `known` (a set of canonical ids), the result must be one of them: an unknown id is matched
    against them ignoring case (row keys keep the case written otherwise), and "-sheet-1" on a
    table or figure known only without a sheet maps to the sheet-less id.
    """
    if not isinstance(raw, str):
        return None
    parsed = _parse(_SEPARATORS.sub("-", _unwrap(raw)).strip("-"))
    if parsed is None:
        return None
    if known is None:
        return parsed.canonical
    found = _lookup(parsed.canonical, known)
    if found is None and parsed.sheet == 1:
        found = _lookup(replace(parsed, sheet=None).canonical, known)
    return found


def _build(candidate: str) -> str:
    if parse_id(candidate) is None:
        raise ValueError(f"not a valid id: {candidate!r}")
    return candidate


def paragraph_id(section: str, n: int) -> str:
    """`section-2B.04-paragraph-4`."""
    return _build(f"section-{section}-paragraph-{n}")


def sentence_id(section: str, n: int, k: int) -> str:
    """`section-2B.04-paragraph-4-sentence-2`."""
    return _build(f"section-{section}-paragraph-{n}-sentence-{k}")


def figure_id(num: str, sheet: int | None = None) -> str:
    """`figure-2B-1`, or `figure-6P-12-sheet-2` for one sheet of a multi-sheet figure."""
    return _build(f"figure-{num}" + ("" if sheet is None else f"-sheet-{sheet}"))


def table_id(num: str, sheet: int | None, row_key: str | None = None) -> str:
    """`table-2C-3`, `table-2B-1-sheet-5`, or a row: `table-2B-1-sheet-5-row-R8-1`."""
    out = f"table-{num}" + ("" if sheet is None else f"-sheet-{sheet}")
    return _build(out if row_key is None else f"{out}-row-{row_key}")


def note_id(figure_num: str, n: int | str) -> str:
    """`figure-6P-2-note-3`; a note number may carry a letter (`13A`)."""
    return _build(f"figure-{figure_num}-note-{n}")


def label_for(id: str) -> str:
    """The citation label shown to readers, e.g. `Section 2B.04, Paragraph 4`.

    Raises ValueError when `id` is not a canonical id.
    """
    p = parse_id(id)
    if p is None:
        raise ValueError(f"not a valid id: {id!r}")
    if p.kind in ("paragraph", "sentence"):
        label = f"Section {p.section}, Paragraph {p.paragraph}"
        return label + (f", Sentence {p.sentence}" if p.kind == "sentence" else "")
    if p.kind == "note":
        return f"Figure {p.number}, Note {p.note}"
    label = f"{'Figure' if p.kind == 'figure' else 'Table'} {p.number}"
    if p.sheet is not None:
        label += f", Sheet {p.sheet}"
    if p.kind == "table_row":
        label += f", Row {p.row_key}"
    return label
