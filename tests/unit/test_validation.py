from __future__ import annotations

from app.core.params import MAX_ID, parse_id_list, parse_int
from app.core.utils import clean_list
from app.models import collection_name_key


def test_name_key_ignores_case_and_spacing():
    assert collection_name_key("Movies") == collection_name_key("movies") == collection_name_key("MOVIES")
    assert collection_name_key("Movies   ") == collection_name_key("  movies") == "movies"
    assert collection_name_key("My   Movies") == collection_name_key("my movies")
    assert collection_name_key("STRASSE") == collection_name_key("straße")
    assert collection_name_key("Movies") != collection_name_key("Movies 2")


def test_parse_int_rejects_unicode_digits_and_out_of_range_values():
    assert parse_int("42") == 42
    assert parse_int(" 7 ") == 7
    assert parse_int("²") is None  # superscript two: isdigit() is True but int() fails
    assert parse_int("٣") is None  # Arabic-Indic digit
    assert parse_int(str(MAX_ID + 1)) is None
    assert parse_int("0") is None
    assert parse_int("6", maximum=5) is None
    assert parse_id_list(["3", "x", "3", "²", "99999999999999999999", "5"]) == [3, 5]


def test_clean_list_dedupes_and_limits():
    assert clean_list("Space, space , #Reread,,", max_items=5, lower=True) == ["space", "reread"]
    assert len(clean_list([f"t{i}" for i in range(30)], max_items=3)) == 3
