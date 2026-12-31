"""Synthetic BetRivers tournament exports and knockout accounting."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.BetRiversToFpdb import BetRivers
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial


def history(ko=False):
    entry = "$10 ($5 + $4 + $1)" if ko else "$10 ($9 + $1)"
    bounty = ", $4 bounty" if ko else ""
    knockout = "Beta wins $2 for eliminating Alpha and their own bounty increases by $2 to $6\n" if ko else ""
    return f"""BetRivers Poker Hand #100001: Tournament #200001, {entry}, Hold'em No Limit Level I (10/20) - 2026/03/01 19:45 EDT
Table ID 'Synthetic' 2-Max Seat #1 is the button
Seat 1: Alpha (100 in chips{bounty}) [hero]
Seat 2: Beta (100 in chips{bounty})
Alpha: posts small blind 10
Beta: posts big blind 20
*** HOLE CARDS ***
Dealt to Alpha [As Ad]
Alpha: raises 80 to 100 and is all-in
Beta: calls 80 and is all-in
*** FLOP *** [2c 3d 4h]
*** TURN *** [2c 3d 4h] [5s]
*** RIVER *** [2c 3d 4h 5s] [9c]
*** SHOWDOWN ***
Beta shows [6s 7s] for a straight
Beta collected 200 from pot
{knockout}*** SUMMARY ***
Total pot 200 | Rake 0
"""


@pytest.mark.parametrize("ko", [False, True])
def test_tournament_header_and_pot(legacy_config, ko):
    parser = BetRivers(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(ko))
    assert hand.gametype["type"] == "tour"
    assert hand.gametype["currency"] == "T$"
    assert hand.tourNo == "200001"
    assert (hand.buyinCurrency, hand.buyin, hand.fee) == ("USD", 900, 100)
    assert hand.isKO == ko
    assert hand.koBounty == (400 if ko else 0)
    assert hand.collectees == {"Beta": Decimal(200)}
    assert hand.koWinnings == ({"Beta": 200} if ko else {})
    assert hand.koCounts == ({"Beta": 1} if ko else {})
    if ko:
        assert hand.isProgressive
        assert hand.endBounty == {"Beta": Decimal(600)}


@pytest.mark.parametrize(
    "old,new",
    [
        ("$10 ($5 + $4 + $1)", "$11 ($5 + $4 + $1)"),
        ("Total pot 200", "Total pot 201"),
        ("Beta collected 200", "Beta collected 199"),
        ("eliminating Alpha", "eliminating Unknown"),
        ("by $2 to $6", "by $7 to $6"),
    ],
)
def test_contradictory_tournament_evidence_is_rejected(legacy_config, old, new):
    parser = BetRivers(legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbHandPartial):
        parser.processHand(history(True).replace(old, new))


def test_mixed_cash_and_tournament_headers_split(legacy_config, tmp_path):
    from tests.test_betrivers import STP_FILE

    path = tmp_path / "mixed.txt"
    path.write_text(history() + "\n" + STP_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    hands = list(BetRivers(legacy_config, in_path=str(path), autostart=True).getProcessedHands())
    assert [hand.gametype["type"] for hand in hands] == ["tour", "ring", "ring"]


def test_duplicate_knockout_is_rejected(legacy_config):
    parser = BetRivers(legacy_config, in_path="synthetic.txt", autostart=False)
    line = "Beta wins $2 for eliminating Alpha and their own bounty increases by $2 to $6\n"
    with pytest.raises(FpdbHandPartial):
        parser.processHand(history(True).replace(line, line * 2))


def test_knockout_is_persisted_separately_from_chip_awards(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(history(True), encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT buyin, fee, knockout, koBounty, progressive FROM TourneyTypes WHERE siteId = 144")
        assert cursor.fetchall() == [(900, 100, 1, 400, 1)]
        cursor.execute(
            "SELECT p.name, tp.koCount, tp.koWinnings FROM TourneysPlayers tp "
            "JOIN Players p ON p.id = tp.playerId WHERE p.siteId = 144 AND p.name = 'Beta'"
        )
        assert cursor.fetchone() == ("Beta", 1, 200)
    finally:
        cursor.close()


def test_grouped_seat_bounties_are_persisted(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(history(True).replace("$4 bounty", "$1,000.00 bounty"), encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT startBounty FROM HandsPlayers ORDER BY startBounty")
        assert cursor.fetchall() == [(100000,), (100000,)]
    finally:
        cursor.close()
