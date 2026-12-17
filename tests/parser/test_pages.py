"""Page model: labels, running headers/footers, styles, revision bars, normalization."""

import pytest

from tmutcd_navigator.parser import pages


@pytest.mark.needs_manual
def test_label_comes_from_pdf_page_labels(manual_pdf):
    # PDF page 129 (viewer numbering) is printed page 87.
    assert pages.load_page(manual_pdf, 128).label == "87"


@pytest.mark.needs_manual
def test_running_header_footer_moved_aside(manual_pdf):
    page = pages.load_page(manual_pdf, 128)
    removed = {line.text.strip() for line in page.removed}
    assert {"TMUTCD 2025", "Page 87", "November 2025"} <= removed
    assert any(line.text.startswith("Sect. 2B.04") for line in page.removed)
    kept = [line.text.strip() for line in page.lines]
    assert not ({"TMUTCD 2025", "Page 87", "November 2025"} & set(kept))
    assert not any(text.startswith("Sect. 2B.04") for text in kept)


@pytest.mark.needs_manual
def test_revised_page_header_moved_aside(manual_pdf):
    # Section 4L.02 pages are revised: the header carries "Revision 1" and the
    # footer carries the November 2026 revision date.
    page = pages.load_page(manual_pdf, 866)
    assert page.label == "825"
    removed = {line.text.strip() for line in page.removed}
    assert "TMUTCD 2025 Revision 1" in removed
    assert not any("November 2026" in line.text for line in page.lines)


@pytest.mark.needs_manual
def test_standard_text_is_bold(manual_pdf):
    page = pages.load_page(manual_pdf, 128)
    spans = [sp for line in page.lines for sp in line.spans]
    assert any(
        sp.bold and sp.text.strip() == "Secondary legends shall not be used on STOP sign faces."
        for sp in spans
    )


@pytest.mark.needs_manual
def test_guidance_text_is_italic(manual_pdf):
    page = pages.load_page(manual_pdf, 128)
    lines = page.lines
    heading = next(i for i, line in enumerate(lines) if line.text.strip() == "Guidance:")
    para = lines[heading + 1]
    assert para.text.lstrip().startswith("07")
    assert any(sp.italic for sp in para.spans if sp.text.strip())


def test_normalize_broken_ffi_ligature():
    assert pages.normalize_text("Traﬃ  c") == "Traffic"


@pytest.mark.needs_manual
def test_revision_bars_outside_body(manual_pdf):
    # The 4L.02 pages are revised; each bar must sit clear of every kept line's
    # x-range (bars stand just outside the body column, beside their "Rev. 1" label).
    page = pages.load_page(manual_pdf, 866)
    assert page.revision_bars
    for rect in pages._revision_bar_rects(manual_pdf[866]):
        for line in page.lines:
            assert not (rect.x0 <= line.bbox[2] and line.bbox[0] <= rect.x1)
