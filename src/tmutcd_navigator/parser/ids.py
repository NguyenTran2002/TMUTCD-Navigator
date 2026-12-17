"""Citation ids: build, parse, normalize and label the ids every citation uses.

The model picks the ids and this module resolves what it writes: case,
brackets, "Paragraph [...]" wrappers, spaces-for-hyphens and leading zeros are
fixed on the way in, and nothing is returned for an id that does not match the
grammar. Dependency-free on purpose: the API imports this module and must never
pull in PyMuPDF through it.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

KINDS = ("paragraph", "sentence", "figure", "table", "table_row", "note")


@dataclass(frozen=True)
class ParsedId:
    """The parts of one citation id; ``canonical`` rebuilds the id string."""

    kind: str  # one of KINDS
    section: str | None = None
    paragraph: int | None = None
    sentence: int | None = None
    number: str | None = None  # figure/table number, e.g. "2B-1"
    sheet: int | None = None
    row_key: str | None = None  # sign code such as "R8-1", or a row number
    note: str | None = None  # figure note number, e.g. "3" or "13A"

    @property
    def canonical(self) -> str:
        if self.kind in ("paragraph", "sentence"):
            s = f"section-{self.section}-paragraph-{self.paragraph}"
            if self.kind == "sentence":
                s += f"-sentence-{self.sentence}"
            return s
        if self.kind in ("figure", "table"):
            s = f"{self.kind}-{self.number}"
            if self.sheet is not None:
                s += f"-sheet-{self.sheet}"
            return s
        if self.kind == "table_row":
            s = f"table-{self.number}"
            if self.sheet is not None:
                s += f"-sheet-{self.sheet}"
            return f"{s}-row-{self.row_key}"
        if self.kind == "note":
            return f"figure-{self.number}-note-{self.note}"
        raise ValueError(f"unknown id kind: {self.kind}")


def paragraph_id(section: str, n: int) -> str:
    """Canonical id of a section paragraph."""
    return f"section-{section}-paragraph-{n}"


def sentence_id(section: str, n: int, k: int) -> str:
    """Canonical id of a sentence in a section paragraph."""
    return f"section-{section}-paragraph-{n}-sentence-{k}"


def figure_id(num: str, sheet: int | None = None) -> str:
    """Canonical id of a figure, with the sheet part only when given."""
    s = f"figure-{num}"
    if sheet is not None:
        s += f"-sheet-{sheet}"
    return s


def table_id(num: str, sheet: int | None = None, row_key: str | None = None) -> str:
    """Canonical id of a table, or of one of its rows when row_key is given."""
    s = f"table-{num}"
    if sheet is not None:
        s += f"-sheet-{sheet}"
    if row_key is not None:
        s += f"-row-{row_key}"
    return s


def note_id(figure_num: str, n: str) -> str:
    """Canonical id of a figure note."""
    return f"figure-{figure_num}-note-{n}"


# The grammar, one regex per id shape. The words are matched case-insensitively;
# the letter and digit captures are re-cased and renumbered below, so a regex
# match is a grammar match, not a canonical form. Section numbers are exactly
# two digits: a one-digit input (2B.4) names no section and is never padded.
_SEC = r"(?P<sec_d>\d)(?P<sec_l>[A-Za-z])\.(?P<sec_n>\d{2})(?P<sec_s>[A-Za-z]?)"
_NUM = r"(?P<num_d>\d)(?P<num_l>[A-Za-z])-(?P<num_n>\d+)(?P<num_s>[A-Za-z]?)"
# A sign code: a letter, digits, then digit-led segments (R8-1, R1-2aP, M1-5PT),
# or a bare row number. Its case is kept as written.
_ROW = r"(?P<row_key>[A-Za-z]\d+(?:-\d+[A-Za-z]*)*|\d+)"

_RE_SECTION = re.compile(
    rf"^section-{_SEC}-paragraph-(?P<paragraph>\d+)(?:-sentence-(?P<sentence>\d+))?$",
    re.IGNORECASE,
)
_RE_FIGURE = re.compile(
    rf"^figure-{_NUM}(?:-sheet-(?P<sheet>\d+))?(?:-note-(?P<note>\d+[A-Za-z]?))?$",
    re.IGNORECASE,
)
_RE_TABLE = re.compile(
    rf"^table-{_NUM}(?:-sheet-(?P<sheet>\d+))?(?:-row-{_ROW})?$",
    re.IGNORECASE,
)

_WORD_COLON = re.compile(r"^[A-Za-z]+\s*:\s*")
_WORD_OPEN = re.compile(r"^[A-Za-z]+\s*([({\[])(.*)$")
_OPEN_TO_CLOSE = {"[": "]", "(": ")", "{": "}"}


def _strip_wrappers(raw: str) -> str:
    """Drop surrounding quotes/brackets/backticks and a leading "Word:" / "Word [ ... ]" wrapper."""
    s = raw.strip()
    for _ in range(8):
        t = s.strip()
        m = _WORD_COLON.match(t)
        if m:
            s = t[m.end() :]
            continue
        m = _WORD_OPEN.match(t)
        if m and t.endswith(_OPEN_TO_CLOSE.get(m.group(1), "")):
            s = m.group(2)[:-1]
            continue
        if len(t) >= 2 and t[0] in _OPEN_TO_CLOSE and t.endswith(_OPEN_TO_CLOSE[t[0]]):
            s = t[1:-1]
            continue
        if len(t) >= 2 and t[0] in "`\"'" and t.endswith(t[0]):
            s = t[1:-1]
            continue
        break
    return s.strip()


def _separators(s: str) -> str:
    """Collapse spaces, underscores and repeated hyphens to single hyphens."""
    s = s.replace("_", "-")
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"-{2,}", "-", s)
    return s.strip("-")


def _canon_section(g: dict[str, str | None]) -> str:
    # The two section digits keep their leading zero (2B.04); letters go upper.
    return f"{g['sec_d']}{g['sec_l'].upper()}.{g['sec_n']}" + (
        g["sec_s"].upper() if g["sec_s"] else ""
    )


def _canon_number(g: dict[str, str | None]) -> str:
    return f"{g['num_d']}{g['num_l'].upper()}-{int(g['num_n'])}" + (
        g["num_s"].upper() if g["num_s"] else ""
    )


def _canon_note(t: str) -> str:
    m = re.fullmatch(r"(\d+)([A-Za-z]?)", t)
    return str(int(m.group(1))) + (m.group(2).upper() if m.group(2) else "")


def _canon_row(rk: str) -> str:
    return str(int(rk)) if rk.isdigit() else rk


def _parse(raw: object) -> ParsedId | None:
    if not isinstance(raw, str):
        return None
    s = _separators(_strip_wrappers(raw))
    if not s:
        return None
    m = _RE_SECTION.match(s)
    if m:
        g = m.groupdict()
        paragraph = int(g["paragraph"])
        sentence = int(g["sentence"]) if g["sentence"] is not None else None
        if paragraph < 1 or (sentence is not None and sentence < 1):
            return None
        return ParsedId(
            kind="sentence" if sentence is not None else "paragraph",
            section=_canon_section(g),
            paragraph=paragraph,
            sentence=sentence,
        )
    m = _RE_FIGURE.match(s)
    if m:
        g = m.groupdict()
        sheet = int(g["sheet"]) if g["sheet"] is not None else None
        note = _canon_note(g["note"]) if g["note"] is not None else None
        if (sheet is not None and sheet < 1) or (note is not None and int(note[0]) < 1):
            return None
        return ParsedId(
            kind="note" if note is not None else "figure",
            number=_canon_number(g),
            sheet=sheet,
            note=note,
        )
    m = _RE_TABLE.match(s)
    if m:
        g = m.groupdict()
        sheet = int(g["sheet"]) if g["sheet"] is not None else None
        row_key = _canon_row(g["row_key"]) if g["row_key"] is not None else None
        if (sheet is not None and sheet < 1) or (
            row_key is not None and row_key.isdigit() and int(row_key) < 1
        ):
            return None
        return ParsedId(
            kind="table_row" if row_key is not None else "table",
            number=_canon_number(g),
            sheet=sheet,
            row_key=row_key,
        )
    return None


def parse_id(s: str) -> ParsedId | None:
    """The parts of a citation id after the same normalization ``normalize_id`` applies."""
    return _parse(s)


def normalize_id(raw: str, known: Iterable[str] | None = None) -> str | None:
    """The canonical form of the id as written, or None when it names nothing.

    With ``known`` (the set of canonical ids), an id that is grammatical but
    absent from it is matched case-insensitively against the set, and a
    ``-sheet-1`` id falls back to its sheet-less form when that is the known one
    (a single-sheet table or figure).
    """
    p = _parse(raw)
    if p is None:
        return None
    c = p.canonical
    if known is None:
        return c
    known_set = set(known)
    if c in known_set:
        return c
    low = c.lower()
    for k in known_set:
        if k.lower() == low:
            return k
    if c.endswith("-sheet-1"):
        base = c[: -len("-sheet-1")]
        if base in known_set:
            return base
        base_low = base.lower()
        for k in known_set:
            if k.lower() == base_low:
                return k
    return None


def label_for(id: str) -> str:
    """The reader-facing label: "Section 2B.04, Paragraph 4" (no page).

    Raises ValueError when the id does not match the grammar.
    """
    p = parse_id(id)
    if p is None:
        raise ValueError(f"not a citation id: {id!r}")
    if p.kind in ("paragraph", "sentence"):
        label = f"Section {p.section}, Paragraph {p.paragraph}"
        if p.kind == "sentence":
            label += f", Sentence {p.sentence}"
        return label
    word = "Figure" if p.kind in ("figure", "note") else "Table"
    label = f"{word} {p.number}"
    if p.sheet is not None:
        label += f", Sheet {p.sheet}"
    if p.kind == "table_row":
        label += f", Row {p.row_key}"
    if p.kind == "note":
        label += f", Note {p.note}"
    return label
