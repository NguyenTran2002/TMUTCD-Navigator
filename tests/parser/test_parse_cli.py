import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.accounting import ROLES  # noqa: E402
from tmutcd_navigator.parser.paragraphs import extract_paragraphs_report  # noqa: E402
from tmutcd_navigator.parser.structure import load_sections  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "parse_manual", Path(__file__).resolve().parents[2] / "tools" / "parse_manual.py"
)
parse_manual = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(parse_manual)


@pytest.fixture(scope="module")
def parsed(manual_path, tmp_path_factory):
    """The CLI run over PDF pages 129-130 (Sections 2B.04-2B.07)."""
    out = tmp_path_factory.mktemp("parsed")
    code = parse_manual.main(["--pdf", str(manual_path), "--out", str(out), "--pages", "129-130"])
    return code, out


@pytest.mark.needs_manual
def test_cli_writes_every_output_and_passes(parsed):
    code, out = parsed
    assert code == 0
    units = [json.loads(line) for line in (out / "units.jsonl").read_text().splitlines()]
    ids = [u["id"] for u in units]
    assert ids[:9] == [f"section-2B.04-paragraph-{n}" for n in range(1, 10)]
    assert "section-2B.05-paragraph-2" in ids
    assert all(u["kind"] == "paragraph" and set(u["pdf_pages"]) <= {129, 130} for u in units)

    sections = json.loads((out / "sections.json").read_text())
    stop = next(s for s in sections if s["id"] == "2B.04")
    assert stop["start_page"] == 128 and stop["chapter"] == "2B"

    report = (out / "report.md").read_text()
    assert "Parsed PDF pages 129-130 only: 2 pages" in report
    assert "| Units lossless (text = claimed lines) | PASS | 0 of" in report
    assert "| FAIL |" not in report
    assert "## Failures\n\nNone." in report

    inventory = json.loads((out / "inventory.json").read_text())
    assert [i["id"] for i in inventory["items"]] == ["figure-2B-1"]
    assert inventory["summary"]["counts"]["figure_sheets"] == 1
    assert "## Tables and figures" in report

    overlays = sorted(p.name for p in (out / "overlays").iterdir())
    assert overlays == ["page-129.png", "page-130.png"]
    assert (out / "overlays" / "page-129.png").read_bytes()[:4] == b"\x89PNG"


@pytest.mark.needs_manual
def test_every_line_of_a_page_range_gets_a_role(manual_pdf):
    sections = load_sections(manual_pdf)
    report = extract_paragraphs_report(manual_pdf, sections, pages=range(124, 130))
    assert [acc.page for acc in report.lines] == list(range(125, 131))
    ids = {u.id for u in report.units}
    pieces = [p for acc in report.lines for p in acc.pieces]
    assert {p.role for p in pieces} <= set(ROLES)
    assert {p.unit for p in pieces if p.role == "paragraph"} == ids
    numbers = [p.text.strip() for p in pieces if p.role == "number"]
    assert len(numbers) == len(ids) and all(len(n) == 2 and n.isdigit() for n in numbers)
    # Table 2B-1's cells on PDF page 125 are text no unit holds yet.
    assert any(p.role == "unassigned" for p in report.lines[0].pieces)


def test_parse_pages():
    assert parse_manual.parse_pages(None, 10) == range(10)
    assert parse_manual.parse_pages("3", 10) == range(2, 3)
    assert parse_manual.parse_pages("3-5", 10) == range(2, 5)
    for bad in ("0", "5-3", "11", "x"):
        with pytest.raises(parse_manual.ParseError):
            parse_manual.parse_pages(bad, 10)
