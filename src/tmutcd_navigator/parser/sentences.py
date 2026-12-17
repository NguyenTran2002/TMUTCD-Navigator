"""Sentence splitting and reference finding: pure text functions.

A paragraph's text has single spaces only, so every sentence boundary is one space: the sentences
joined with single spaces give the text back exactly.
"""

import re
from collections.abc import Iterable

# Words that end with a period without ending the sentence, compared lowercase without the period.
ABBREVIATIONS = frozenset(
    {
        "sect",
        "sects",
        "sec",
        "no",
        "nos",
        "fig",
        "figs",
        "vol",
        "rev",
        "par",
        "para",
        "ch",
        "subch",
        "art",
        "approx",
        "vs",
        "inc",
        "co",
        "corp",
        "ltd",
        "jr",
        "sr",
        "dr",
        "mr",
        "mrs",
        "ms",
        "st",
        "ave",
        "blvd",
        "hwy",
        "rd",
        "mt",
        "ft",
        "dept",
        "govt",
        "al",
        "tex",
        "transp",
        "admin",
        "stat",
        "pub",
        "v",
    }
)

# Dotted initials ending the final word: "U.S.", "e.g.", "i.e.", "C.F.R.", "a.m.", also after an
# attached prefix with no space ("OPM—U.S.").
_DOTTED_END = re.compile(r"(?:[A-Za-z]\.){2,}$")
# A list marker on its own: "A.", "a.", "1.", "13A.", "ii.", "(c)", "1)".
_MARKER = re.compile(r"[(\[]?(?:[A-Za-z]|\d{1,3}[A-Za-z]?|[ivxlc]{1,5})[.)\]]")
_CLOSERS = "\"'\u201d\u2019)]"
_OPENERS = "\"'\u201c\u2018(["
_ENDERS = ".?!"


def _paired_parentheses(text: str) -> list[tuple[int, int]]:
    """(open, close) offsets of every matched pair of parentheses; unmatched ones are ignored."""
    pairs: list[tuple[int, int]] = []
    stack: list[int] = []
    for i, ch in enumerate(text):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            pairs.append((stack.pop(), i))
    return pairs


def _ends_sentence(text: str, start: int, end: int) -> bool:
    """Whether text[start:end] (one sentence so far) ends at a sentence-final mark."""
    stripped = text[start:end].rstrip(_CLOSERS)
    if not stripped or stripped[-1] not in _ENDERS:
        return False
    if stripped[-1] != ".":
        return True
    token_start = stripped.rfind(" ") + 1
    token = stripped[token_start:].lstrip(_OPENERS)
    if _DOTTED_END.search(token) or token[:-1].lower() in ABBREVIATIONS:
        return False
    if not _MARKER.fullmatch(token):
        return True
    # A list marker ("A.", "1.") opens a sentence or follows a colon, semicolon, comma or "and";
    # after any other word ("Part 6.", "Appendix A.") the letter or number ends the sentence.
    previous = stripped[:token_start].rstrip().rsplit(" ", 1)[-1]
    return not (token_start == 0 or previous[-1:] in ":;," or previous in ("and", "or"))


def _starts_sentence(text: str, i: int) -> bool:
    """Whether text[i:] starts with a capital, after any opening quotes or brackets."""
    while i < len(text) and text[i] in _OPENERS:
        i += 1
    return i < len(text) and text[i].isupper()


def sentence_bounds(text: str, breaks: Iterable[int] = ()) -> list[tuple[int, int]]:
    """(start, end) offsets of the sentences of `text`.

    A sentence ends at ".", "?" or "!" (closing quotes and brackets may follow) before a space and
    a capital, except after an abbreviation, dotted initials or a list marker that opens the
    sentence, and never inside a matched pair of parentheses. `breaks` are offsets where a new
    sentence must start (inner list items found by their position on the page); each must follow
    a space.
    """
    if not text:
        return []
    forced = {b for b in breaks if 0 < b < len(text) and text[b - 1] == " "}
    pairs = _paired_parentheses(text)
    bounds: list[tuple[int, int]] = []
    start = 0
    for m in re.finditer(" ", text):
        i = m.start()
        nxt = i + 1
        if nxt in forced:
            split = True
        else:
            split = (
                _ends_sentence(text, start, i)
                and _starts_sentence(text, nxt)
                and not any(o < i < c for o, c in pairs)
            )
        if split and i > start:
            bounds.append((start, i))
            start = nxt
    bounds.append((start, len(text)))
    return bounds


def split_sentences(text: str, breaks: Iterable[int] = ()) -> list[str]:
    """The sentences of `text`; joined with single spaces they give `text` back."""
    return [text[a:b] for a, b in sentence_bounds(text, breaks)]


# References: "Figure 2B-1", "Table 2B-1", "Section 2B.05", and lists after a plural
# ("Sections 2B.05 and 2B.06", "Figures 6P-1 through 6P-3").
_FIG_NUM = r"\d[A-Z]-\d+[A-Z]?(?![\w-])"
_SEC_NUM = r"\d[A-Z]\.\d{2}(?:[A-Z](?![a-z]))?(?![\d])"
_JOINER = r"(?:,\s*(?:and\s+|or\s+)?|\s+(?:and|or|through|to)\s+)"
_REF = re.compile(
    rf"\b(?P<kind>Figure|Table|Section)(?P<plural>s?)\s+"
    rf"(?P<list>(?:{_FIG_NUM}|{_SEC_NUM})(?:{_JOINER}(?:{_FIG_NUM}|{_SEC_NUM}))*)"
)
_REF_ITEM = re.compile(rf"{_SEC_NUM}|{_FIG_NUM}")


def find_refs(text: str) -> list[str]:
    """Ids of the figures, tables and Sections named in `text`, de-duplicated in order."""
    refs: list[str] = []
    for m in _REF.finditer(text):
        kind = m["kind"]
        items = _REF_ITEM.findall(m["list"]) if m["plural"] else [_REF_ITEM.match(m["list"])[0]]
        for item in items:
            is_section = "." in item
            if is_section != (kind == "Section"):
                continue
            ref = f"{kind.lower()}-{item}"
            if ref not in refs:
                refs.append(ref)
    return refs
