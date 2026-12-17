from collections import Counter
from dataclasses import dataclass

import pytest

from tmutcd_navigator.parser.accounting import PageLines, Piece
from tmutcd_navigator.parser.units import Flags, Region, Sentence, Unit
from tmutcd_navigator.parser.verify import (
    ACCOUNTING,
    BBOXES,
    LOSSLESS,
    PAGE_MODEL,
    SUBSTRING,
    UNIQUE_IDS,
    chars,
    check_accounting,
    check_bboxes,
    check_lossless,
    check_page_model,
    check_page_order,
    check_substrings,
    check_unique_ids,
    compare_texts,
    empty_sections,
    number_gaps,
    split_pdftotext,
    unextracted,
)

BOX = (60.0, 100.0, 500.0, 112.0)


def unit(
    uid="section-2B.04-paragraph-1",
    text="The STOP sign shall be used.",
    pages=(129,),
    number=1,
    section="2B.04",
    struck=(),
    spans=None,
    sentences=None,
) -> Unit:
    spans = [Region(p, BOX) for p in pages] if spans is None else spans
    if sentences is None:
        sentences = [Sentence(1, text, list(spans), Flags(), list(struck))]
    return Unit(
        id=uid,
        kind="paragraph",
        part=2,
        chapter=section[:2],
        section=section,
        section_title="STOP Sign",
        number=number,
        ptype="Standard",
        text=text,
        sentences=sentences,
        rows=None,
        labels=None,
        caption=None,
        pdf_pages=list(pages),
        page_labels=[str(p - 42) for p in pages],
        spans=spans,
        flags=Flags(),
        refs=[],
        struck=list(struck),
    )


def page(n, pieces, lines=None, removed=("TMUTCD 2025",)) -> PageLines:
    """A page whose lines are its pieces' text, unless given."""
    body = [p.text for p in pieces if p.role != "furniture"] if lines is None else lines
    acc = PageLines(n, str(n - 42), 612.0, 792.0, list(body), list(removed))
    acc.pieces = [Piece("furniture", t, t, BOX) for t in removed] + list(pieces)
    return acc


def para(text, uid="section-2B.04-paragraph-1", live=None) -> Piece:
    return Piece("paragraph", text, text if live is None else live, BOX, uid)


def test_chars_ignores_whitespace_and_applies_normalization():
    assert chars(" a b\ta\n") == Counter({"a": 2, "b": 1})
    assert chars("ﬁx", lambda s: s.replace("ﬁ", "fi")) == Counter("fix")


def test_page_model_reports_a_character_missing_from_the_lines_with_its_page():
    acc = page(129, [para("The STOP sign shall be used.")])
    assert check_page_model(acc, "TMUTCD 2025\nThe STOP sign shall be used.") == []

    findings = check_page_model(acc, "TMUTCD 2025\nThe STOP sign shall be used!.")
    assert [(f.check, f.page) for f in findings] == [(PAGE_MODEL, 129)]
    assert "missing 1: '!'" in findings[0].detail


def test_accounting_reports_a_line_no_piece_holds():
    pieces = [Piece("number", "01", "01", BOX, "u"), para("The STOP sign", "u")]
    acc = page(129, pieces, lines=["01 The STOP sign", "R1-1"])
    findings = check_accounting(acc)
    assert [(f.check, f.page) for f in findings] == [(ACCOUNTING, 129)]
    assert "missing 4" in findings[0].detail and "'1' x2" in findings[0].detail

    acc.pieces.append(Piece("unassigned", "R1-1", "R1-1", BOX))
    assert check_accounting(acc) == []


def test_lossless_reports_a_missing_character_with_unit_and_page():
    pages = [page(129, [para("The STOP sign shall be used.")])]
    assert check_lossless([unit()], pages) == []

    findings = check_lossless([unit(text="The STOP sign shall be used")], pages)
    assert [(f.check, f.page, f.subject) for f in findings] == [
        (LOSSLESS, 129, "section-2B.04-paragraph-1")
    ]
    assert "missing 1: '.'" in findings[0].detail


def test_lossless_reports_duplicated_text_and_counts_struck_fragments():
    pages = [page(129, [para("Use it."), para("Then stop.")])]
    doubled = unit(text="Use it. Use it. Then stop.")
    (finding,) = check_lossless([doubled], pages)
    assert "extra 6" in finding.detail

    struck_pages = [page(58, [para("Keep this. Drop this.", live="Keep this. ")])]
    kept = unit(text="Keep this.", pages=(58,), struck=["Drop this."])
    assert check_lossless([kept], struck_pages) == []
    assert check_substrings([kept], struck_pages) == []


def test_lossless_spans_pages_and_reports_a_unit_with_no_lines():
    pages = [page(129, [para("The STOP")]), page(130, [para("sign.")])]
    assert check_lossless([unit(text="The STOP sign.", pages=(129, 130))], pages) == []
    (finding,) = check_lossless([unit(uid="other")], pages)
    assert finding.subject == "other" and finding.detail == "claimed no lines"


