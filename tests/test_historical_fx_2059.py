"""Deterministic historical projections, using synthetic rates only."""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from fpdb_3_legacy.historical_fx import (
    NativeAmount,
    Rate,
    RateBook,
    UnitRule,
    fetch_ecb_history,
    parse_ecb_history,
    project_totals,
    read_rates,
    read_rules,
    write_cache,
)

DAY = date(2026, 1, 15)
STAMP = datetime(2026, 1, 15, 23, 59, tzinfo=UTC)


def rate(base, quote, value, day=DAY):
    return Rate(day, base, quote, Decimal(value), "synthetic")


def test_direct_inverse_bridge_and_utc_rollover():
    book = RateBook([rate("EUR", "USD", "1.25"), rate("BTC", "USD", "100000")])
    native = NativeAmount(Decimal("10"), "EUR", STAMP)
    assert book.project(native, "USD").amount == Decimal("12.50")
    assert book.project(NativeAmount(Decimal("125"), "USD", STAMP), "EUR").amount == Decimal("100")
    result = book.project(native, "BTC")
    assert result.amount == Decimal("0.000125")
    assert result.sources == ("synthetic", "synthetic")
    assert result.rounded() == Decimal("0.00012500")
    local = datetime(2026, 1, 16, 1, 0, tzinfo=timezone(timedelta(hours=2)))
    assert book.project(NativeAmount(Decimal(1), "EUR", local), "USD").day == DAY
    assert book.project(NativeAmount(Decimal(1), "EUR", STAMP + timedelta(days=1)), "USD").reason == "missing_rate"
    assert native.amount == Decimal(10)


def test_swc_requires_dated_explicit_unit_evidence():
    native = NativeAmount(Decimal(100), "mBTC", STAMP, "SealsWithClubs")
    assert RateBook([rate("BTC", "USD", "100000")]).project(native, "USD").reason == "unverified_unit"
    rule = UnitRule("SealsWithClubs", "mBTC", DAY, DAY, "BTC", Decimal("0.000001"), "synthetic unit evidence")
    book = RateBook([rate("BTC", "USD", "100000")], [rule])
    result = book.project(native, "USD")
    assert result.amount == Decimal(10)
    assert result.sources == ("synthetic unit evidence", "synthetic")
    assert (
        book.project(NativeAmount(Decimal(100), "mBTC", STAMP + timedelta(days=1), "SealsWithClubs"), "USD").reason
        == "unverified_unit"
    )
    assert book.project(NativeAmount(Decimal(1), "play", STAMP), "USD").reason == "unverified_unit"
    assert book.project(NativeAmount(Decimal(1), "USD", STAMP, "SealsWithClubs"), "USD").reason == "unverified_unit"


def test_invalid_and_ambiguous_evidence_is_rejected():
    with pytest.raises(ValueError):
        rate("USD", "EUR", "NaN")
    with pytest.raises(ValueError):
        RateBook([rate("EUR", "USD", "1"), rate("EUR", "USD", "2")])
    with pytest.raises(ValueError):
        RateBook([rate("EUR", "USD", "1"), rate("USD", "EUR", "1")])
    rule = UnitRule("SwC", "chips", DAY, DAY, "BTC", Decimal(1), "evidence")
    with pytest.raises(ValueError):
        RateBook(rules=[rule, rule])
    with pytest.raises(ValueError):
        RateBook().project(NativeAmount(Decimal(1), "USD", datetime(2026, 1, 15)), "EUR")  # noqa: DTZ001


def test_coverage_rounds_once_and_rejects_double_conversion():
    book = RateBook([rate("EUR", "USD", "1.25")])
    native = NativeAmount(Decimal("0.004"), "EUR", STAMP)
    missing = NativeAmount(Decimal("7"), "EUR", STAMP + timedelta(days=1))
    result = project_totals(book, [native, native, missing], "USD")
    assert (result.count, result.covered, result.rounded()) == (3, 2, Decimal("0.01"))
    assert result.unconverted == {("", "EUR", date(2026, 1, 16), "missing_rate"): Decimal(7)}
    assert result.sources == {DAY: {"synthetic"}}
    with pytest.raises(TypeError):
        book.project(book.project(native, "USD"), "EUR")
    assert project_totals(book, [missing], "USD").rounded() is None


@pytest.mark.parametrize(("amount", "expected"), [("1.26", "0.88"), ("-1.26", "-0.88"), ("1.242", "0.86")])
def test_inverse_rate_preserves_half_even_ties(amount, expected):
    book = RateBook([rate("EUR", "USD", "1.44")])
    native = NativeAmount(Decimal(amount), "USD", STAMP)
    assert book.project(native, "EUR").rounded() == Decimal(expected)
    assert project_totals(book, [native], "EUR").rounded() == Decimal(expected)


@pytest.mark.parametrize("sign", [1, -1])
def test_inverse_total_is_independent_of_record_splitting(sign):
    book = RateBook([rate("EUR", "USD", "1.44")])
    part = NativeAmount(Decimal("0.03") * sign, "USD", STAMP)
    whole = NativeAmount(Decimal("0.54") * sign, "USD", STAMP)
    expected = Decimal("0.38") * sign
    assert project_totals(book, [part] * 18, "EUR").rounded() == expected
    assert project_totals(book, [whole], "EUR").rounded() == expected


def test_cache_round_trip_and_local_rules(tmp_path):
    cache = tmp_path / "rates.csv"
    write_cache(cache, [rate("EUR", "USD", "1.25")])
    assert read_rates(cache) == [rate("EUR", "USD", "1.25")]
    before = cache.read_bytes()
    with pytest.raises(ValueError):
        write_cache(cache, [rate("EUR", "USD", "1"), rate("EUR", "USD", "2")])
    assert cache.read_bytes() == before
    rules = tmp_path / "rules.csv"
    rules.write_text(
        "site,stored_unit,first,last,currency,multiplier,source\n"
        "SealsWithClubs,mBTC,2026-01-15,2026-01-15,BTC,0.000001,test\n",
        encoding="utf-8",
    )
    assert read_rules(rules)[0].multiplier == Decimal("0.000001")


def test_network_requires_consent_and_sends_no_player_data(monkeypatch):
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self, _limit):
            return b'<root><Cube time="2026-01-15"><Cube currency="USD" rate="1.25"/></Cube></root>'

    def fetch(url, timeout):
        calls.append((url, timeout))
        return Response()

    monkeypatch.setattr("fpdb_3_legacy.historical_fx.urlopen", fetch)
    with pytest.raises(PermissionError):
        fetch_ecb_history()
    assert not calls
    assert fetch_ecb_history(consent=True) == [Rate(DAY, "EUR", "USD", Decimal("1.25"), "ECB reference rate")]
    assert calls == [("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml", 30)]
    with pytest.raises(ValueError):
        parse_ecb_history(b"<root/>")

@pytest.mark.parametrize("row", ["2026-01-15,EUR,USD,1.25", "2026-01-15,EUR,USD,1.25,source,extra"])
def test_malformed_rate_rows_are_rejected(tmp_path, row):
    path = tmp_path / "rates.csv"
    path.write_text("date,base,quote,rate,source\n" + row + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_rates(path)
