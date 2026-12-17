"""Line accounting: what every line of a page became, so a parse can prove that nothing was lost.

The extractor splits each line into pieces and gives each piece a role; a paragraph line that
opens with its number becomes a `number` piece and a `paragraph` piece. Together the pieces of a
page hold exactly the characters of its lines, which `verify` checks.
"""

from dataclasses import dataclass, field

type BBox = tuple[float, float, float, float]

# Every role a piece can have, and what it means.
ROLES: dict[str, str] = {
    "paragraph": "text of a paragraph unit",
    "number": "a paragraph number",
    "ptype_heading": "a Standard, Guidance, Option or Support heading",
    "section_heading": "the first line of a Section heading",
    "table": "text of a table sheet unit: cells, a title above the grid, notes under it",
    "table_caption": "the caption of a table sheet unit",
    "break": "a caption or title, which ends or suspends a paragraph",
    "unassigned": "a line no unit took: figure labels, table cells, stray text",
    "skipped": "a line not parsed yet: front matter, appendices, figure notes",
    "furniture": "a running header or footer, or a margin revision label",
    "hidden": "white or transparent text in a paragraph line, never shown to a reader",
    "dropped": "paragraph text whose unit was discarded (its number was printed twice)",
}


@dataclass
class Piece:
    """A line, or part of one, and the role it plays."""

    role: str
    text: str  # raw text as PyMuPDF gives it, struck characters included
    live: str  # `text` without its struck characters
    bbox: BBox  # the whole line's box
    unit: str | None = None  # the unit that holds it (paragraph, number and table pieces)


@dataclass
class PageLines:
    """The lines of one page and the pieces they became."""

    page: int  # 1-based
    label: str  # printed page label
    width: float
    height: float
    lines: list[str]  # raw text of the body lines, as `Page.lines`
    removed: list[str]  # raw text of the page furniture, as `Page.removed`
    pieces: list[Piece] = field(default_factory=list)
