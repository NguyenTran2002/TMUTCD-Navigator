import re

import pytest

pytest.importorskip("pymupdf")

import pymupdf  # noqa: E402

from tmutcd_navigator.parser.pages import (  # noqa: E402
    NORMALIZATIONS,
    Line,
    Span,
    _spans,
    _strikes,
    is_struck,
    load_page,
    normalize_text,
    revision_bar_rects,
    strike_rects,
)

STOP_SIGN = 128  # PDF page 129, printed "Page 87": Sections 2B.04 and 2B.05
REVISED = (866, 867)  # Section 4L.01-4L.02, headed "TMUTCD 2025 Revision 1"
LIGATURES = "\ufb00\ufb01\ufb02\ufb03\ufb04"


def _texts(lines):
    return [line.text.strip() for line in lines]


# Normalization (no PDF needed)


def test_broken_ffi_ligature_becomes_letters():
    assert normalize_text("Tra\ufb03  c") == "Traffic"


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Bu\ufb00 er", "Buffer"),
        ("Identi\ufb01 cation", "Identification"),
        ("O\ufb00 -Site", "Off-Site"),
        ("o\ufb00  Freeway", "off Freeway"),  # one phantom space, one real
        ("\ufb01rst \ufb02ow e\ufb00ect a\ufb04uent", "first flow effect affluent"),
        ("traf\u00adfic", "traffic"),
        ("STOP\u00a0sign", "STOP sign"),
        ("07\u2003 \u2003On", "07   On"),
        ("R1\u20111", "R1-1"),
        ("TMUTCD 2025 Revision 1\x08", "TMUTCD 2025 Revision 1"),
    ],
)
def test_normalize_text(raw, clean):
    assert normalize_text(raw) == clean


def test_normalize_text_leaves_plain_text_alone():
    text = "Section 2B.04, Par. 2: \u201cshall not\u201d \u2014 \u00bd inch\ttab"
    assert normalize_text(text) == text


def test_every_normalization_rule_is_listed():
    names = [name for name, _, _ in NORMALIZATIONS]
    assert len(names) == len(set(names))
    for name, pattern, replacement in NORMALIZATIONS:
        assert name and isinstance(replacement, str)
        re.compile(pattern)
    for char in LIGATURES + "\u00ad\u00a0":
        assert any(re.fullmatch(pattern, char) for _, pattern, _ in NORMALIZATIONS)


# Strike-through (no PDF needed)

DARK = (0.137, 0.122, 0.125)  # #231F20, the colour of every strike in the manual


def _raw_span(text: str, x0: float = 100.0, y0: float = 100.0, width: float = 6.0) -> dict:
    """A rawdict-style span: one character box `width` wide per character, 15 pt tall."""
    chars = [
        {"c": c, "bbox": (x0 + k * width, y0, x0 + (k + 1) * width, y0 + 15.0)}
        for k, c in enumerate(text)
    ]
    bbox = (x0, y0, x0 + len(text) * width, y0 + 15.0)
    return {
        "chars": chars,
        "bbox": bbox,
        "font": "TimesNewRoman",
        "size": 11.0,
        "flags": 0,
        "color": 0x231F20,
    }


def _line_drawing(x0: float, x1: float, y: float, width: float = 1.14, color=DARK) -> dict:
    return {
        "type": "s",
        "items": [("l", pymupdf.Point(x0, y), pymupdf.Point(x1, y))],
        "color": color,
        "width": width,
    }


def _blocks(*spans: dict) -> list[dict]:
    return [{"lines": [{"bbox": s["bbox"], "spans": [s]} for s in spans]}]


def test_a_character_is_struck_by_a_line_through_its_middle():
    char = (100.0, 100.0, 106.0, 115.0)
    assert is_struck(char, [(98.0, 107.4, 120.0, 108.6)])  # 52 % down: a strike
    assert not is_struck(char, [(98.0, 112.6, 120.0, 113.4)])  # 88 % down: an underline
    assert not is_struck(char, [(104.0, 107.4, 120.0, 108.6)])  # x-centre 103 not under it


def test_strikes_are_told_from_underlines_and_figure_lines():
    span = _raw_span("Night Speed Limit Plaque")  # x 100-244, y 100-115
    drawings = [
        _line_drawing(100.0, 244.0, 107.8),  # strike
        _line_drawing(100.0, 244.0, 113.2, width=0.75),  # underline
        _line_drawing(60.0, 560.0, 107.8, width=0.9),  # figure line crossing the text
        _line_drawing(100.0, 244.0, 107.8, color=(1.0, 1.0, 1.0)),  # white
        _line_drawing(100.0, 244.0, 107.8, width=43.0),  # a Part banner
    ]
    found = [tuple(round(v, 2) for v in r) for r in _strikes(drawings, _blocks(span))]
    assert found == [(100.0, 107.23, 244.0, 108.37)]


