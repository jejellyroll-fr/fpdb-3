"""Regression cases for iPoker currency and unknown amounts."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.iPoker.base import iPoker
from fpdb_3_legacy.iPoker.money import amount_currency, parse_amount, parse_entry


@pytest.mark.parametrize(("text", "unit"), [("RSD 12.50", "RSD"), ("12,50 kr", "SEK")])
def test_native_units(text, unit):
    assert parse_amount(text) == Decimal("12.50")
    assert amount_currency(text) == unit
    result = parse_entry(text, None, None, unit)
    assert (result.buyin, result.currency) == (Decimal("12.50"), unit)


def test_krona_uses_explicit_currency_when_available():
    assert parse_entry("12 kr", None, None, "SEK").currency == "SEK"
    assert parse_entry("12 kr", None, None, "NOK").currency == "NOK"
    assert parse_entry("12 kr", None, None, "DKK").currency == "DKK"


@pytest.mark.parametrize("text", ["0.125", "0,125", "0.125,00", "0,125.00", "00.125", "0 125"])
def test_zero_prefix_is_not_a_thousands_group(text):
    with pytest.raises(ValueError):
        parse_amount(text)
    assert parse_entry(text, None, None, "USD").buyin is None


def test_play_currency_is_retained_with_dollar_symbol():
    entry = parse_entry("$5+$0.50", None, None, "fun")
    assert (entry.buyin, entry.fee, entry.currency) == (Decimal(5), Decimal(".50"), "play")


def test_play_does_not_override_explicit_units():
    assert parse_entry("Pts 5", None, None, "fun").currency == "FPP"
    assert amount_currency("USD 5", "play") == "USD"
    assert parse_entry("USD 5", None, None, "fun").buyin is None


def test_na_prize_remains_unknown_without_warning(caplog):
    parser = SimpleNamespace(tinfo={})
    iPoker._fill_tournament_info(parser, {"WIN": "N/A"})
    assert parser.tinfo["winnings"] is None
    assert not caplog.records
