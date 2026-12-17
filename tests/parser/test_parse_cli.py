"""The parse CLI on a page range of the manual: outputs, report and overlays."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "tools" / "parse_manual.py"


@pytest.fixture(scope="module")
def run_cli(manual_path, tmp_path_factory):
    out = tmp_path_factory.mktemp("parsed")
    result = subprocess.run(
        [sys.executable, str(TOOL), "--pages", "129-131", "--out", str(out)],
        capture_output=True,
        text=True,
        timeout=1800,
    )
    assert result.returncode == 0, result.stderr
    return out


@pytest.mark.needs_manual
def test_outputs_written(run_cli):
    for name in ("units.jsonl", "sections.json", "report.md"):
        assert (run_cli / name).is_file(), name
    # page 129 is a fixed overlay page and lies in the range
    assert (run_cli / "overlays" / "page-129.png").is_file()


@pytest.mark.needs_manual
def test_units_jsonl_is_the_whole_manual(run_cli):
    lines_ = (run_cli / "units.jsonl").read_text().splitlines()
    assert len(lines_) > 1000  # the extraction is whole-manual even in range mode
    first = json.loads(lines_[0])
    assert first["id"].startswith("section-")
    assert first["kind"] == "paragraph"
    assert isinstance(first["sentences"], list)
    ids = [json.loads(line)["id"] for line in lines_]
    assert len(ids) == len(set(ids))


@pytest.mark.needs_manual
def test_sections_json(run_cli):
    sections = json.loads((run_cli / "sections.json").read_text())
    assert len(sections) > 900
    assert set(sections[0]) == {
        "id",
        "title",
        "chapter",
        "chapter_title",
        "part",
        "part_title",
        "start_page",
        "end_page",
        "deleted",
        "source",
    }
    assert all(s["source"] in ("bookmark", "heading") for s in sections)


@pytest.mark.needs_manual
def test_report_has_the_top_table(run_cli):
    report = (run_cli / "report.md").read_text()
    assert report.startswith("# Parse report")
    assert "| Check | Result | Count |" in report
    for check in (
        "Unit text lossless",
        "pdftotext cross-check",
        "Paragraph number gaps",
        "Sections without units",
        "Pages with unassigned text",
    ):
        assert check in report, check
    # page numbers are 1-based with the printed label in parentheses
    assert re.search(r"\d+ \(\d+\)", report)
    # the checked range is the requested one
    assert "pages 129-131" in report