def test_a_blue_line_can_strike():
    span = _raw_span("word")
    blue = (0.0, 0.36, 0.672)  # #005CAB
    assert len(_strikes([_line_drawing(100.0, 124.0, 107.8, color=blue)], _blocks(span))) == 1


def test_spans_split_where_a_strike_starts_and_ends():
    raw = _raw_span("(a) Hybrid Beacon\u2014DELETED")
    # "Hybrid Beacon" is characters 4-16: x 124-202.
    pieces = _spans(raw, [(124.0, 107.2, 202.0, 108.4)])
    assert [(p.text, p.struck) for p in pieces] == [
        ("(a) ", False),
        ("Hybrid Beacon", True),
        ("\u2014DELETED", False),
    ]
    assert "".join(p.text for p in pieces) == "(a) Hybrid Beacon\u2014DELETED"
    assert pieces[0].bbox[0] == raw["bbox"][0] and pieces[-1].bbox[2] == raw["bbox"][2]
    assert pieces[1].bbox[0] == 124.0 and pieces[1].bbox[2] == 202.0
    whole = _spans(raw, [])
    assert len(whole) == 1 and not whole[0].struck and whole[0].bbox == raw["bbox"]


def test_line_live_text_leaves_out_struck_spans():
    def span(text, struck):
        return Span(text, (0, 0, 1, 1), "TimesNewRoman", 11.0, True, False, 0, struck)

    line = Line(
        [
            span("Section 2B.23 ", False),
            span("Night Speed Limit Plaque", True),
            span(" DELETED", False),
        ],
        (0, 0, 1, 1),
        "Section 2B.23 Night Speed Limit Plaque DELETED",
    )
    assert line.live_text == "Section 2B.23  DELETED"
    assert line.text == "Section 2B.23 Night Speed Limit Plaque DELETED"


# Pages (need the manual)


@pytest.mark.needs_manual
def test_printed_page_label(manual_pdf):
    page = load_page(manual_pdf, STOP_SIGN)
    assert page.index == STOP_SIGN
    assert page.label == "87"
    assert (page.width, page.height) == (612, 792)


@pytest.mark.needs_manual
def test_running_header_and_footer_are_moved_aside(manual_pdf):
    page = load_page(manual_pdf, STOP_SIGN)
    furniture = {"TMUTCD 2025", "Page 87", "November 2025"}
    kept = _texts(page.lines)
    assert not furniture & set(kept)
    assert not any(text.startswith("Sect. 2B.04") for text in kept)
    removed = _texts(page.removed)
    assert furniture <= set(removed)
    assert "Sect. 2B.04 to 2B.05" in removed


@pytest.mark.needs_manual
def test_lines_are_in_reading_order_without_blanks(manual_pdf):
    page = load_page(manual_pdf, STOP_SIGN)
    assert page.lines[0].text.startswith("Section 2B.04 STOP Sign")
    assert all(line.text.strip() for line in page.lines + page.removed)
    centres = [(line.bbox[1] + line.bbox[3]) / 2 for line in page.lines]
    assert all(b > a - 3 for a, b in zip(centres, centres[1:], strict=False))
    for line in page.lines:
        assert line.text == "".join(span.text for span in line.spans)


@pytest.mark.needs_manual
@pytest.mark.parametrize("index", REVISED)
def test_revised_page_furniture_is_moved_aside(manual_pdf, index):
    page = load_page(manual_pdf, index)
    assert not any("November 2026" in line.text for line in page.lines)
    assert not any("Revision 1" in line.text for line in page.lines)
    removed = _texts(page.removed)
    assert "TMUTCD 2025 Revision 1" in removed
    assert "November 2026" in removed
    assert "Rev. 1" in removed  # the margin label beside a revision bar


@pytest.mark.needs_manual
def test_band_text_that_is_not_furniture_is_kept(manual_pdf):
    # A figure title inside the header band and a figure footnote inside the footer band.
    assert "Figure 1B-1. Process for Requesting and" in _texts(load_page(manual_pdf, 50).lines)
    assert "FHWA-accepted research." in _texts(load_page(manual_pdf, 88).lines)


