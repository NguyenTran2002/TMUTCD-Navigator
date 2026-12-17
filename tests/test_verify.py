"""The lossless-parse checks on synthetic inputs: no PDF involved."""

import subprocess
import sys
from collections import Counter

from tmutcd_navigator.parser import verify


def test_verify_import_does_not_load_pymupdf():
    # The checks are PDF-free, so importing verify must not pull PyMuPDF in.
    # Run in a subprocess so this session's own imports do not count.
    code = "import sys; import tmutcd_navigator.parser.verify; assert 'pymupdf' not in sys.modules"
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def lines(*specs: tuple[str, str]) -> list[verify.UnitLine]:
    """(full, live) pairs as claimed lines."""
    return [verify.UnitLine(full, live) for full, live in specs]


def test_lossless_unit_passes():
    pages_ev = [
        (1, lines(("When it is determined", "When it is determined"))),
        (2, lines(("a STOP sign is required", "a STOP sign is required"))),
    ]
    c = verify.check_unit_text("u1", "When it is determined a STOP sign is required", [], pages_ev)
    assert c.ok
    assert c.first_gap is None and not c.not_substring


def test_missing_character_reported_with_its_page():
    # the printed lines carry an "e" the unit's text lost; the gap is on page 2
    pages_ev = [(1, lines(("When it is", "When it is"))), (2, lines(("required", "required")))]
    c = verify.check_unit_text("u1", "When it is requird", [], pages_ev)
    assert not c.ok
    assert c.only_lines == Counter("e")
    assert c.first_gap == (2, "e", "d")


def test_invented_character_reported():
    # the unit's text carries a character no claimed line has
    c = verify.check_unit_text(
        "u1",
        "When it is requiired",
        [],
        [(1, lines(("When it is required", "When it is required")))],
    )
    assert not c.ok
    assert c.only_text == Counter("i")
    assert c.only_lines == Counter()


def test_struck_text_stays_out_of_the_unit_text():
    pages_ev = [(1, lines(("The old rule and the new rule", "The and the new rule")))]
    c = verify.check_unit_text("u1", "The and the new rule", ["old rule"], pages_ev)
    assert c.ok
    c = verify.check_unit_text("u1", "The and the new rule", ["old rule", "ghost"], pages_ev)
    assert not c.ok
    assert c.only_text == Counter("ghost")
    c = verify.check_unit_text("u1", "The and the new rule", [], pages_ev)
    assert not c.ok
    assert c.only_lines == Counter("oldrule")


def test_interleaved_line_breaks_the_contiguity_check():
    pages_ev = [(1, lines(("a x b", "axb")))]
    c = verify.check_unit_text("u1", "ab", [], pages_ev)
    assert not c.ok
    assert c.only_lines == Counter("x")
    assert c.first_gap == (1, "x", "b")
    assert c.not_substring == [1]


def test_text_not_in_the_page_own_text_is_informational():
    pages_ev = [(1, lines(("hello", "hello")))]
    c = verify.check_unit_text("u1", "hello", [], pages_ev, own_texts={1: "h x e l l o"})
    assert c.ok
    assert c.not_in_own == [1]


def test_page_accounting_reports_a_missing_character():
    pc = verify.check_page_text(7, "2.06", "hello world", ["hello worl"], [])
    assert not pc.ok
    assert pc.only_own == Counter("d")
    assert pc.only_lines == Counter()
    assert verify.check_page_text(7, "2.06", "hello world", ["hello world"], []).ok


def test_normalization_applies_on_both_sides():
    # an ffi ligature on one side, its expansion on the other: the same multiset
    assert verify.check_page_text(1, "1", "Traffic", ["Traﬃc"]).ok
    # a soft hyphen on one side is dropped by the normalization
    assert verify.check_page_text(1, "1", "word", ["word­"]).ok


def test_role_accounting_self_check():
    a, b = verify.check_role_accounting(
        ["one two", "three"], {"paragraph": ["one two"], "number": ["three"]}
    )
    assert not a and not b
    a, b = verify.check_role_accounting(["one two", "three"], {"paragraph": ["one two"]})
    assert a == Counter("three") and not b


def test_bbox_outside_the_page_is_reported():
    assert verify.check_bboxes("u1", [{"page": 5, "bbox": [10, -5, 100, 200]}], {5: (612, 792)})[
        0
    ].startswith("u1: bbox")
    assert (
        verify.check_bboxes("u1", [{"page": 5, "bbox": [10, 5, 100, 200]}], {5: (612, 792)}) == []
    )
    assert verify.check_bboxes("u1", [{"page": 6, "bbox": [10, 5, 100, 200]}], {})
    assert verify.check_bboxes("u1", [], {5: (612, 792)}) == []


def test_duplicate_ids_reported_once_each():
    assert verify.duplicate_ids(["a", "b", "a", "c", "b", "b"]) == ["a", "b"]
    assert verify.duplicate_ids([]) == []
    assert verify.duplicate_ids(["a", "b"]) == []


def test_number_gaps():
    assert verify.number_gaps([1, 3, 4]) == [2]
    assert verify.number_gaps([1, 2, 3]) == []
    assert verify.number_gaps([]) == []


def test_poppler_tolerance():
    assert verify.check_poppler(1, "1", "abcdefghij" * 10, "abcdefghij" * 10) is None
    d = verify.check_poppler(1, "1", "abcdefghij" * 10, "abcdefghij" * 9 + "zzzzzzzzzz")
    assert d is not None and d.diff == 20
    # a small glyph-level difference on a long page is within tolerance
    assert verify.check_poppler(1, "1", "abcdefghij" * 20, "abcdefghij" * 20 + "xy") is None
