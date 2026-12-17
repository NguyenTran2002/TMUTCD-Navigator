"""Per-table recipes: the plain settings that turn PyMuPDF's table grid into a table sheet.

The core extractor (`tables.py`) runs every table with `DEFAULT_RECIPE`; a table it cannot read
cleanly gets an entry in `RECIPES`, keyed by its number ("2B-1"), with only the settings that
differ. A recipe never holds cell values: everything it says is about layout.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

# The row-key column: an index, None for no key column (rows are numbered), or "auto" to use the
# column whose heading says "Designation".
type KeyColumn = int | Literal["auto"] | None


@dataclass(frozen=True)
class Recipe:
    """How to read one table's sheets."""

    # PyMuPDF `find_tables` settings: the strategy for both directions ("lines" follows the
    # ruled grid, "text" the alignment of words), and any other keyword option it takes.
    strategy: str = "lines"
    options: dict[str, Any] = field(default_factory=dict)
    # Header rows at the top of the grid; None finds them by font size (header text is set
    # larger than the body rows) or rotation. A title printed between the caption and the grid
    # is added on top of this count.
    header_rows: int | None = None
    key_column: KeyColumn = "auto"
    # Merge rules.
    drop_empty_rows: bool = True  # rows with no text at all (spacer rows of the grid)
    drop_empty_columns: bool = True  # columns with no text in any row, header included
    merge_split_columns: bool = True  # neighbouring columns that never both hold text in a row
    # Notes printed directly under the grid belong to the sheet.
    notes_below: bool = True

    def find_kwargs(self) -> dict[str, Any]:
        """The keyword arguments for `pymupdf.Page.find_tables`."""
        return {"strategy": self.strategy, **self.options}

    def cache_key(self) -> str:
        """A key that is equal for recipes that find the same tables on a page."""
        return repr(sorted(self.find_kwargs().items()))


DEFAULT_RECIPE = Recipe()

# Tables the default recipe does not read cleanly, by table number. Table 2B-1 reads cleanly with
# the default: its two header rows are found by their larger type.
#
# Tables 4C-2 to 4C-5: the last header row ("Major Street", "Minor Street", "Four Legs", "Three
# Legs") is set at the body rows' size; 4C-4 and 4C-5 open with a title row inside the grid.
RECIPES: dict[str, Recipe] = {
    "4C-2": Recipe(header_rows=2),
    "4C-3": Recipe(header_rows=2),
    "4C-4": Recipe(header_rows=3),
    "4C-5": Recipe(header_rows=3),
}


def recipe_for(number: str | None) -> Recipe:
    """The recipe for a table number, or the default."""
    return RECIPES.get(number or "", DEFAULT_RECIPE)
