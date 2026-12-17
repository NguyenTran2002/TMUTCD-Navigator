"""The Unit: one citable text unit of the manual (a paragraph, a sheet, a note)."""

from dataclasses import dataclass

# The JSON schema's field order; to_json relies on it.
_UNIT_FIELDS = (
    "id",
    "kind",
    "part",
    "chapter",
    "section",
    "section_title",
    "number",
    "ptype",
    "text",
    "sentences",
    "rows",
    "labels",
    "caption",
    "pdf_pages",
    "page_labels",
    "spans",
    "flags",
    "refs",
)


@dataclass
class Unit:
    """One citable unit. Only ``paragraph`` units are built for now; the
    sheet and note fields stay ``None`` on paragraphs."""

    id: str
    kind: str  # paragraph | table_sheet | figure_sheet | figure_note
    part: int
    chapter: str
    section: str
    section_title: str
    number: int | None  # paragraph number, sheet number or note number
    ptype: str | None  # Standard | Guidance | Option | Support
    text: str
    sentences: list[dict]  # {n, text, spans, flags}
    rows: list[dict] | None
    labels: list[str] | None
    caption: str | None
    pdf_pages: list[int]  # 1-based
    page_labels: list[str]
    spans: list[dict]  # {page, bbox: [x0, y0, x1, y1]} in PDF points
    flags: dict  # {texas_change, revised}
    refs: list[str]

    def to_json(self) -> dict:
        """The unit as a dict, fields in the schema's order."""
        return {name: getattr(self, name) for name in _UNIT_FIELDS}
