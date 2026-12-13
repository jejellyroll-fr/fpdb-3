"""Readable labels, groups and order of stakes and buy-ins (#951)."""

from __future__ import annotations

from fpdb_3_legacy.filter_options import UNKNOWN_BUYIN_KEY, buyin_option, parse_buyin_key, stake_option


def test_a_stake_reads_as_structure_and_big_blind() -> None:
    option = stake_option("2nl")
    assert option.key == "2nl"
    assert option.label == "NL2 (BB 0.02)"
    assert option.group == "No Limit"
    assert stake_option("100pl").label == "PL100 (BB 1.00)"
    assert stake_option("100pl").group == "Pot Limit"


def test_stakes_sort_by_big_blind_not_as_text() -> None:
    keys = ["10nl", "2nl", "100nl", "5nl"]
    assert sorted(keys, key=lambda k: stake_option(k).sort_key) == ["2nl", "5nl", "10nl", "100nl"]


def test_an_unknown_limit_type_is_still_shown() -> None:
    assert stake_option("4zz").group == "ZZ"
    assert stake_option("not-a-stake").label == "not-a-stake"


def test_a_buyin_shows_its_total_and_its_split() -> None:
    plain = buyin_option("500,0,USD")
    split = buyin_option("500,50,USD")
    assert "5.00" in plain.label and "+" not in plain.label
    assert "5.50" in split.label and "5.00" in split.label and "0.50" in split.label
    assert plain.label != split.label, "two buy-ins with different fees are not the same entry"


def test_buyins_are_grouped_by_currency_and_sorted_by_amount() -> None:
    assert buyin_option("500,50,USD").group == "USD"
    assert buyin_option("500,50,EUR").group == "EUR"
    keys = ["2000,200,USD", "200,20,USD", "1000,100,USD"]
    assert sorted(keys, key=lambda k: buyin_option(k).sort_key) == ["200,20,USD", "1000,100,USD", "2000,200,USD"]


def test_unknown_is_not_a_freeroll() -> None:
    unknown = buyin_option(UNKNOWN_BUYIN_KEY)
    free = buyin_option("0,0,USD")
    assert unknown.label != free.label
    assert free.label == "Freeroll"
    assert unknown.group is None, "the unknown entry sits outside any currency"


def test_the_key_never_changes() -> None:
    assert buyin_option("500,50,USD").key == "500,50,USD"
    assert parse_buyin_key("500,50,USD") == (500, 50, "USD")
    assert parse_buyin_key("500,50") == (500, 50, "")