@pytest.mark.needs_manual
def test_appendix_printout_furniture_is_moved_aside(manual_pdf):
    page = load_page(manual_pdf, 1301)
    removed = _texts(page.removed)
    assert "https://mutcd.fhwa.dot.gov/htm/11th/errors.htm" in removed
    assert "13/15" in removed
    assert _texts(page.lines)[0].startswith("Delineation should be added")


@pytest.mark.needs_manual
def test_standard_text_is_bold(manual_pdf):
    page = load_page(manual_pdf, STOP_SIGN)
    spans = [span for line in page.lines for span in line.spans]
    target = "Secondary legends shall not be used on STOP sign faces."
    assert any(span.text.strip() == target and span.bold and not span.italic for span in spans)


@pytest.mark.needs_manual
def test_guidance_text_is_italic(manual_pdf):
    page = load_page(manual_pdf, STOP_SIGN)
    texts = _texts(page.lines)
    guidance = texts.index("Guidance:")
    paragraph = page.lines[guidance + 1]
    assert paragraph.text.startswith("07")
    body = [span for span in paragraph.spans if not span.text.strip().isdigit()]
    assert body and all(span.italic and not span.bold for span in body)
    assert body[0].text.startswith("The TRAFFIC FROM LEFT (RIGHT) DOES NOT STOP")


@pytest.mark.needs_manual
@pytest.mark.parametrize("index", REVISED)
def test_revision_bars_lie_in_the_margin(manual_pdf, index):
    page = load_page(manual_pdf, index)
    rects = revision_bar_rects(manual_pdf[index])
    assert page.revision_bars
    assert page.revision_bars == [(y0, y1) for _, y0, _, y1 in rects]
    left = min(line.bbox[0] for line in page.lines)
    right = max(line.bbox[2] for line in page.lines)
    for x0, y0, x1, y1 in rects:
        assert x1 < left or x0 > right
        assert y1 > y0


@pytest.mark.needs_manual
@pytest.mark.parametrize("index", [STOP_SIGN, 833])
def test_texas_bars_and_figure_edges_are_not_revision_bars(manual_pdf, index):
    # Index 128 has wide Texas-content bars; index 833 has signal-head boxes in the margin.
    assert load_page(manual_pdf, index).revision_bars == []


SPEED_PLAQUES = 140  # PDF page 141: Sections 2B.22 and 2B.23 struck, 2B.24 underlined
DEFINITIONS = 57  # PDF page 58: "(a) Emergency-Vehicle Hybrid Beacon—DELETED" struck


def _line_starting(page, prefix):
    return next(line for line in page.lines if normalize_text(line.text).startswith(prefix))


@pytest.mark.needs_manual
def test_deleted_section_headings_are_struck(manual_pdf):
    page = load_page(manual_pdf, SPEED_PLAQUES)
    for section_id, title in [
        ("2B.22", "Vehicle Speed Limit Plaques (R2-2P Series)"),
        ("2B.23", "Night Speed Limit Plaque (R2-3P)"),
    ]:
        line = _line_starting(page, f"Section {section_id} ")
        struck = [s.text for s in line.spans if s.struck]
        assert struck == [title]
        assert line.live_text.split() == ["Section", section_id, "DELETED"]
        assert title in line.text


@pytest.mark.needs_manual
def test_underlined_title_is_not_struck(manual_pdf):
    page = load_page(manual_pdf, SPEED_PLAQUES)
    first = _line_starting(page, "Section 2B.24 ")
    wrapped = _line_starting(page, "Speed Limits Sign (R2-4a)")
    for line in (first, wrapped):
        assert not any(s.struck for s in line.spans)
        assert line.live_text == line.text
    # The page has underlines (below the 2B.22-2B.25 titles) as well as the three strikes.
    assert len(page.strikes) == 3
    assert page.strikes == strike_rects(manual_pdf[SPEED_PLAQUES])


@pytest.mark.needs_manual
def test_struck_definition(manual_pdf):
    line = _line_starting(load_page(manual_pdf, DEFINITIONS), "(a) Emergency-Vehicle")
    assert [s.text for s in line.spans if s.struck] == ["Emergency-Vehicle Hybrid Beacon"]
    assert line.live_text == "(a) \u2014DELETED"


@pytest.mark.needs_manual
def test_pages_without_strikes_have_no_struck_spans(manual_pdf):
    page = load_page(manual_pdf, STOP_SIGN)
    assert page.strikes == []
    assert not any(s.struck for line in page.lines for s in line.spans)
