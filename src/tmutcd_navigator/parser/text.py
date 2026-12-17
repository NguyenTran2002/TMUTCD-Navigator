"""Text normalizations shared by the parser: pure strings, no PyMuPDF."""

import re

# Every normalization normalize_text applies, in order: (name, pattern, replacement).
# The broken-ffi rule must run first so "Traﬃ  c" becomes "Traffic", not "ffi  c".
NORMALIZATIONS: list[tuple[str, str, str]] = [
    ("broken ffi ligature with trailing spaces", "ﬃ\\s+([a-z])", "ffi\\1"),
    ("ff ligature", "ﬀ", "ff"),
    ("fi ligature", "ﬁ", "fi"),
    ("fl ligature", "ﬂ", "fl"),
    ("ffi ligature", "ﬃ", "ffi"),
    ("ffli ligature", "ﬄ", "ffli"),
    ("soft hyphen", "\u00ad", ""),
    ("non-breaking space", "\u00a0", " "),
    ("backspace control character", "\u0008", ""),
]


def normalize_text(s: str) -> str:
    """Apply every rule in NORMALIZATIONS, in order."""
    for _name, pattern, replacement in NORMALIZATIONS:
        s = re.sub(pattern, replacement, s)
    return s