def test_substring_check_finds_text_out_of_order():
    pages = [page(129, [para("The STOP sign"), para("shall be used.")])]
    assert check_substrings([unit()], pages) == []
    swapped = unit(text="shall be used. The STOP sign")
    (finding,) = check_substrings([swapped], pages)
    assert finding.check == SUBSTRING and finding.page == 129
    assert "matches 12 of 23" in finding.detail


def test_page_order_is_checked_per_sentence_when_text_is_struck():
    texts = {58: "Keep this. Drop this. And this."}
    s1 = Sentence(1, "Keep this.", [], Flags(), [])
    s2 = Sentence(2, "And this.", [], Flags(), ["Drop this."])
    struck = unit(text="Keep this. And this.", pages=(58,), struck=["Drop this."])
    struck.sentences = [s1, s2]
    assert check_page_order([struck], texts) == []
    assert len(check_page_order([unit(text="Keep this. And this.", pages=(58,))], texts)) == 1


def test_duplicate_ids_and_bad_sentence_numbers_are_reported():
    a, b = unit(), unit(text="Another.")
    findings = check_unique_ids([a, b])
    assert [(f.check, f.subject) for f in findings] == [(UNIQUE_IDS, a.id)]
    assert "used by 2 units" in findings[0].detail

    c = unit(uid="section-2B.04-paragraph-2", number=2)
    c.sentences.append(Sentence(3, "x", [], Flags()))
    assert [f.detail for f in check_unique_ids([c])] == ["sentence numbers [1, 3]"]


def test_out_of_page_boxes_are_reported():
    sizes = {129: (612.0, 792.0), 130: (612.0, 792.0)}
    assert check_bboxes([unit()], sizes) == []

    off = unit(spans=[Region(129, (60.0, 780.0, 500.0, 800.0))])
    findings = check_bboxes([off], sizes)
    assert {(f.check, f.page) for f in findings} == {(BBOXES, 129)}
    assert "outside the 612 x 792 page" in findings[0].detail

    elsewhere = unit(spans=[Region(130, BOX)])
    assert "not one of the unit's pages" in check_bboxes([elsewhere], sizes)[0].detail
    edge = unit(spans=[Region(129, (54.0, -0.3, 612.4, 12.0))])
    assert check_bboxes([edge], sizes) == []


@dataclass
class _Section:
    id: str
    title: str
    deleted: bool = False


def test_empty_sections_are_listed_and_deleted_ones_marked():
    sections = [
        _Section("2B.04", "STOP Sign"),
        _Section("2B.22", "Vehicle Speed Limit Plaques DELETED"),
        _Section("2B.23", "Night Speed Limit Plaque", deleted=True),
        _Section("2B.70", "Figures only"),
    ]
    empty = empty_sections(sections, [unit()])
    assert [(e.id, e.deleted) for e in empty] == [
        ("2B.22", True),
        ("2B.23", True),
        ("2B.70", False),
    ]


def test_number_gaps_are_listed():
    units = [unit(uid=f"section-4L.01-paragraph-{n}", number=n, section="4L.01") for n in (1, 3, 4)]
    units += [unit(uid=f"section-2B.04-paragraph-{n}", number=n) for n in (1, 2)]
    units += [unit(uid=f"section-2B.05-paragraph-{n}", number=n, section="2B.05") for n in (2, 1)]
    gaps = number_gaps(units)
    assert [(g.section, g.missing, g.out_of_order) for g in gaps] == [
        ("4L.01", [2], False),
        ("2B.05", [], True),
    ]


def test_unextracted_counts_characters_by_role():
    acc = page(
        125,
        [
            Piece("unassigned", "R1-1  R1-2", "R1-1  R1-2", BOX),
            Piece("break", "Figure 2B-1.", "Figure 2B-1.", BOX),
            para("Text."),
        ],
    )
    assert unextracted(acc) == {"unassigned": 8, "break": 11, "skipped": 0}


def test_split_pdftotext_needs_one_form_feed_per_page():
    assert split_pdftotext("a\fb\f", 2) == ["a", "b"]
    with pytest.raises(ValueError):
        split_pdftotext("a\fb\f", 3)


def test_compare_texts_sets_aside_explained_differences():
    ours, theirs = Counter("abc-d-"), Counter("abcxyz")
    plain = compare_texts(7, ours, theirs)
    assert plain.beyond_tolerance
    assert plain.only_pymupdf == Counter("d--") and plain.only_poppler == Counter("xyz")

    result = compare_texts(
        7,
        ours,
        theirs,
        pymupdf_extra=[("hyphen", Counter({"-": 5}))],
        poppler_extra=[("actualtext", Counter("xy")), ("off page", Counter("zz"))],
    )
    assert result.explained == {"hyphen": 2, "actualtext": 2, "off page": 1}
    assert result.only_pymupdf == Counter("d") and not result.only_poppler
    assert result.beyond_tolerance
