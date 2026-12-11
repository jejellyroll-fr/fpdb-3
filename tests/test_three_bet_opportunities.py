"""Who could 3-bet preflop, and who did, counted by hand (#968).

An opportunity is a first decision facing exactly one raise. The opener has none,
a player acting after the 3-bet has none, and a call or a fold uses it without
taking it. ``3Bet %`` divides the second column by the first, so each side is
checked for every player of the hand.
"""

from pathlib import Path

import pytest

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "analytics" / "golden"

QUERY = (
    "SELECT p.name, hp.street0_3BChance, hp.street0_3BDone FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId"
)


@pytest.mark.parametrize(
    ("filename", "could_3bet", "did_3bet"),
    [
        # Boris opens and everyone behind folds to the raise.
        ("01_rfi_open.txt", {"Cara", "Dave", "Erin"}, set()),
        # Anna opens, Boris 3-bets: Cara and the blinds then face a 3-bet.
        ("04_open_3bet.txt", {"Boris"}, {"Boris"}),
        # Frank opens, Anna calls, Boris 3-bets over both.
        ("05_squeeze.txt", {"Anna", "Boris"}, {"Boris"}),
    ],
)
def test_each_player_s_3bet_opportunity_and_3bet(importer, fresh_db, filename, could_3bet, did_3bet) -> None:
    importer.addBulkImportImportFileOrDir(str(GOLDEN / filename))
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute(QUERY)
    rows = cursor.fetchall()

    assert len(rows) == 6
    assert {name for name, chance, _done in rows if chance} == could_3bet
    assert {name for name, _chance, done in rows if done} == did_3bet
