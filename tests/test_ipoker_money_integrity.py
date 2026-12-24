"""iPoker registration amounts are independent of chips and payout units."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.iPoker.money import parse_amount, parse_entry
from fpdb_3_legacy.iPokerSummary import iPokerSummary
from fpdb_3_legacy.iPokerToFpdb import iPoker


@pytest.mark.parametrize(
    ("name", "buyin", "fee", "currency"),
    [
        ("NLHE-2max-USD-SNG-2000-201210.txt", 200000, 5000, "USD"),
        ("NLHE-EUR-MTT-30-201302.slight.format.change.txt", 3000, 300, "EUR"),
        ("NLHE-USD-MTT-5r-201112.Sample.xml", 500, 50, "USD"),
        ("NLHE-GBP-MTT-5-201403.FPPbuyin.txt", 1100, 0, "FPP"),
        ("NLHE-3max-USD-SNG-1.00.Twister.txt", 93, 7, "USD"),
    ],
)
def test_native_entry_header_and_results_agree(name, buyin, fee, currency):
    path = Path("regression-test-files/tour/iPoker/Flop") / name
    parser = iPoker(Config(), in_path=str(path), autostart=False)
    raw = path.read_bytes()
    try:
        parser.whole_file = raw.decode("utf8")
    except UnicodeDecodeError:
        parser.whole_file = raw.decode("cp1252")
    parser.determineGameType(parser.whole_file.split("</game>")[0] + "</game>")
    header = parser.tinfo
    result = parser._parse_tournament_data(parser.whole_file)
    assert (header["buyin"], header["fee"], header["buyinCurrency"]) == (buyin, fee, currency)
    assert result["buyin_amount"] == Decimal(buyin) / 100
    assert result["fee_amount"] == Decimal(fee) / 100
    assert result["currency_symbol"] == currency
    summary = iPokerSummary(db=object(), config=Config(), siteName="iPoker", summaryText=parser.whole_file)
    assert (summary.buyin, summary.fee, summary.buyinCurrency) == (buyin, fee, currency)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("$2,000.00", "2000.00"),
        ("2.000,00€", "2000.00"),
        ("€ 30,00", "30.00"),
        ("1 234,50 EUR", "1234.50"),
        ("£5", "5"),
        ("Pts 11.00", "11.00"),
        ("0", "0"),
    ],
)
def test_amount_formats(text, expected):
    assert parse_amount(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["", "N/A", "unknown", "5x", "2,00,0", "2.000.00", "-5", "$5€", "5+"])
def test_invalid_amount_is_not_zero(text):
    with pytest.raises(ValueError):
        parse_amount(text)


@pytest.mark.parametrize(
    ("buyin", "fee", "total", "currency", "expected"),
    [
        ("$5+$0.50", "$0.50", "$15.50", "USD", (Decimal("5"), Decimal(".50"), "USD")),
        ("€30,00", "3,00€", None, "EUR", (Decimal("30"), Decimal("3"), "EUR")),
        ("$100", None, "$100+$5", "USD", (Decimal("100"), None, "USD")),
        ("$100", None, "$100", "USD", (Decimal("100"), Decimal(0), "USD")),
        ("$0.67+$0.07+$0.26", None, "$1.00", "USD", (Decimal(".93"), Decimal(".07"), "USD")),
        ("Pts 11.00+Pts 0.00", None, "£0.55", "GBP", (Decimal("11"), Decimal(0), "FPP")),
        ("0", None, "0", "USD", (Decimal(0), Decimal(0), "FREE")),
        ("Freeroll", None, None, "USD", (Decimal(0), Decimal(0), "FREE")),
        ("10", None, None, "fun", (Decimal(10), Decimal(0), "play")),
        (None, None, "15.50", "USD", (None, None, "USD")),
        ("N/A", None, "0", "USD", (None, None, "USD")),
        ("$5+bad", None, None, "USD", (None, None, "USD")),
        ("$5+$0.50", "$1", None, "USD", (None, None, "USD")),
        ("$5+€0.50", None, None, "USD", (None, None, "USD")),
        ("$5+$0.50+", None, None, "USD", (None, None, "USD")),
    ],
)
def test_entry_components_and_unknowns(buyin, fee, total, currency, expected):
    result = parse_entry(buyin, fee, total, currency)
    assert (result.buyin, result.fee, result.currency) == expected
