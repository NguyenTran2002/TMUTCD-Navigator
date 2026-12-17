"""The table recipes: the settings the extractor reads, and the pure row-key logic."""

import dataclasses

import pytest

pytest.importorskip("pymupdf")

from tmutcd_navigator.parser.table_recipes import (  # noqa: E402
    DEFAULT_RECIPE,
    RECIPES,
    Recipe,
    recipe_for,
)
from tmutcd_navigator.parser.tables import find_key_column, row_keys, sheet_text  # noqa: E402


def test_the_default_recipe_is_plain():
    assert Recipe() == DEFAULT_RECIPE
    assert DEFAULT_RECIPE.strategy == "lines"
    assert DEFAULT_RECIPE.header_rows == 1
    assert DEFAULT_RECIPE.columns is None
    assert DEFAULT_RECIPE.row_key_column is None


def test_a_written_recipe_wins_and_recipes_are_frozen():
    assert recipe_for("2B-1") is RECIPES["2B-1"]
    assert RECIPES["2B-1"].header_rows == 2
    assert recipe_for("9Z-99") is DEFAULT_RECIPE
    with pytest.raises(dataclasses.FrozenInstanceError):
        recipe_for("2B-1").header_rows = 3  # type: ignore[misc]


def test_the_designation_column_is_found():
    rows = [
        ["No Parking on Pavement", "R8-1", "24 x 30"],
        ["Keep Right", "R4-1", "30 x 30"],
        ["No Stopping", "R1-2aP", "36 x 48"],
    ]
    assert find_key_column(rows) == 1


def test_a_column_without_two_full_codes_is_not_the_key():
    # A bare "201bP" is an abbreviated continuation of a code, not a full code itself.
    rows = [["No Parking", "R7-201P, 201aP"], ["Keep Right", "201bP"]]
    assert find_key_column(rows) is None


def test_row_keys_are_single_unique_codes_else_numbers():
    rows = [
        ["a", "R8-1"],
        ["b", "R8-1"],  # a shared designation: neither row may take the code
        ["c", "R4-1"],
        ["d", "R1-2aP, 1-2bP"],  # two codes in one cell: a number
        ["e", "No code"],
    ]
    assert row_keys(rows, 1) == ["1", "2", "R4-1", "4", "5"]


def test_row_keys_need_a_key_column():
    rows = [["No Parking", "24 x 30"]]
    assert row_keys(rows, 0) == ["1"]
    assert row_keys(rows, None) == ["1"]


def test_sheet_text_is_lines_joined_with_pipes():
    header = [["Sign or Plaque", "Code"]]
    rows = [{"key": "R8-1", "cells": ["No Parking on Pavement", "R8-1"]}]
    text = sheet_text(header, rows, ["1. Larger signs may be used"])
    assert text == (
        "Sign or Plaque | Code\nNo Parking on Pavement | R8-1\n1. Larger signs may be used"
    )
