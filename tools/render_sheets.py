"""Render every table sheet and figure sheet of the manual to a PNG, for checking by eye or by an
independent transcription.

    uv run tools/render_sheets.py                  # every table and figure sheet
    uv run tools/render_sheets.py --kind tables    # table sheets only
    uv run tools/render_sheets.py --force          # render again, over existing files

Reads data/parsed/inventory.json and tables-status.json (run `make parse` first) and writes
data/renders/tables/<sheet-id>.png (clip: the sheet's table region, with its title and notes,
plus its caption) and data/renders/figures/<figure-id>.png (the whole page for now), at 200 DPI.
Files that exist are skipped unless --force is given.
"""

import argparse
import json
import sys
from pathlib import Path

import pymupdf

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PDF = REPO_ROOT / "data" / "manual" / "tmutcd-revision-1-2026-10-12.pdf"
DEFAULT_PARSED = REPO_ROOT / "data" / "parsed"
DEFAULT_OUT = REPO_ROOT / "data" / "renders"
DPI = 200
# Points of white kept around a clip, so a border line is not cut in half.
MARGIN = 4.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF, help="the manual PDF")
    parser.add_argument("--parsed", type=Path, default=DEFAULT_PARSED, help="make parse output")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output folder")
    parser.add_argument("--kind", choices=("all", "tables", "figures"), default="all")
    parser.add_argument("--force", action="store_true", help="overwrite existing files")
    args = parser.parse_args(argv)
    inventory_path = args.parsed / "inventory.json"
    if not args.pdf.is_file() or not inventory_path.is_file():
        print(f"error: need {args.pdf} and {inventory_path} (make parse)", file=sys.stderr)
        return 2
    items = json.loads(inventory_path.read_text())["items"]
    status_path = args.parsed / "tables-status.json"
    status = json.loads(status_path.read_text()) if status_path.is_file() else {}
    doc = pymupdf.open(args.pdf)
    written = skipped = 0
    for item in items:
        if item["id"] is None or item["kind"] not in ("table", "figure"):
            continue
        kind = "tables" if item["kind"] == "table" else "figures"
        if args.kind not in ("all", kind):
            continue
        path = args.out / kind / f"{item['id']}.png"
        if path.exists() and not args.force:
            skipped += 1
            continue
        page = doc[item["pdf_page"] - 1]
        clip = sheet_clip(item, status.get(item["id"]), page.rect) if kind == "tables" else None
        path.parent.mkdir(parents=True, exist_ok=True)
        page.get_pixmap(dpi=DPI, clip=clip).save(path)
        written += 1
    print(f"{written} written, {skipped} skipped (already there) in {args.out}")
    return 0


def sheet_clip(item: dict, status: dict | None, page: pymupdf.Rect) -> pymupdf.Rect:
    """A table sheet's region (from the parse, else the inventory's table box) and its caption,
    with a small margin; the whole page when neither box is known."""
    box = (status or {}).get("bbox") or item.get("table_bbox")
    if box is None:
        return pymupdf.Rect(page)
    rect = pymupdf.Rect(box)
    if item.get("caption_bbox"):
        rect |= pymupdf.Rect(item["caption_bbox"])
    rect = pymupdf.Rect(rect.x0 - MARGIN, rect.y0 - MARGIN, rect.x1 + MARGIN, rect.y1 + MARGIN)
    return rect & page


if __name__ == "__main__":
    sys.exit(main())
