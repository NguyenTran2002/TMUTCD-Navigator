"""Render every table sheet and figure sheet of the inventory to a PNG.

    uv run tools/render_sheets.py                  # the whole manual
    uv run tools/render_sheets.py --force          # overwrite existing renders

Table sheets render their table grid plus the caption, clipped, at 200 DPI to
data/renders/tables/<sheet-id>.png; a sheet whose grid is not found is skipped with a
warning on stderr. Figure sheets render the whole page at 200 DPI to
data/renders/figures/<figure-id>.png. Existing files are skipped unless --force.
"""

import argparse
import sys
from pathlib import Path

import pymupdf

from tmutcd_navigator.parser.inventory import InventoryItem, build_inventory
from tmutcd_navigator.parser.structure import load_sections
from tmutcd_navigator.parser.table_recipes import recipe_for
from tmutcd_navigator.parser.tables import TableError, extract_sheet

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PDF = REPO_ROOT / "data" / "manual" / "tmutcd-revision-1-2026-10-12.pdf"
DEFAULT_OUT = REPO_ROOT / "data" / "renders"
DPI = 200


def _table_grid(doc: pymupdf.Document, item: InventoryItem) -> tuple[float, ...] | None:
    """The sheet's table grid bbox, or None when the page has no grid near its caption."""
    try:
        return extract_sheet(doc, item, recipe_for(item.number or "")).bbox
    except TableError as e:
        print(f"warn: {item.id}: {e}; not rendered", file=sys.stderr)
        return None


def _save(
    doc: pymupdf.Document,
    item: InventoryItem,
    folder: Path,
    clip: pymupdf.Rect | None,
    force: bool,
) -> str:
    """Render the item's page (or clip) to <folder>/<id>.png; "rendered", "skipped" or
    "empty" (no id to name the file)."""
    if not item.id:
        return "empty"
    dest = folder / f"{item.id}.png"
    if dest.exists() and not force:
        return "skipped"
    page = doc[item.pdf_page - 1]
    page.get_pixmap(dpi=DPI, clip=clip).save(dest)
    return "rendered"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF, help="the manual PDF")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output folder")
    parser.add_argument("--force", action="store_true", help="overwrite existing renders")
    args = parser.parse_args(argv)
    if not args.pdf.is_file():
        print(f"error: no manual at {args.pdf} (make fetch-manual)", file=sys.stderr)
        return 2

    doc = pymupdf.open(args.pdf)
    inventory = build_inventory(doc, load_sections(doc))
    table_dir = args.out / "tables"
    figure_dir = args.out / "figures"
    for folder in (table_dir, figure_dir):
        folder.mkdir(parents=True, exist_ok=True)

    rendered = skipped = missing = 0
    for item in inventory:
        if item.kind == "table":
            grid = _table_grid(doc, item)
            if grid is None:
                missing += 1
                continue
            clip = pymupdf.Rect(grid)
            if item.caption_bbox:
                clip |= pymupdf.Rect(item.caption_bbox)
            outcome = _save(doc, item, table_dir, clip, args.force)
        elif item.kind == "figure":
            outcome = _save(doc, item, figure_dir, None, args.force)
        else:
            continue
        if outcome == "rendered":
            rendered += 1
        elif outcome == "skipped":
            skipped += 1

    tables = sorted(p.name for p in table_dir.glob("*.png"))
    figures = sorted(p.name for p in figure_dir.glob("*.png"))
    print(f"rendered {rendered}, skipped {skipped} existing, {missing} tables without a grid")
    print(f"now on disk: {len(tables)} table sheets, {len(figures)} figure sheets")
    return 0


if __name__ == "__main__":
    sys.exit(main())
