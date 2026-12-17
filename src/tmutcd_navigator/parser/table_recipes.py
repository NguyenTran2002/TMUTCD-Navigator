"""Per-table recipes: plain settings that tell the table extractor how to read a sheet.

The default recipe works for most of the manual; a recipe is written only for a table the
default misreads, and it carries settings, never cell values: anything read from the manual
stays in the PDF.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Recipe:
    """How one table is extracted: find_tables settings, the header shape and the row keys."""

    strategy: str = "lines"  # page.find_tables strategy: "lines", "lines_strict" or "text"
    tolerance: float | None = None  # find_tables: row and column edge tolerance, points
    lap_tolerance: float | None = None  # find_tables: how far a line may overlap a cell
    min_text_area: float | None = None  # find_tables: the minimum text area of a cell
    header_rows: int = 1  # printed header rows at the top of the sheet
    columns: tuple[str, ...] | None = None  # the column names, in order (checked against the sheet)
    row_key_column: int | None = (
        None  # 0-based index of the designation column, or None to detect it
    )
    all_grids: bool = False  # sheet join: the sheet is every grid drawn on its page
    collapse_merged: bool = False  # merge rule: drop the cells a merged cell covers (ragged rows)


DEFAULT_RECIPE = Recipe()

# Tables the default recipe misreads.
RECIPES: dict[str, Recipe] = {
    # 2B-1's header is two rows: the road-type columns stand in the first, the lane
    # sub-columns in the second.
    "2B-1": Recipe(header_rows=2),
}


def recipe_for(number: str) -> Recipe:
    """The recipe of Table `number`, the default where none is written."""
    return RECIPES.get(number, DEFAULT_RECIPE)
