"""WPN cash summaries must reconcile in the units declared by the blinds."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.WinningToFpdb import Winning
from tests.helpers.analytics_golden import build_config

SOURCE = Path(__file__).parent / "fixtures" / "hands" / "winning" / "modern_cash.txt"


def parse(source, tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    return Winning(config=config, in_path=str(tmp_path / "hand.txt"), autostart=False).processHand(source)


@pytest.mark.parametrize("play", [False, True], ids=["usd", "play"])
@pytest.mark.parametrize("gross", [False, True], ids=["net", "gross"])
def test_summary_units_and_ledger(tmp_path, play, gross):
    source = SOURCE.read_text(encoding="utf-8")
    if gross:
        source = source.replace("Total pot $1.19 | Rake", "Total pot $1.25 | Rake")
    if play:
        source = source.replace("$", "")
    hand = parse(source, tmp_path)
    assert hand.gametype["currency"] == ("play" if play else "USD")
    assert hand.totalpot == Decimal("1.25")
    assert hand.rake == Decimal("0.06")
    assert list(hand.collectees.values()) == [Decimal("1.19")]


@pytest.mark.parametrize("play", [False, True], ids=["usd", "play"])
def test_inconsistent_or_malformed_summaries_are_rejected(tmp_path, play):
    source = SOURCE.read_text(encoding="utf-8")
    if play:
        source = source.replace("$", "")
    unit = "" if play else "$"
    wrong = "$" if play else ""
    summary = f"Total pot {unit}1.19 | Rake {unit}0.04 | JP Fee {unit}0.02"
    assert source.count(summary) == 1
    invalid = [
        summary.replace(f"Rake {unit}0.04", f"Rake {wrong}0.04"),
        summary.replace(f"JP Fee {unit}0.02", f"JP Fee {wrong}0.02"),
        summary.replace(f"JP Fee {unit}0.02", f"JP Fee {unit}bad"),
        summary.replace(f"JP Fee {unit}0.02", f"JP Fee {unit}0.01"),
        summary + "\n" + summary,
    ]
    for changed in invalid:
        with pytest.raises(FpdbHandPartial, match="awards conflict"):
            parse(source.replace(summary, changed), tmp_path)


def test_mixed_blind_units_are_rejected(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")
    changed = source.replace("$0.01/$0.02", "$0.01/0.02", 1)
    assert changed != source
    with pytest.raises(FpdbParseError, match="Inconsistent currency"):
        parse(changed, tmp_path)


def test_bare_total_must_match_awards_or_commitments(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")
    summary = "Total pot $1.19 | Rake $0.04 | JP Fee $0.02"
    assert source.count(summary) == 1
    assert parse(source.replace(summary, "Total pot $1.19"), tmp_path).collectees
    with pytest.raises(FpdbHandPartial, match="awards conflict"):
        parse(source.replace(summary, "Total pot $9.99"), tmp_path)
