"""Parse the manual into citable units and prove the parse is lossless.

    uv run tools/parse_manual.py                  # the whole manual
    uv run tools/parse_manual.py --pages 129-131  # checks and overlays on a range
    uv run tools/parse_manual.py --seed 7         # another random overlay sample

The extraction is always whole-manual (units.jsonl and sections.json are the
complete outputs); --pages restricts the checks, the report's page lists and
the overlay images. Writes into the output directory (default data/parsed/):
units.jsonl (one unit per line, document order), sections.json, report.md and
overlays/page-<n>.png. `make parse` runs the same.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import random
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pymupdf

from tmutcd_navigator.parser import pages, structure, verify
from tmutcd_navigator.parser.paragraphs import (
    LineRole,
    extract_paragraphs_with_roles,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MANUAL = REPO_ROOT / "data" / "manual" / "tmutcd-revision-1-2026-10-12.pdf"
DEFAULT_OUT = REPO_ROOT / "data" / "parsed"
DPI = 100
FIXED_OVERLAY_PAGES = (129, 125, 970)  # PDF page numbers, 1-based
RANDOM_OVERLAY_PAGES = 10
DEFAULT_SEED = 42
LEGEND_MARGIN = 20.0  # points of extra top margin the overlays reserve for the legend

# Overlay colours: paragraph boxes by ptype, sentence boxes, revision bars,
# and the 30%-alpha fill for the lines no unit claims yet.
PTYPE_COLORS = {
    "Standard": (220, 0, 0),
    "Guidance": (255, 180, 0),
    "Option": (0, 160, 0),
    "Support": (120, 120, 120),
}
NO_PTYPe_COLOR = (0, 0, 0)
SENTENCE_COLOR = (0, 0, 200)
REVISION_COLOR = (255, 0, 255)
UNASSIGNED_FILL = np.array([255, 255, 0])
UNASSIGNED_ALPHA = 0.30


def parse_pages_spec(spec: str, count: int) -> tuple[int, int]:
    """'N' or 'N-M' into a 1-based inclusive (lo, hi)."""
    if "-" in spec:
        a, b = spec.split("-", 1)
        lo, hi = int(a), int(b)
    else:
        lo = hi = int(spec)
    if not (1 <= lo <= hi <= count):
        raise ValueError(f"page range {spec!r} is outside 1..{count}")
    return lo, hi


def run_pdftotext(manual: Path, lo: int, hi: int) -> list[str]:
    """The range's page texts as poppler's pdftotext reads them.

    One process for the whole range (not one per page); poppler separates
    the pages with form feeds and ends the output with one.
    """
    binary = shutil.which("pdftotext") or "/opt/homebrew/bin/pdftotext"
    out = subprocess.run(
        [binary, "-f", str(lo), "-l", str(hi), "-enc", "UTF-8", str(manual), "-"],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    texts = out.split("\f")
    if texts and texts[-1] == "":
        texts.pop()
    if len(texts) != hi - lo + 1:
        raise RuntimeError(f"pdftotext returned {len(texts)} pages, wanted {hi - lo + 1}")
    return texts


def claimed_lines(
    page: pages.Page, roles: list[LineRole] | None, unit_id: str
) -> list[verify.UnitLine]:
    """The page's lines claimed by one unit, in reading order.

    A number line contributes its text after the paragraph number (the
    number itself is printed, never struck, and out of the unit's text);
    every other line contributes its full and live text as-is.
    """
    if roles is None:
        return []
    out: list[verify.UnitLine] = []
    for line, role in zip(page.lines, roles, strict=True):
        if role.unit_id != unit_id or role.role not in ("number", "paragraph"):
            continue
        if role.role == "number" and line.live_text.startswith(line.text[:2]):
            out.append(verify.UnitLine(line.text[2:], line.live_text[2:]))
        else:
            out.append(verify.UnitLine(line.text, line.live_text))
    return out


def render_overlay(
    doc: pymupdf.Document,
    index: int,
    page: pages.Page,
    roles: list[LineRole] | None,
    units: list,
    path: Path,
) -> None:
    """One overlay: the page at 100 DPI with the units' boxes on top.

    The page is shown on an in-memory copy with an extra top margin holding
    the legend, the vector marks (ptype boxes, sentence boxes, revision bars)
    are drawn onto that copy, and the unassigned lines' 30%-alpha yellow
    fill is blended into the render.
    """
    scale = DPI / 72
    w, h = page.width, page.height
    od = pymupdf.open()
    op = od.new_page(width=w, height=h + LEGEND_MARGIN)
    op.show_pdf_page(pymupdf.Rect(0, LEGEND_MARGIN, w, h + LEGEND_MARGIN), doc, index)
    dy = LEGEND_MARGIN

    for u in units:
        color = PTYPE_COLORS.get(u.ptype, NO_PTYPe_COLOR)
        for sp in u.spans:
            if sp["page"] != index + 1:
                continue
            x0, y0, x1, y1 = sp["bbox"]
            op.draw_rect(
                pymupdf.Rect(x0, y0 + dy, x1, y1 + dy),
                color=tuple(c / 255 for c in color),
                width=1.5,
            )
            for sentence in u.sentences:
                for ssp in sentence["spans"]:
                    if ssp["page"] != index + 1:
                        continue
                    sx0, sy0, sx1, sy1 = ssp["bbox"]
                    op.draw_rect(
                        pymupdf.Rect(sx0, sy0 + dy, sx1, sy1 + dy),
                        color=tuple(c / 255 for c in SENTENCE_COLOR),
                        width=0.75,
                    )
    for rect in pages._revision_bar_rects(doc[index]):
        op.draw_rect(
            pymupdf.Rect(rect.x0, rect.y0 + dy, rect.x1, rect.y1 + dy),
            color=(1.0, 0.0, 1.0),
            fill=(1.0, 0.0, 1.0),
        )

    x = 8.0
    for label, rgb, filled in (
        ("Standard", PTYPE_COLORS["Standard"], True),
        ("Guidance", PTYPE_COLORS["Guidance"], True),
        ("Option", PTYPE_COLORS["Option"], True),
        ("Support", PTYPE_COLORS["Support"], True),
        ("Sentence", SENTENCE_COLOR, False),
        ("Revision", REVISION_COLOR, True),
        ("Unassigned", (255, 255, 178), True),
    ):
        c = tuple(ch / 255 for ch in rgb)
        op.draw_rect(pymupdf.Rect(x, 5, x + 10, 15), color=c, fill=c if filled else None)
        op.insert_text((x + 14, 13.5), label, fontsize=8, color=(0.2, 0.2, 0.2))
        x += 14 + pymupdf.get_text_length(label, fontsize=8) + 10.0

    unassigned_rects = []
    if roles is not None:
        for line, role in zip(page.lines, roles, strict=True):
            if role.role in ("unassigned", "break"):
                unassigned_rects.append(
                    pymupdf.Rect(line.bbox[0], line.bbox[1] + dy, line.bbox[2], line.bbox[3] + dy)
                )

    pix = op.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
    img = (
        np.frombuffer(pix.samples_mv, dtype=np.uint8)
        .reshape(pix.height, pix.stride)[:, : pix.width * pix.n]
        .reshape(pix.height, pix.width, pix.n)
    )
    for r in unassigned_rects:
        x0, y0 = int(r.x0 * scale), int(r.y0 * scale)
        x1, y1 = max(int(r.x1 * scale), x0 + 1), max(int(r.y1 * scale), y0 + 1)
        block = img[y0:y1, x0:x1].astype(np.float64)
        img[y0:y1, x0:x1] = (
            block * (1 - UNASSIGNED_ALPHA) + UNASSIGNED_FILL * UNASSIGNED_ALPHA
        ).astype(np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pix.tobytes("png"))


def fmt_duration(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m}m {s:02d}s" if m else f"{s}s"


def build_report(
    *,
    manual_name: str,
    page_count: int,
    range_desc: str,
    seed: int | None,
    duration: float,
    page_checks: list[verify.PageCheck],
    role_pages_bad: int,
    unit_checks: list[verify.UnitCheck],
    units_checked: int,
    bbox_findings: list[str],
    spans_checked: int,
    dup_ids: list[str],
    heading_count: int,
    missing_headings: list[tuple[int, str]],
    empty_sections: list[tuple[str, str, bool]],
    gap_rows: list[tuple[str, list[int]]],
    poppler_diffs: list[verify.PopplerDiff],
    unassigned_chars: dict[int, int],
    labels: dict[int, str],
    units: list,
) -> str:
    """report.md: the pass/fail table and counts on top, every failure below."""
    n_pages = len(page_checks)
    page_bad = [pc for pc in page_checks if not pc.ok]
    unit_bad = [uc for uc in unit_checks if not uc.ok]
    substring_bad = [uc for uc in unit_checks if uc.not_substring]
    own_bad = [uc for uc in unit_checks if uc.not_in_own]
    empty_deleted = sum(1 for _i, _t, d in empty_sections if d)
    kinds = Counter(u.kind for u in units)
    sentences = sum(len(u.sentences) for u in units)
    texas = sum(1 for u in units if u.flags.get("texas_change"))
    revised = sum(1 for u in units if u.flags.get("revised"))
    deleted = sum(1 for u in units if u.flags.get("deleted"))

    rows = [
        (
            "Page text = unit lines + headers + unassigned (per page)",
            not page_bad,
            f"{len(page_bad)} of {n_pages} pages differ",
        ),
        (
            "Line roles partition the kept lines (self-check)",
            role_pages_bad == 0,
            f"{role_pages_bad} of {n_pages} pages differ",
        ),
        (
            "Unit text lossless: text + struck = claimed lines (per unit)",
            not unit_bad,
            f"{len(unit_bad)} of {units_checked} units differ",
        ),
        (
            "Unit text contiguous in the claimed lines, page by page",
            not substring_bad,
            f"{len(substring_bad)} units",
        ),
        (
            "Bboxes inside their page (units and sentences)",
            not bbox_findings,
            f"{len(bbox_findings)} of {spans_checked} spans",
        ),
        ("Citation ids unique", not dup_ids, f"{len(dup_ids)} duplicated"),
        (
            "Every printed Section heading is a Section",
            not missing_headings,
            f"{len(missing_headings)} of {heading_count} headings without a section",
        ),
        (
            "Every section has units or is listed below",
            True,
            f"{len(empty_sections)} sections without units ({empty_deleted} deleted)",
        ),
        (
            "Paragraph numbers run 1..n (gaps are real in the manual)",
            True,
            f"{len(gap_rows)} sections with gaps",
        ),
        (
            "pdftotext cross-check within max(10, 1% of the page's chars)",
            not poppler_diffs,
            f"{len(poppler_diffs)} of {n_pages} pages beyond tolerance",
        ),
    ]

    out: list[str] = []
    out.append("# Parse report")
    out.append("")
    out.append(
        f"Manual: `{manual_name}` - {page_count:,} pages - checked: {range_desc}"
        + (f" - overlay seed {seed}" if seed is not None else "")
        + f" - run {fmt_duration(duration)}"
    )
    out.append("")
    out.append("| Check | Result | Count |")
    out.append("| --- | --- | --- |")
    for name, ok, count in rows:
        out.append(f"| {name} | {'PASS' if ok else 'FAIL'} | {count} |")
    out.append("")
    out.append(
        "Units: "
        + ", ".join(f"{n:,} {kind}" for kind, n in sorted(kinds.items()))
        + f" - sentences: {sentences:,} - texas_change: {texas:,}"
        + f" - revised: {revised:,} - deleted: {deleted:,}"
    )
    if unassigned_chars:
        total = sum(unassigned_chars.values())
        out.append(
            f"Unassigned/break text not yet extracted (figures, tables, captions): "
            f"{total:,} chars on {len(unassigned_chars):,} pages"
        )
    out.append("")

    out.append("## Failures")
    out.append("")
    failures: list[str] = []
    for pc in page_bad:
        bit = f"page {verify.fmt_page(pc.page, pc.label)}: "
        parts = []
        if pc.only_own:
            parts.append(f"only in the page text: {verify.describe(pc.only_own)}")
        if pc.only_lines:
            parts.append(f"only in the lines: {verify.describe(pc.only_lines)}")
        failures.append(bit + "; ".join(parts))
    for uc in unit_bad:
        parts = []
        if uc.only_text:
            parts.append(f"in the text, in no claimed line: {verify.describe(uc.only_text)}")
        if uc.only_lines:
            parts.append(f"on the claimed lines, out of the text: {verify.describe(uc.only_lines)}")
        if uc.first_gap is not None:
            pg, ch, expect = uc.first_gap
            parts.append(
                f"order breaks on page {pg}: the line has {ch!r} where the text expects {expect!r}"
            )
        for pg in uc.not_substring:
            parts.append(f"text not a contiguous run on page {pg}")
        failures.append(f"{uc.unit_id}: " + "; ".join(parts))
    failures.extend(bbox_findings)
    failures.extend(f"duplicated id: {i}" for i in dup_ids)
    failures.extend(
        f"printed Section heading without a section: {sid} (page {pg + 1})"
        for pg, sid in sorted(missing_headings)
    )
    if failures:
        out.extend(f"- {f}" for f in sorted(failures))
    else:
        out.append("none")
    out.append("")

    if own_bad:
        out.append("## Units whose text is not a substring of the page's own text (informational)")
        out.append("")
        out.append(
            "Lines the unit does not claim - figure and table labels set between body "
            "lines, and the 'Rev. 1' revision marks set as superscripts - interleave in "
            "PyMuPDF's reading order, so a unit's text need not be contiguous in the "
            "page's whole text. The pages, with how many units they affect:"
        )
        out.append("")
        own_pages: Counter = Counter(pg for uc in own_bad for pg in uc.not_in_own)
        for page_no, n in sorted(own_pages.items()):
            label = labels.get(page_no - 1, "?")
            out.append(f"- {verify.fmt_page(page_no, label)}: {n} units")
        out.append("")

    out.append("## Paragraph number gaps")
    out.append("")
    if gap_rows:
        out.append("| Section | Missing numbers |")
        out.append("| --- | --- |")
        for sec_id, gaps in sorted(gap_rows):
            out.append(f"| {sec_id} | {', '.join(map(str, gaps))} |")
    else:
        out.append("none")
    out.append("")

    out.append("## Sections without units")
    out.append("")
    if empty_sections:
        out.append("| Section | Title | State |")
        out.append("| --- | --- | --- |")
        for sec_id, title, deleted_flag in sorted(empty_sections):
            out.append(f"| {sec_id} | {title} | {'deleted' if deleted_flag else 'no units'} |")
    else:
        out.append("none")
    out.append("")

    out.append("## Pages with unassigned text")
    out.append("")
    if unassigned_chars:
        total = sum(unassigned_chars.values())
        top = sorted(unassigned_chars.items(), key=lambda kv: (-kv[1], kv[0]))[:20]
        out.append(f"{total:,} chars on {len(unassigned_chars):,} pages; the 20 heaviest:")
        out.append("")
        for index, n in top:
            out.append(f"{verify.fmt_page(index + 1, labels[index])}: {n:,}")
    else:
        out.append("none")
    out.append("")

    out.append("## pdftotext differences beyond tolerance")
    out.append("")
    if poppler_diffs:
        out.append(
            "Tolerance: max(10, 1% of the page's character count). The two extractors "
            "differ at glyph level (ligature boundaries, hidden white text), and poppler "
            "reads duplicated figure layers twice where PyMuPDF reads them once, so the "
            "listed pages are expected to be figure/table-heavy pages."
        )
        out.append("")
        for d in sorted(poppler_diffs, key=lambda d: -d.diff):
            out.append(
                f"- page {verify.fmt_page(d.page, d.label)}: {d.diff} chars - "
                f"only poppler: {verify.describe(d.only_poppler)}; "
                f"only PyMuPDF: {verify.describe(d.only_own)}"
            )
    else:
        out.append("none")
    out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--pages",
        help="restrict the checks and the overlays to a page range, 'N' or 'N-M' (1-based)",
    )
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="seed for the random overlay pages"
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    parser.add_argument("--manual", type=Path, default=MANUAL, help="the manual PDF")
    args = parser.parse_args(argv)

    if not args.manual.is_file():
        print(f"parse: the manual is not at {args.manual} (make fetch-manual)", file=sys.stderr)
        return 1
    try:
        doc = pymupdf.open(str(args.manual))
    except pymupdf.FileDataError as exc:
        print(f"parse: {exc}", file=sys.stderr)
        return 1

    t0 = time.monotonic()
    try:
        count = doc.page_count
        lo, hi = parse_pages_spec(args.pages, count) if args.pages else (1, count)
        range_desc = "all pages" if (lo, hi) == (1, count) else f"pages {lo}-{hi}"

        cache: dict[int, pages.Page] = {}

        def page_at(index: int) -> pages.Page:
            if index not in cache:
                cache[index] = pages.load_page(doc, index)
            return cache[index]

        sections = structure.load_sections(doc, page_cache=cache)
        units, _unassigned, roles = extract_paragraphs_with_roles(doc, sections, page_cache=cache)

        # --- per-page checks (check 1 and the role self-check) -------------
        page_checks: list[verify.PageCheck] = []
        role_pages_bad = 0
        unassigned_chars: dict[int, int] = {}
        own_texts: dict[int, str] = {}
        for index in range(lo - 1, hi):
            page = page_at(index)
            own = doc[index].get_text()
            own_texts[index + 1] = own
            kept = [line.text for line in page.lines]
            removed = [line.text for line in page.removed]
            page_checks.append(verify.check_page_text(index + 1, page.label, own, kept, removed))
            role_list = roles.get(index)
            if role_list is None:  # outside every parse range: all lines skipped
                by_role = {"skipped": kept}
            else:
                by_role = {r.role: [] for r in role_list}
                for line, role in zip(page.lines, role_list, strict=True):
                    by_role[role.role].append(line.text)
                    if role.role in ("unassigned", "break"):
                        n = len(verify.normalized_non_space(line.text))
                        unassigned_chars[index] = unassigned_chars.get(index, 0) + n
            a, b = verify.check_role_accounting(kept, by_role)
            if a or b:
                role_pages_bad += 1

        # --- per-unit checks (checks 1b, 3 and 4) ---------------------------
        in_range = [
            u for u in units if u.pdf_pages and lo <= min(u.pdf_pages) and max(u.pdf_pages) <= hi
        ]
        unit_checks: list[verify.UnitCheck] = []
        bbox_findings: list[str] = []
        spans_checked = 0
        for u in in_range:
            pages_ev = [
                (pg, claimed_lines(page_at(pg - 1), roles.get(pg - 1), u.id)) for pg in u.pdf_pages
            ]
            unit_checks.append(verify.check_unit_text(u.id, u.text, u.struck, pages_ev, own_texts))
            spans = u.spans + [sp for s in u.sentences for sp in s["spans"]]
            spans_checked += len(spans)
            rects = {pg: (page_at(pg - 1).width, page_at(pg - 1).height) for pg in u.pdf_pages}
            bbox_findings.extend(verify.check_bboxes(u.id, spans, rects))

        # --- coverage (check 3, whole document) ------------------------------
        dup_ids = verify.duplicate_ids([u.id for u in units])
        # Every printed Section heading on a body page is a Section: the scan
        # covers the same body range load_sections minted from.
        bookmark_starts = [s.start_page for s in sections if s.source == "bookmark"]
        heading_hits = structure.printed_headings(
            doc, min(bookmark_starts), max(bookmark_starts), page_cache=cache
        )
        section_ids = {s.id for s in sections}
        missing_headings = [(pg, sid) for pg, _y, sid in heading_hits if sid not in section_ids]
        by_section: dict[str, list] = {}
        for u in units:
            by_section.setdefault(u.section, []).append(u)
        empty_sections = [(s.id, s.title, s.deleted) for s in sections if s.id not in by_section]
        gap_rows = [
            (s.id, verify.number_gaps([u.number for u in by_section[s.id]]))
            for s in sections
            if s.id in by_section
        ]
        gap_rows = [(s, g) for s, g in gap_rows if g]

        # --- pdftotext cross-check (check 2) ---------------------------------
        poppler = run_pdftotext(args.manual, lo, hi)
        poppler_diffs = [
            d
            for offset, index in enumerate(range(lo - 1, hi))
            if (
                d := verify.check_poppler(
                    index + 1, page_at(index).label, own_texts[index + 1], poppler[offset]
                )
            )
            is not None
        ]

        # --- outputs ----------------------------------------------------------
        args.out.mkdir(parents=True, exist_ok=True)
        with (args.out / "units.jsonl").open("w") as f:
            for u in units:
                f.write(json.dumps(u.to_json(), ensure_ascii=False) + "\n")
        (args.out / "sections.json").write_text(
            json.dumps([dataclasses.asdict(s) for s in sections], ensure_ascii=False, indent=2)
        )

        overlay_pages = sorted(set(FIXED_OVERLAY_PAGES) & set(range(lo, hi + 1)))
        pool = [p for p in range(lo, hi + 1) if p not in overlay_pages]
        overlay_pages += sorted(
            random.Random(args.seed).sample(pool, min(RANDOM_OVERLAY_PAGES, len(pool)))
        )
        for pg in overlay_pages:
            render_overlay(
                doc,
                pg - 1,
                page_at(pg - 1),
                roles.get(pg - 1),
                in_range,
                args.out / "overlays" / f"page-{pg}.png",
            )

        report = build_report(
            manual_name=args.manual.name,
            page_count=count,
            range_desc=range_desc,
            seed=args.seed,
            duration=time.monotonic() - t0,
            page_checks=page_checks,
            role_pages_bad=role_pages_bad,
            unit_checks=unit_checks,
            units_checked=len(unit_checks),
            bbox_findings=bbox_findings,
            spans_checked=spans_checked,
            dup_ids=dup_ids,
            heading_count=len(heading_hits),
            missing_headings=missing_headings,
            empty_sections=empty_sections,
            gap_rows=gap_rows,
            poppler_diffs=poppler_diffs,
            unassigned_chars=unassigned_chars,
            labels={index: page_at(index).label for index in range(lo - 1, hi)},
            units=units,
        )
        (args.out / "report.md").write_text(report)

        print(
            f"parse: {len(units):,} units extracted, {hi - lo + 1:,} pages checked "
            f"({range_desc}) in {fmt_duration(time.monotonic() - t0)} -> {args.out}"
        )
    finally:
        doc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
