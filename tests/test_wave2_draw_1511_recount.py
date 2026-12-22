"""Independent native-history ledger for PR #1511 / issue #1495.

Expected decisions below are read from the pinned PokerStars history itself;
the oracle does not call calcCheckCallRaise or the analytics definitions.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hands/pokerstars/draw/5card_draw.txt"


def test_native_five_card_draw_discard_check_call_recount(importer, fresh_db):
    # Hand #4234567890 has one post-draw betting decision after a draw event:
    # Player2 discards 3, checks, then calls Player1's bet. Player1 stands pat
    # and bets; no check-call/raise decision for Player1.
    importer.addImportFile(str(FIXTURE), "PokerStars")
    stored, *_ = importer.runImport()
    assert stored == 1

    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT P.name, HP.street1CheckCallRaiseChance, "
        "HP.street1CheckCallDone, HP.street1CheckRaiseDone "
        "FROM HandsPlayers HP JOIN Players P ON P.id = HP.playerId "
        "ORDER BY P.name"
    )
    rows = cursor.fetchall()
    # Independent raw-action ledger: one eligible check/call, no check-raise.
    assert rows == [("Player1", 0, 0, 0), ("Player2", 1, 1, 0)]
    # Before the discard-skipping fix, Player2's first action was `discards`,
    # so the old implementation recorded 0/0/0 over this one-hand manifest.
    # The corrected implementation records 1/1/0. Player1 remains 0/0/0.
    assert tuple(sum(row[index] for row in rows) for index in (1, 2, 3)) == (1, 1, 0)

    def hud_ledger():
        cursor.execute(
            "SELECT P.name, SUM(HC.street1CheckCallRaiseChance), "
            "SUM(HC.street1CheckCallDone), SUM(HC.street1CheckRaiseDone) "
            "FROM HudCache HC JOIN Players P ON P.id = HC.playerId "
            "GROUP BY P.name ORDER BY P.name"
        )
        return cursor.fetchall()

    expected_hud = [("Player1", 0, 0, 0), ("Player2", 1, 1, 0)]
    # Import writes the persisted stat row into the live HUD cache as well.
    assert hud_ledger() == expected_hud
    # A full rebuild must preserve the same independent raw-history ledger.
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert hud_ledger() == expected_hud
