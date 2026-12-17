"""Sentence splitting for joined paragraph text.

Pure text functions, no PyMuPDF: the input is a paragraph's joined text with
single spaces between words, and the output sentences are exact substrings
whose single-space join is the input again.
"""

import re

# Words whose terminal period never ends a sentence, keyed by lowercased form
# without the final period ("Sect." -> "sect", "e.g." -> "e.g").
ABBREVIATIONS = frozenset(
    {
        "sec",
        "sect",
        "fig",
        "no",
        "nos",
        "approx",
        "e.g",
        "i.e",
        "u.s",
        "vs",
        "mr",
        "mrs",
        "ms",
        "st",
    }
)

_SENTENCE_END = ".!?"
_CLOSING = "\"'”)]]"
_OPENING = "\"'“("
# A list item beginning a candidate sentence: "A. " / "1. " / "a. "
# (no ^: Pattern.match(text, pos) anchors at pos, and ^ would only match 0)
_ITEM = re.compile(r"[A-Za-z0-9]{1,2}\. ")


def _is_marker_period(text: str, i: int) -> bool:
    """True when the period at ``i`` ends a list marker token ("A." / "1.").

    The token is 1-2 alphanumerics preceded by neither an alphanumeric nor a
    hyphen; the hyphen check keeps sign and figure references ("2B-1.") and
    multi-digit numbers ("1923.") out of the marker class.
    """
    j = i - 1
    length = 0
    while j >= 0 and text[j].isalnum() and length < 2:
        length += 1
        j -= 1
    return length in (1, 2) and (j < 0 or not (text[j].isalnum() or text[j] == "-"))


def _abbreviation_word(text: str, i: int) -> str:
    """The word ending at the period at ``i``: a run of alphanumerics and periods."""
    j = i
    while j > 0 and (text[j - 1].isalnum() or text[j - 1] == "."):
        j -= 1
    return text[j:i].lower()


def _is_sentence_end(text: str, i: int) -> bool:
    """True when the punctuation at ``i`` ends a sentence (next one starts after)."""
    n = len(text)
    j = i + 1
    while j < n and text[j] in _CLOSING:
        j += 1
    k = j
    while k < n and text[k] == " ":
        k += 1
    if k >= n:
        return True
    c = text[k]
    if not (c.isupper() or c.isdigit() or c in _OPENING):
        return False
    if c in _OPENING and (k + 1 >= n or not (text[k + 1].isupper() or text[k + 1].isdigit())):
        return False
    if text[i + 1].isdigit():
        return False  # decimal or section/figure number ("0.5", "4L.02")
    if _is_marker_period(text, i):
        return False
    return _abbreviation_word(text, i) not in ABBREVIATIONS


def _cut_gaps(text: str, line_starts: frozenset[int]) -> list[int]:
    """Indices of the single spaces that separate sentences."""
    gaps: set[int] = set()
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c in _SENTENCE_END and _is_sentence_end(text, i):
            j = i + 1
            while j < n and text[j] in _CLOSING:
                j += 1
            if j < n and text[j] == " ":
                gaps.add(j)
        elif c == ":" and i + 2 < n and text[i + 1] == " " and _ITEM.match(text, i + 2):
            gaps.add(i + 1)
        i += 1
    for p in line_starts:
        if 0 < p < n and text[p - 1] == " " and _ITEM.match(text, p):
            gaps.add(p - 1)
    return sorted(g for g in gaps if text[g] == " ")


def split_sentences_with_offsets(
    text: str, line_starts: frozenset[int] = frozenset()
) -> list[tuple[str, int, int]]:
    """Split joined paragraph text into sentences with their spans.

    Returns ``(sentence, start, end)`` triples whose single-space join is the
    input. ``line_starts`` holds the offsets where a PDF line began; a list
    marker ("A." "1.") at such a position starts a new sentence even when the
    preceding text ends in a colon.
    """
    gaps = _cut_gaps(text, line_starts)
    out: list[tuple[str, int, int]] = []
    start = 0
    for g in gaps:
        out.append((text[start:g], start, g))
        start = g + 1
    if start < len(text):
        out.append((text[start:], start, len(text)))
    return out


def split_sentences(text: str) -> list[str]:
    """Split joined paragraph text into sentences (single-space join == text)."""
    return [s for s, _a, _b in split_sentences_with_offsets(text)]
