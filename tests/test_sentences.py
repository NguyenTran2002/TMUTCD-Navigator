import pytest

from tmutcd_navigator.parser.sentences import find_refs, sentence_bounds, split_sentences


def _check(text: str, expected: list[str], breaks=()) -> None:
    got = split_sentences(text, breaks)
    assert got == expected
    assert " ".join(got) == text


def test_splits_at_a_period_before_a_capital():
    _check(
        "The STOP sign shall be used. The ALL-WAY plaque shall be mounted below it.",
        ["The STOP sign shall be used.", "The ALL-WAY plaque shall be mounted below it."],
    )


def test_question_and_exclamation_marks_end_sentences():
    _check("Is it? Yes! Then go.", ["Is it?", "Yes!", "Then go."])


def test_no_split_before_a_lowercase_word_or_a_digit():
    _check("It is 2 ft. high and 3 ft. wide.", ["It is 2 ft. high and 3 ft. wide."])
    _check(
        "See Section 2B.04. 5 feet is the minimum.", ["See Section 2B.04. 5 feet is the minimum."]
    )


@pytest.mark.parametrize(
    "text",
    [
        "Sect. 2B.04 applies.",
        "See Fig. A of the report.",
        "Report No. FHWA-SA-20 applies.",
        "Signs, e.g., STOP signs, apply.",
        "Signs, i.e. STOP signs, apply.",
        "The Texas Transportation Code Ch. 545, Subch. H applies.",
        "See State v. King for the ruling.",
    ],
)
def test_abbreviations_do_not_end_a_sentence(text):
    _check(text, [text])


def test_us_route_is_not_a_sentence_end():
    _check(
        "A U.S. Route sign shall be used. It is white.",
        ["A U.S. Route sign shall be used.", "It is white."],
    )


def test_us_is_an_abbreviation_even_before_a_capital():
    _check(
        "The rules are from the U.S. Department of Justice. They apply to beacons.",
        ["The rules are from the U.S. Department of Justice.", "They apply to beacons."],
    )


def test_dotted_initials_after_an_attached_prefix_do_not_end_a_sentence():
    _check(
        "OPM—U.S. Office of Personnel Management applies. It reviews the signs.",
        ["OPM—U.S. Office of Personnel Management applies.", "It reviews the signs."],
    )


def test_section_number_at_the_end_of_a_sentence():
    _check(
        "The design is described in Section 2B.04. Other signs are covered elsewhere.",
        ["The design is described in Section 2B.04.", "Other signs are covered elsewhere."],
    )


def test_decimals_are_not_sentence_ends():
    _check("Place it 0.5 mile ahead. Then repeat.", ["Place it 0.5 mile ahead.", "Then repeat."])


def test_eg_followed_by_a_lowercase_word():
    _check("Use a plaque, e.g., a distance plaque.", ["Use a plaque, e.g., a distance plaque."])


def test_closing_quotes_after_the_period():
    _check(
        "The message says, “Warning lights are flashing.” The audible message is spoken.",
        [
            "The message says, “Warning lights are flashing.”",
            "The audible message is spoken.",
        ],
    )


def test_opening_quote_before_the_capital():
    _check('It is final. "Stop" means stop.', ["It is final.", '"Stop" means stop.'])


def test_a_period_inside_parentheses_does_not_end_the_sentence():
    text = "Beacons may be used (see Section 4J.02. Also Section 4J.03) at crossings."
    _check(text, [text])
    _check(
        "Beacons may be used (see Section 4J.02) at crossings. They flash.",
        ["Beacons may be used (see Section 4J.02) at crossings.", "They flash."],
    )


def test_period_after_closing_parenthesis_ends_the_sentence():
    _check(
        "Beacons may be used (see Section 4J.02). They flash.",
        ["Beacons may be used (see Section 4J.02).", "They flash."],
    )


def test_an_unclosed_parenthesis_does_not_block_splitting():
    _check("Item (a is open. Next one.", ["Item (a is open.", "Next one."])


def test_list_after_a_colon_splits_at_the_given_breaks():
    text = "The following apply: A. Sight distance is adequate. B. The lane is single."
    breaks = [text.index("A."), text.index("B.")]
    _check(
        text,
        ["The following apply:", "A. Sight distance is adequate.", "B. The lane is single."],
        breaks,
    )


def test_list_items_ending_in_semicolons_split_only_at_breaks():
    text = "Factors include: 1. Volume; 2. Speed; and 3. Crashes."
    breaks = [text.index("1."), text.index("2."), text.index("3.")]
    _check(text, ["Factors include:", "1. Volume;", "2. Speed; and", "3. Crashes."], breaks)
    _check(text, [text])  # without breaks, nothing ends a sentence


def test_a_list_marker_opening_a_sentence_is_not_a_sentence_end():
    text = "Use these: A. The first. B. The second."
    breaks = [text.index("A."), text.index("B.")]
    assert split_sentences(text, breaks) == ["Use these:", "A. The first.", "B. The second."]
    # Lowercase and numbered markers too.
    text = "Use these: a. The first. 13. The second."
    breaks = [text.index("a."), text.index("13.")]
    assert split_sentences(text, breaks) == ["Use these:", "a. The first.", "13. The second."]


def test_a_letter_or_number_after_a_word_can_end_a_sentence():
    _check(
        "Refer to Appendix A. The table follows.", ["Refer to Appendix A.", "The table follows."]
    )
    _check(
        "It is covered in Part 6. The rest follows.",
        ["It is covered in Part 6.", "The rest follows."],
    )


def test_breaks_that_do_not_follow_a_space_are_ignored():
    assert split_sentences("One. Two.", [0, 2, 99]) == ["One.", "Two."]


def test_bounds_cover_the_text():
    text = "One. Two. Three."
    assert sentence_bounds(text) == [(0, 4), (5, 9), (10, 16)]
    assert sentence_bounds("") == []


# References


def test_refs_find_figures_tables_and_sections_in_order():
    text = (
        "Use the sign (see Figure 2B-1 and Table 2B-1). Section 2B.05 applies, and so does "
        "Section 2B.43A. See Figure 2B-1 again."
    )
    assert find_refs(text) == ["figure-2B-1", "table-2B-1", "section-2B.05", "section-2B.43A"]


def test_refs_expand_plural_lists():
    text = "See Sections 2B.05 and 2B.06, Figures 2E-43 through 2E-45, and Tables 6H-1, 6H-2."
    assert find_refs(text) == [
        "section-2B.05",
        "section-2B.06",
        "figure-2E-43",
        "figure-2E-45",
        "table-6H-1",
        "table-6H-2",
    ]


def test_refs_keep_letter_suffixes_and_ignore_other_text():
    assert find_refs("Figure 2B-17A. (TX) shows it; see Section 2B.04.") == [
        "figure-2B-17A",
        "section-2B.04",
    ]
    assert find_refs("Chapter 2B and Paragraph 3 and sign W11-15") == []
