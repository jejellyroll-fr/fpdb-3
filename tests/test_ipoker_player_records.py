"""Independent XML player-record checks for iPoker."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from defusedxml import ElementTree

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.iPoker.base import iPoker


def _parser():
    return iPoker(Config(), autostart=False)


def _hand(players):
    return SimpleNamespace(
        handText=f'<game gamecode="1"><general><players>{players}</players></general></game>',
        handid="1",
        rake=Decimal("0"),
        buttonpos=None,
    )


def test_nested_and_extended_player_records_match_xml_ledger():
    players = (
        '<player extra="x" seat="1" name="A &amp; B" chips="€1,234.56" dealer="1" win="€2.50" rakeamount="€0.10"/>'
        '<player cashout="1" cashout_fee="€0.05" seat="3" name="C" chips="1 200,50€" win="€0" board1win="€0"><knockout winner="A &amp; B"/></player>'
    )
    hand = _hand(players)
    xml = ElementTree.fromstring(hand.handText)
    expected = {p.attrib["seat"]: p.attrib for p in xml.findall("./general/players/player")}
    records, seats = _parser()._extract_player_info(hand)
    assert seats == [1, 3]
    assert len(records) == len(expected)
    assert records["A &amp; B"][:3] == [1, "1234.56", "2.50"]
    assert records["C"][:3] == [3, "1200.50", "0"]
    assert hand.rake == Decimal("0.10")
    assert hand.buttonpos == 1


def test_empty_seat_is_not_invented():
    hand = _hand('<player seat="1" name="" chips="0" win="0"/><player seat="2" name="A" chips="10" win="0"/>')
    records, seats = _parser()._extract_player_info(hand)
    assert seats == [2]
    assert set(records) == {"A"}


def test_dead_button_is_preserved_without_inventing_a_player():
    hand = _hand('<player seat="3" name="" chips="0" dealer="1"/><player seat="2" name="A" chips="10"/>')
    records, seats = _parser()._extract_player_info(hand)
    assert seats == [2] and set(records) == {"A"}
    assert hand.buttonpos == 3


def test_missing_dealer_preserves_existing_button_default():
    hand = _hand('<player seat="2" name="A" chips="10"/>')
    hand.buttonpos = 0
    _parser()._extract_player_info(hand)
    assert hand.buttonpos == 0


def test_native_empty_dealer_seat_is_preserved_in_tournament(tmp_path):
    root = Path(__file__).resolve().parents[1]
    path = root / "regression-test-files/tour/iPoker/Flop/NLHE-USD-MTT-Freeroll-201107.txt"
    source = path.read_text(encoding="utf-8").split('<game gamecode="3681866566">', 1)[1].split("</game>", 1)[0]
    game = ElementTree.fromstring("<game>" + source + "</game>")
    assert [
        (p.get("seat"), p.get("name")) for p in game.findall("./general/players/player") if p.get("dealer") == "1"
    ] == [("9", "")]
    config_file = tmp_path / "HUD_config.xml"
    config_file.write_bytes((root / "HUD_config.xml.example").read_bytes())
    parser = iPoker(Config(file=str(config_file)), in_path=str(path), autostart=True)
    hand = next(hand for hand in parser.getProcessedHands() if str(hand.handid) == "3681866566")
    assert hand.buttonpos == 9
    assert all(row[1] for row in hand.players)


@pytest.mark.parametrize(
    "players",
    [
        '<player seat="1" name="A" chips="oops"/>',
        '<player seat="1" name="" chips="10"/>',
        '<player seat="1" name="A" chips="10"/><player seat="1" name="B" chips="20"/>',
        '<player seat="1" name="A" chips="10"/><player seat="2" name="A" chips="20"/>',
        '<player seat="1" name="A" chips="10" chips="20"/>',
    ],
)
def test_malformed_player_records_are_rejected(players):
    with pytest.raises(FpdbParseError):
        _parser()._extract_player_info(_hand(players))


def test_multiple_games_are_not_combined():
    hand = _hand('<player seat="1" name="A" chips="10"/>')
    hand.handText += _hand('<player seat="2" name="B" chips="20"/>').handText
    with pytest.raises(FpdbParseError, match="one players block"):
        _parser()._extract_player_info(hand)


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("$1,234.56", "1234.56"),
        ("1.234,56 EUR", "1234.56"),
        ("1 234,50€", "1234.50"),
        ("1,500", "1500"),
        ("0", "0"),
        ("â‚¬1.50", "1.50"),
        ("1.50Â£", "1.50"),
        ("\u00e2\u0082\u00ac1.50", "1.50"),
        ("RSD 1,50", "1.50"),
    ],
)
def test_localized_player_amounts(amount, expected):
    from fpdb_3_legacy.iPoker.players import player_money

    assert player_money(amount, "chips", 1) == expected
