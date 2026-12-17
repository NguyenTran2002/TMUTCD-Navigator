"""Sentence splitting over joined paragraph text (pure, no PDF)."""

from tmutcd_navigator.parser.sentences import split_sentences


def _check(text: str, expected: list[str]) -> None:
    parts = split_sentences(text)
    assert parts == expected
    assert " ".join(parts) == text


def test_abbreviation_period_does_not_end_sentence():
    _check(
        "See Sect. 3B.22 for details. The sign shall be used.",
        ["See Sect. 3B.22 for details.", "The sign shall be used."],
    )


def test_us_route():
    _check(
        "The sign applies on U.S. Route 60 in Texas. It must be used.",
        ["The sign applies on U.S. Route 60 in Texas.", "It must be used."],
    )


def test_decimal():
    _check(
        "A distance of 0.5 mile is required. The sign follows.",
        ["A distance of 0.5 mile is required.", "The sign follows."],
    )


def test_e_g_comma():
    _check(
        "Use of a device, e.g., a beacon, is allowed. The device may flash.",
        ["Use of a device, e.g., a beacon, is allowed.", "The device may flash."],
    )


def test_quotes_after_the_period():
    _check(
        'The message says, "Warning lights are flashing." The device must repeat it.',
        ['The message says, "Warning lights are flashing."', "The device must repeat it."],
    )


def test_list_after_a_colon():
    _check(
        "The following conditions apply: A. First condition. B. Second condition.",
        ["The following conditions apply:", "A. First condition.", "B. Second condition."],
    )


def test_list_marker_is_not_a_sentence_end():
    _check(
        "A. The sign shall be used. B. The sign shall not be used.",
        ["A. The sign shall be used.", "B. The sign shall not be used."],
    )


def test_nested_list_items():
    _check(
        "The criteria apply: 1. First case. 2. Second case. C. Next letter item.",
        [
            "The criteria apply:",
            "1. First case.",
            "2. Second case.",
            "C. Next letter item.",
        ],
    )


def test_section_reference_in_parentheses_stays_together():
    _check(
        "The sign shall be installed (see Section 4J.02) at the crosswalk.",
        ["The sign shall be installed (see Section 4J.02) at the crosswalk."],
    )


def test_figure_reference_can_end_a_sentence():
    _check(
        "The sign is shown in Figure 2B-1. The plaque is white.",
        ["The sign is shown in Figure 2B-1.", "The plaque is white."],
    )


def test_period_before_lowercase_does_not_split():
    _check(
        "The sign shall be used. the sign is visible from the road.",
        ["The sign shall be used. the sign is visible from the road."],
    )


def test_sentence_ending_at_end_of_text():
    _check("End of paragraph.", ["End of paragraph."])


def test_no_split_inside_hyphenated_sign_code():
    _check(
        "Use the W11-2 sign. The W11-15 sign applies on trails.",
        ["Use the W11-2 sign.", "The W11-15 sign applies on trails."],
    )
