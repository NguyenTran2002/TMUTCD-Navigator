"""Citable units: the records the index is built from, one JSON object per unit."""

from dataclasses import dataclass, field

type BBox = tuple[float, float, float, float]

KINDS = ("paragraph", "table_sheet", "figure_sheet", "figure_note")
PTYPES = ("Standard", "Guidance", "Option", "Support")


@dataclass
class Region:
    """A highlight box: PDF points, top-left origin, on a 1-based page."""

    page: int
    bbox: BBox

    def to_json(self) -> dict:
        return {"page": self.page, "bbox": [round(v, 2) for v in self.bbox]}


@dataclass
class Flags:
    """Texas changes (blue text, with the colours seen), revision marks (margin bars), and
    deletions (struck text with only a "DELETED" marker left)."""

    texas_change: bool = False
    revised: bool = False
    texas_colors: list[str] = field(default_factory=list)  # "#005cab"
    deleted: bool = False

    def merge(self, other: "Flags") -> None:
        """OR `other`'s Texas and revision marks into these flags; `deleted` is not merged."""
        self.texas_change |= other.texas_change
        self.revised |= other.revised
        for color in other.texas_colors:
            if color not in self.texas_colors:
                self.texas_colors.append(color)

    def to_json(self) -> dict:
        return {
            "texas_change": self.texas_change,
            "revised": self.revised,
            "texas_colors": sorted(self.texas_colors),
            "deleted": self.deleted,
        }


@dataclass
class Sentence:
    """One numbered sentence (or inner list item) of a paragraph or note.

    `text` is the live text; `struck` holds the printed text that is struck through (deleted, not
    in force), in order.
    """

    n: int
    text: str
    spans: list[Region]
    flags: Flags
    struck: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return {
            "n": self.n,
            "text": self.text,
            "struck": list(self.struck),
            "spans": [s.to_json() for s in self.spans],
            "flags": self.flags.to_json(),
        }


@dataclass
class Unit:
    """One citable unit; fields that do not apply to its kind are None.

    `text` leaves out struck-through (deleted) text; `struck` keeps it, in order. A table sheet
    keeps its cells in `header_rows` and `rows` (each row a dict: key, id, cells, spans, flags,
    footnotes, struck, deleted), its footnote markers taken out of header cells in
    `header_footnotes`, and the notes printed under it in `notes`.
    """

    id: str
    kind: str
    part: int
    chapter: str
    section: str | None
    section_title: str | None
    number: int | str | None
    ptype: str | None
    text: str
    sentences: list[Sentence] | None
    rows: list[dict] | None
    labels: list[str] | None
    caption: str | None
    pdf_pages: list[int]
    page_labels: list[str]
    spans: list[Region]
    flags: Flags
    refs: list[str]
    struck: list[str] = field(default_factory=list)
    header_rows: list[list[str]] | None = None
    header_footnotes: list[str] | None = None
    notes: list[str] | None = None

    def table_texts(self) -> list[str]:
        """Every live text of a table sheet, struck text aside: header cells, footnote markers
        taken out of header cells, row cells and their footnote markers, and notes."""
        texts = [cell for row in self.header_rows or [] for cell in row]
        texts += list(self.header_footnotes or [])
        for row in self.rows or []:
            texts += list(row["cells"]) + list(row.get("footnotes", []))
        return texts + list(self.notes or [])

    def to_json(self) -> dict:
        """The unit as a dict, in the schema's field order."""
        return {
            "id": self.id,
            "kind": self.kind,
            "part": self.part,
            "chapter": self.chapter,
            "section": self.section,
            "section_title": self.section_title,
            "number": self.number,
            "ptype": self.ptype,
            "text": self.text,
            "struck": list(self.struck),
            "sentences": None if self.sentences is None else [s.to_json() for s in self.sentences],
            "rows": self.rows,
            "header_rows": self.header_rows,
            "header_footnotes": self.header_footnotes,
            "notes": self.notes,
            "labels": self.labels,
            "caption": self.caption,
            "pdf_pages": list(self.pdf_pages),
            "page_labels": list(self.page_labels),
            "spans": [s.to_json() for s in self.spans],
            "flags": self.flags.to_json(),
            "refs": list(self.refs),
        }
