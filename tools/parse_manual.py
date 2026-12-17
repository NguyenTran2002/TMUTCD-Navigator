"""Parse the manual into citable units and prove, in a report, that the parse lost nothing.

    uv run tools/parse_manual.py                    # the whole manual
    uv run tools/parse_manual.py --pages 125-135    # a quick run over PDF pages 125-135

Writes to data/parsed/ (or --out): units.jsonl (one unit per line, document order: paragraphs
and table sheets), sections.json, inventory.json (every table and figure sheet, by its caption),
tables-status.json (every table sheet: pass or fail, and why), report.md (every check, pass or
fail, and every failure) and overlays/page-<n>.png (the boxes drawn on a sample of pages).
`make parse` runs the same.
"""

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

import pymupdf

from tmutcd_navigator.parser.accounting import ROLES, PageLines
from tmutcd_navigator.parser.inventory import Inventory, inventory_report
from tmutcd_navigator.parser.inventory import markdown as inventory_markdown
from tmutcd_navigator.parser.pages import load_page, normalize_text, revision_bar_rects
from tmutcd_navigator.parser.paragraphs import (
    Extraction,
    body_pages,
    extract_paragraphs_report,
    unparsed_lines,
)
from tmutcd_navigator.parser.structure import Section, load_sections
from tmutcd_navigator.parser.tables import SheetResult, claim_lines, extract_tables, status_json
from tmutcd_navigator.parser.tables import markdown as tables_markdown
from tmutcd_navigator.parser.units import PTYPES, Unit
from tmutcd_navigator.parser.verify import (
    ACCOUNTING,
    BBOXES,
    LOSSLESS,
    PAGE_MODEL,
    PAGE_ORDER,
    PDFTOTEXT,
    SUBSTRING,
    UNEXTRACTED_ROLES,
    UNIQUE_IDS,
    EmptySection,
    Finding,
    NumberGap,
    TextComparison,
    chars,
    check_accounting,
    check_bboxes,
    check_lossless,
    check_page_model,
    check_page_order,
    check_substrings,
    check_unique_ids,
    compare_texts,
    describe,
    empty_sections,
    number_gaps,
    split_pdftotext,
    unextracted,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PDF = REPO_ROOT / "data" / "manual" / "tmutcd-revision-1-2026-10-12.pdf"
DEFAULT_OUT = REPO_ROOT / "data" / "parsed"

# PDF pages always drawn: Sections 2B.04-2B.05 (the reference page), a page of figures beside
# text, and a revised Texas page; then a seeded random sample of body pages.
OVERLAY_PAGES = (129, 125, 970)
OVERLAY_SAMPLE = 10
DEFAULT_SEED = 2026
OVERLAY_DPI = 100
LEGEND_HEIGHT = 16.0  # points added above the page for the legend

PTYPE_COLORS = {
    "Standard": (0.85, 0.1, 0.1),
    "Guidance": (0.95, 0.6, 0.0),
    "Option": (0.1, 0.6, 0.2),
    "Support": (0.5, 0.5, 0.5),
}
NO_PTYPE_COLOR = (0.0, 0.0, 0.0)
SENTENCE_COLOR = (0.1, 0.3, 0.95)
REVISION_COLOR = (0.9, 0.0, 0.9)
UNASSIGNED_COLOR = (1.0, 0.85, 0.0)

# pdftotext tolerance: two glyphs of one character this close (points) are one drawn twice.
DUPLICATE_GLYPH_DISTANCE = 1.5

_PYMUPDF_ONLY_HYPHEN = "hyphen at a line end (pdftotext joins the word and drops it)"
_PYMUPDF_ONLY_DUPLICATE = "glyph drawn twice at one spot (pdftotext keeps one)"
_POPPLER_ONLY_ACTUALTEXT = "figure text PyMuPDF replaces by the figure's /ActualText"
_POPPLER_ONLY_OFF_PAGE = "text outside the page box (PyMuPDF clips it)"


class ParseError(RuntimeError):
    """Bad arguments, or the manual is missing."""


def parse_pages(spec: str | None, count: int) -> range:
    """A 1-based page range "N" or "N-M" (inclusive) as 0-based indexes; None means all."""
    if not spec:
        return range(count)
    first, _, last = spec.partition("-")
    try:
        a, b = int(first), int(last or first)
    except ValueError:
        raise ParseError(f"--pages: expected N or N-M, got {spec!r}") from None
    if not 1 <= a <= b <= count:
        raise ParseError(f"--pages: {spec} is not within 1-{count}")
    return range(a - 1, b)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF, help="the manual PDF")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output folder")
    parser.add_argument("--pages", help="PDF pages to parse, 1-based: N or N-M (default all)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="overlay sample seed")
    args = parser.parse_args(argv)
    try:
        report = run(args.pdf, args.out, args.pages, args.seed)
    except ParseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(report.summary())
    return 0 if report.passed else 1


@dataclasses.dataclass
class Report:
    out: Path
    passed: bool
    rows: list[tuple[str, str, str]]
    seconds: float

    def summary(self) -> str:
        width = max(len(name) for name, _, _ in self.rows)
        lines = [f"{name:<{width}}  {result:<7} {count}" for name, result, count in self.rows]
        lines.append(f"{self.seconds:.0f} s; report: {self.out / 'report.md'}")
        return "\n".join(lines)


def run(pdf: Path, out: Path, pages_spec: str | None, seed: int) -> Report:
    """Parse, check, and write every output; return the top of the report."""
    if not pdf.is_file():
        raise ParseError(f"no manual at {pdf} (make fetch-manual)")
    started = time.monotonic()
    doc = pymupdf.open(pdf)
    pages = parse_pages(pages_spec, len(doc))
    sections = load_sections(doc)
    extraction = extract_paragraphs_report(
        doc, sections, pages=None if pages_spec is None else pages
    )
    walked = {acc.page for acc in extraction.lines}
    accounts = {acc.page: acc for acc in extraction.lines}
    for index in pages:
        if index + 1 not in walked:
            accounts[index + 1] = unparsed_lines(load_page(doc, index))
    accounts = dict(sorted(accounts.items()))
    page_texts = {index + 1: doc[index].get_text() for index in pages}
    if pages_spec is None:
        covered = sections
    else:
        covered = [s for s in sections if s.start_page in pages]

    inventory = inventory_report(doc, sections, pages=None if pages_spec is None else pages)
    tables_started = time.monotonic()
    tables = extract_tables(doc, inventory.items, sections)
    for result in tables:
        if result.unit is not None:
            problems = claim_lines(accounts[result.item.pdf_page], result)
            if problems:
                result.status, result.unit = "fail", None
                result.reasons += problems
    tables_seconds = time.monotonic() - tables_started
    units = merge_units(extraction.units, [r.unit for r in tables if r.unit is not None])
    checks = Checks(
        doc, pdf, pages, accounts, page_texts, units, extraction, covered, inventory, tables
    )
    out.mkdir(parents=True, exist_ok=True)
    _write_units(out / "units.jsonl", units)
    (out / "tables-status.json").write_text(
        json.dumps(status_json(tables), indent=1, ensure_ascii=False) + "\n"
    )
    (out / "sections.json").write_text(
        json.dumps([dataclasses.asdict(s) for s in sections], indent=1, ensure_ascii=False) + "\n"
    )
    write_inventory(out / "inventory.json", inventory)
    overlay_pages = _overlay_sample(doc, sections, pages, seed)
    draw_overlays(pdf, out / "overlays", overlay_pages, units, accounts)
    seconds = time.monotonic() - started
    text = checks.markdown(seconds, pages_spec, seed, overlay_pages)
    report = text + "\n" + inventory_markdown(inventory) + "\n" + tables_markdown(tables)
    report += f"\nTable pass time: {tables_seconds:.0f} s.\n"
    (out / "report.md").write_text(report)
    return Report(out, checks.passed, checks.rows(), seconds)


def merge_units(paragraphs: list[Unit], sheets: list[Unit]) -> list[Unit]:
    """Paragraphs and table sheets in document order: each sheet goes before the first
    paragraph that starts after its top (by page, then height); paragraphs keep their order."""

    def start(unit: Unit) -> tuple[int, float]:
        first = unit.spans[0] if unit.spans else None
        return (first.page, first.bbox[1]) if first else (unit.pdf_pages[0], 0.0)

    pending = sorted(sheets, key=start)
    out: list[Unit] = []
    for para in paragraphs:
        while pending and start(pending[0]) < start(para):
            out.append(pending.pop(0))
        out.append(para)
    return out + pending


def write_inventory(path: Path, inventory: Inventory) -> None:
    """inventory.json: a summary block (counts by kind and Part, problems), then every item."""
    path.write_text(json.dumps(inventory.to_json(), indent=1, ensure_ascii=False) + "\n")


def _write_units(path: Path, units: list[Unit]) -> None:
    with path.open("w") as f:
        for unit in units:
            f.write(json.dumps(unit.to_json(), ensure_ascii=False) + "\n")


# Checks


class Checks:
    """Every check run over one parse, and the report it makes."""

    def __init__(
        self,
        doc: pymupdf.Document,
        pdf: Path,
        pages: range,
        accounts: dict[int, PageLines],
        page_texts: dict[int, str],
        units: list[Unit],
        extraction: Extraction,
        sections: list[Section],
        inventory: Inventory | None = None,
        tables: list[SheetResult] | None = None,
    ):
        norm = normalize_text
        self.inventory = inventory
        self.tables = tables
        self.accounts = accounts
        self.units = units
        self.extraction = extraction
        self.labels = {p: acc.label for p, acc in accounts.items()}
        self.findings: dict[str, list[Finding]] = {}
        for acc in accounts.values():
            self._add(PAGE_MODEL, check_page_model(acc, page_texts[acc.page], norm))
            self._add(ACCOUNTING, check_accounting(acc, norm))
        self._add(LOSSLESS, check_lossless(units, accounts.values(), norm))
        self._add(SUBSTRING, check_substrings(units, accounts.values(), norm))
        self._add(PAGE_ORDER, check_page_order(units, page_texts, norm))
        self._add(UNIQUE_IDS, check_unique_ids(units))
        sizes = {p: (acc.width, acc.height) for p, acc in accounts.items()}
        self._add(BBOXES, check_bboxes(units, sizes))
        self.pdftotext = compare_with_pdftotext(doc, pdf, pages, page_texts)
        if self.pdftotext is not None:
            self._add(
                PDFTOTEXT,
                [
                    Finding(
                        PDFTOTEXT,
                        c.page,
                        "",
                        "only in PyMuPDF "
                        + (describe(Counter(), c.only_pymupdf) or "nothing")
                        + "; only in pdftotext "
                        + (describe(Counter(), c.only_poppler) or "nothing"),
                    )
                    for c in self.pdftotext
                    if c.beyond_tolerance
                ],
            )
        self.empty: list[EmptySection] = empty_sections(sections, units)
        self.gaps: list[NumberGap] = number_gaps(units)
        self.unextracted = {p: unextracted(acc, norm) for p, acc in accounts.items()}
        self.body = {acc.page for acc in extraction.lines}

    def _add(self, check: str, findings: list[Finding]) -> None:
        self.findings.setdefault(check, []).extend(findings)

    @property
    def passed(self) -> bool:
        return all(result != "FAIL" for _, result, _ in self.rows())

    def rows(self) -> list[tuple[str, str, str]]:
        """(check, PASS/FAIL/INFO/SKIPPED, count) for the table at the top of the report."""
        f = self.findings
        pages = len(self.accounts)

        def failing(check: str, what: str, total: int) -> tuple[str, str, str]:
            n = len({x.page for x in f[check]} if what == "pages" else f[check])
            return (check, "FAIL" if n else "PASS", f"{n} of {total} {what}")

        n_units = len(self.units)
        rows = [
            failing(PAGE_MODEL, "pages", pages),
            failing(ACCOUNTING, "pages", pages),
            failing(LOSSLESS, "units", n_units),
            failing(SUBSTRING, "units", n_units),
        ]
        if self.pdftotext is None:
            rows.append((PDFTOTEXT, "SKIPPED", "pdftotext not found"))
        else:
            rows.append(failing(PDFTOTEXT, "pages", pages))
        rows += [
            failing(UNIQUE_IDS, "units", n_units),
            failing(BBOXES, "boxes", sum(_box_count(u) for u in self.units)),
        ]
        dup = len(self.extraction.duplicates)
        rows.append(
            ("Paragraph numbers printed twice", "FAIL" if dup else "PASS", f"{dup} dropped")
        )
        problems = len(self.extraction.problems)
        rows.append(("Extractor problems", "FAIL" if problems else "PASS", str(problems)))
        deleted = sum(e.deleted for e in self.empty)
        rows.append(
            (
                "Sections with no unit (listed)",
                "INFO",
                f"{len(self.empty)} ({deleted} deleted, {len(self.empty) - deleted} other)",
            )
        )
        rows.append(("Paragraph-number gaps (listed)", "INFO", f"{len(self.gaps)} Sections"))
        order = len(f[PAGE_ORDER])
        rows.append((PAGE_ORDER, "INFO", f"{order} of {n_units} units not one run"))
        waiting = sum(sum(v.values()) for v in self.unextracted.values())
        with_text = sum(1 for v in self.unextracted.values() if sum(v.values()))
        rows.append(
            ("Text not in a unit yet (listed)", "INFO", f"{waiting} chars, {with_text} pages")
        )
        if self.tables is not None:
            c = Counter(r.status for r in self.tables)
            rows.append(
                (
                    "Table sheets: word check (listed)",
                    "INFO",
                    f"{c['pass']} pass, {c['fail']} fail, {c['deleted']} deleted, of "
                    f"{len(self.tables)} sheets",
                )
            )
        if self.inventory is not None:
            c = self.inventory.counts()
            rows.append(
                (
                    "Tables and figures (listed)",
                    "INFO",
                    f"{c['table_sheets']} table sheets, {c['figure_sheets']} figure sheets, "
                    f"{c['untitled_tables']} untitled; {len(self.inventory.problems)} problems",
                )
            )
        return rows

    def ref(self, page: int | None) -> str:
        if page is None:
            return "-"
        label = self.labels.get(page)
        return f"{page} ({label})" if label else str(page)

    def markdown(self, seconds: float, pages_spec: str | None, seed: int, overlays: list[int]):
        units = self.units
        sentences = sum(len(u.sentences or []) for u in units)
        kinds = Counter(u.kind for u in units)
        out = ["# Parse report", ""]
        scope = f"PDF pages {pages_spec} only" if pages_spec else "the whole manual"
        out.append(
            f"Parsed {scope}: {len(self.accounts)} pages, {len(self.body)} of them body pages "
            f"walked for paragraphs. Run time {seconds:.0f} s."
        )
        if pages_spec:
            out.append(
                "A page range starts inside a Section with no paragraph type, so units cut by "
                "its edges, gaps and empty Sections near them are artefacts of the range."
            )
        out += ["", "| Check | Result | Count |", "| --- | --- | --- |"]
        out += [f"| {name} | {result} | {count} |" for name, result, count in self.rows()]
        out += ["", "| Totals | |", "| --- | --- |"]
        for kind, n in sorted(kinds.items()):
            out.append(f"| Units: {kind} | {n} |")
        out.append(f"| Sentences | {sentences} |")
        out.append(f"| Units with Texas changes (blue text) | {_count(units, 'texas_change')} |")
        out.append(
            "| Sentences with Texas changes | "
            f"{sum(s.flags.texas_change for u in units for s in u.sentences or [])} |"
        )
        out.append(f"| Units revised (margin bar) | {_count(units, 'revised')} |")
        out.append(f"| Units deleted (struck, DELETED) | {_count(units, 'deleted')} |")
        out.append(f"| Units with struck text | {sum(bool(u.struck) for u in units)} |")
        out.append(f"| Run time | {seconds:.0f} s |")
        out += ["", _HOW_TO_READ, ""]

        out += ["## Failures", ""]
        failed = False
        for check in (
            PAGE_MODEL,
            ACCOUNTING,
            LOSSLESS,
            SUBSTRING,
            PDFTOTEXT,
            UNIQUE_IDS,
            BBOXES,
        ):
            findings = self.findings.get(check, [])
            if findings:
                failed = True
                out += [f"### {check} ({len(findings)})", ""]
                out += self._finding_lines(findings) + [""]
        if self.extraction.duplicates:
            failed = True
            out += ["### Paragraph numbers printed twice (later copies dropped)", ""]
            out += [f"- {d}" for d in self.extraction.duplicates] + [""]
        if self.extraction.problems:
            failed = True
            out += ["### Extractor problems", ""]
            out += [f"- {p}" for p in self.extraction.problems] + [""]
        if not failed:
            out += ["None.", ""]

        out += ["## Lists", ""]
        out += self._empty_sections() + self._gaps() + self._unextracted()
        out += self._pdftotext_explained() + self._page_order()
        if self.extraction.joins:
            out += ["### Paragraphs continued beside a figure", ""]
            out += [f"- {j}" for j in self.extraction.joins] + [""]
        out += ["### Overlays", ""]
        out.append(
            f"overlays/page-<n>.png for PDF pages {', '.join(self.ref(p) for p in overlays)} "
            f"(seed {seed}). Paragraph boxes by type: Standard red, Guidance amber, Option green, "
            "Support grey; sentence boxes thin blue; revision bars magenta; unassigned lines "
            "filled yellow."
        )
        out += ["", "### Line roles", ""]
        out += [f"- `{role}`: {meaning}" for role, meaning in ROLES.items()]
        return "\n".join(out) + "\n"

    def _finding_lines(self, findings: list[Finding]) -> list[str]:
        ordered = sorted(findings, key=lambda x: (x.page or 0, x.subject))
        return [
            f"- {self.ref(x.page)}" + (f" {x.subject}" if x.subject else "") + f": {x.detail}"
            for x in ordered
        ]

    def _empty_sections(self) -> list[str]:
        out = [f"### Sections with no unit ({len(self.empty)})", ""]
        if not self.empty:
            return out + ["None.", ""]
        for e in self.empty:
            mark = "deleted" if e.deleted else "no numbered paragraph"
            out.append(f"- {e.id} {e.title}: {mark}")
        return out + [""]

    def _gaps(self) -> list[str]:
        out = [f"### Paragraph-number gaps ({len(self.gaps)} Sections)", ""]
        if not self.gaps:
            return out + ["None.", ""]
        for g in self.gaps:
            note = f"missing {', '.join(map(str, g.missing))}" if g.missing else ""
            if g.out_of_order:
                note += ("; " if note else "") + "out of order"
            out.append(f"- {g.section}: numbers {_runs(g.numbers)}; {note}")
        return out + [""]

    def _unextracted(self) -> list[str]:
        rows = [(p, v) for p, v in self.unextracted.items() if sum(v.values()) and p in self.body]
        outside = sum(sum(v.values()) for p, v in self.unextracted.items() if p not in self.body)
        total = Counter()
        for _, v in rows:
            total.update(v)
        out = [
            "### Text not in a unit yet",
            "",
            f"Body pages: {sum(total.values())} characters on {len(rows)} pages "
            f"({', '.join(f'{r} {total[r]}' for r in UNEXTRACTED_ROLES)}): figure and table "
            "text, captions, titles and figure notes, which later units will claim. Pages "
            f"outside the body (front matter, appendices): {outside} characters, not parsed. "
            "Figure text that PyMuPDF does not see at all (a figure's /ActualText stands in for "
            "it) is not counted here: see the pdftotext lists below.",
            "",
            "Pages with the most:",
            "",
        ]
        top = sorted(rows, key=lambda r: (-sum(r[1].values()), r[0]))[:20]
        out += [f"- {self.ref(p)}: {sum(v.values())}" for p, v in top]
        out += ["", "Every body page with text not in a unit (unassigned / break / skipped):", ""]
        out += [
            f"- {self.ref(p)}: {' / '.join(str(v[r]) for r in UNEXTRACTED_ROLES)}" for p, v in rows
        ]
        return out + [""]

    def _pdftotext_explained(self) -> list[str]:
        if self.pdftotext is None:
            return []
        totals: Counter[str] = Counter()
        actual: list[tuple[int, int]] = []
        for c in self.pdftotext:
            totals.update(c.explained)
            if c.explained.get(_POPPLER_ONLY_ACTUALTEXT):
                actual.append((c.page, c.explained[_POPPLER_ONLY_ACTUALTEXT]))
        out = ["### pdftotext differences within tolerance", ""]
        out += [f"- {reason}: {n} characters" for reason, n in sorted(totals.items())]
        out += [
            "",
            f"Pages where a figure's /ActualText hides its text from PyMuPDF ({len(actual)}; "
            "characters hidden):",
            "",
        ]
        out += [f"- {self.ref(p)}: {n}" for p, n in actual]
        return out + [""]

    def _page_order(self) -> list[str]:
        findings = self.findings.get(PAGE_ORDER, [])
        out = [f"### {PAGE_ORDER}: not one run ({len(findings)}, informational)", ""]
        if not findings:
            return out + ["None.", ""]
        return out + self._finding_lines(findings) + [""]


_HOW_TO_READ = (
    "Every character of a page's text (PyMuPDF) is in one of its lines; every line is split "
    "into pieces with a role (listed at the end), and the pieces add up to the lines. A unit "
    "is lossless when its text and struck fragments hold exactly the characters of the lines "
    "it claimed, less its paragraph number. Non-space characters are compared, after the "
    "normalizations in `parser/pages.py`. Pages are PDF pages (1-based), printed labels in "
    "parentheses."
)


def _count(units: list[Unit], flag: str) -> int:
    return sum(bool(getattr(u.flags, flag)) for u in units)


def _box_count(unit: Unit) -> int:
    rows = sum(len(row.get("spans", [])) for row in unit.rows or [])
    return len(unit.spans) + sum(len(s.spans) for s in unit.sentences or []) + rows


def _runs(numbers: list[int]) -> str:
    """1, 2, 3, 5 -> "1-3, 5"."""
    out: list[str] = []
    start = prev = None
    for n in numbers + [None]:
        if start is not None and (n is None or n != prev + 1):
            out.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = None
        if n is not None and start is None:
            start = n
        prev = n
    return ", ".join(out)


# pdftotext


def compare_with_pdftotext(
    doc: pymupdf.Document, pdf: Path, pages: range, page_texts: dict[int, str]
) -> list[TextComparison] | None:
    """PyMuPDF's text of each page against poppler's, or None when pdftotext is not installed.

    Tolerated: a hyphen only PyMuPDF has (pdftotext joins a word split at a line end and drops
    its hyphen); a glyph PyMuPDF reports twice at one spot (pdftotext merges overprinted
    duplicates); and text only pdftotext has that PyMuPDF yields once told to ignore
    /ActualText (MuPDF reports a figure's /ActualText, a single space, instead of the text drawn
    in it) or not to clip to the page (some figures reach past the page edge).
    """
    exe = shutil.which("pdftotext")
    if exe is None:
        return None
    first, last = pages.start + 1, pages.stop
    cmd = [exe, "-f", str(first), "-l", str(last), "-enc", "UTF-8", str(pdf), "-"]
    output = subprocess.run(cmd, capture_output=True, check=True).stdout.decode("utf-8")
    poppler = split_pdftotext(output, len(pages))
    norm = normalize_text
    results = []
    for index, theirs_text in zip(pages, poppler, strict=True):
        ours = chars(page_texts[index + 1], norm)
        theirs = chars(theirs_text, norm)
        ours_extra: list[tuple[str, Counter[str]]] = [
            (_PYMUPDF_ONLY_HYPHEN, Counter({"-": ours["-"]}))
        ]
        theirs_extra: list[tuple[str, Counter[str]]] = []
        only_ours = ours - theirs
        only_ours.pop("-", None)
        if only_ours:
            ours_extra.append((_PYMUPDF_ONLY_DUPLICATE, _duplicate_glyphs(doc[index])))
        if theirs - ours:
            flags = pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_IGNORE_ACTUALTEXT
            actual = chars(doc[index].get_text(flags=flags), norm)
            unclipped = chars(doc[index].get_text(flags=flags & ~pymupdf.TEXT_MEDIABOX_CLIP), norm)
            theirs_extra = [
                (_POPPLER_ONLY_ACTUALTEXT, actual - ours),
                (_POPPLER_ONLY_OFF_PAGE, unclipped - actual),
            ]
        results.append(compare_texts(index + 1, ours, theirs, ours_extra, theirs_extra))
    return results


def _duplicate_glyphs(page: pymupdf.Page) -> Counter[str]:
    """Characters PyMuPDF reports again at (nearly) the origin of the same character."""
    seen: dict[str, list[tuple[float, float]]] = {}
    dups: Counter[str] = Counter()
    d = DUPLICATE_GLYPH_DISTANCE
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for ch in span["chars"]:
                    c = normalize_text(ch["c"])
                    if not c.strip():
                        continue
                    x, y = ch["origin"]
                    spots = seen.setdefault(c, [])
                    if any(abs(x - sx) < d and abs(y - sy) < d for sx, sy in spots):
                        dups[c] += 1
                    else:
                        spots.append((x, y))
    return dups


# Overlays


def _overlay_sample(
    doc: pymupdf.Document, sections: list[Section], pages: range, seed: int
) -> list[int]:
    """The fixed overlay pages in range, then a seeded sample of the other body pages."""
    in_range = {i + 1 for i in pages}
    fixed = [p for p in OVERLAY_PAGES if p in in_range]
    body = [i + 1 for i in body_pages(doc, sections) if i + 1 in in_range and i + 1 not in fixed]
    sample = random.Random(seed).sample(body, min(OVERLAY_SAMPLE, len(body)))
    return fixed + sorted(sample)


def draw_overlays(
    pdf: Path, folder: Path, pages: list[int], units: list[Unit], accounts: dict[int, PageLines]
) -> None:
    """Render each page at 100 DPI with its boxes drawn over it and a legend above it."""
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("page-*.png"):
        old.unlink()
    src = pymupdf.open(pdf)
    by_page: dict[int, list[Unit]] = {}
    for unit in units:
        for p in unit.pdf_pages:
            by_page.setdefault(p, []).append(unit)
    for page in pages:
        _overlay(src, page, by_page.get(page, []), accounts.get(page)).save(
            folder / f"page-{page}.png"
        )


def _overlay(
    src: pymupdf.Document, page: int, units: list[Unit], acc: PageLines | None
) -> pymupdf.Pixmap:
    original = src[page - 1]
    width, height = original.rect.width, original.rect.height
    m = LEGEND_HEIGHT
    out = pymupdf.open()
    canvas = out.new_page(width=width, height=height + m)
    canvas.show_pdf_page(pymupdf.Rect(0, m, width, height + m), src, page - 1)

    def rect(b) -> pymupdf.Rect:
        return pymupdf.Rect(b[0], b[1] + m, b[2], b[3] + m)

    for piece in acc.pieces if acc else []:
        if piece.role == "unassigned":
            canvas.draw_rect(
                rect(piece.bbox), color=None, fill=UNASSIGNED_COLOR, fill_opacity=0.3, overlay=True
            )
    for x0, y0, x1, y1 in revision_bar_rects(original):
        canvas.draw_rect(rect((x0 - 1, y0, x1 + 1, y1)), color=REVISION_COLOR, fill=REVISION_COLOR)
    for unit in units:
        color = PTYPE_COLORS.get(unit.ptype or "", NO_PTYPE_COLOR)
        for region in unit.spans:
            if region.page == page:
                canvas.draw_rect(rect(region.bbox), color=color, width=1.2)
        for sentence in unit.sentences or []:
            for region in sentence.spans:
                if region.page == page:
                    canvas.draw_rect(rect(region.bbox), color=SENTENCE_COLOR, width=0.4)

    legend = [(f"PDF page {page}:", (0, 0, 0))]
    legend += [(name, PTYPE_COLORS[name]) for name in PTYPES]
    legend += [
        ("sentence", SENTENCE_COLOR),
        ("revision bar", REVISION_COLOR),
        ("unassigned (fill)", (0.75, 0.6, 0.0)),
    ]
    x = 6.0
    for text, color in legend:
        canvas.insert_text((x, m - 4.5), text, fontsize=8, fontname="helv", color=color)
        x += pymupdf.get_text_length(text, fontname="helv", fontsize=8) + 10
    return canvas.get_pixmap(dpi=OVERLAY_DPI)


if __name__ == "__main__":
    sys.exit(main())
