"""Independent native-history ledger for PR #1511 / issue #1495.

Expected decisions below are read from the pinned PokerStars history itself;
the oracle does not call calcCheckCallRaise or the analytics definitions.
"""

from pathlib import Path

import pytest

from tests.helpers.declared_history import add_declared_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/hands/pokerstars/draw/5card_draw.txt"
NATIVE_DRAW_FIXTURES = (
    FIXTURE,
    ROOT / "tests/fixtures/hands/pokerstars/draw/badugi.txt",
    ROOT / "tests/fixtures/hands/pokerstars/draw/triple_draw.txt",
)


def test_native_five_card_draw_discard_check_call_recount(importer, fresh_db):
    # Hand #4234567890 has one post-draw betting decision after a draw event:
    # Player2 discards 3, checks, then calls Player1's bet. Player1 stands pat
    # and bets; no check-call/raise decision for Player1.
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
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


def test_native_draw_pattern_matrix_preserves_supported_and_missing_cases(importer, fresh_db):
    """Recount every pinned native draw trace, including explicit exclusions."""
    for fixture in NATIVE_DRAW_FIXTURES:
        add_declared_fixture(importer, fixture, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 3

    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT H.siteHandNo, P.name, "
        "HP.street1CheckCallRaiseChance, HP.street1CheckCallDone, HP.street1CheckRaiseDone, "
        "HP.street2CheckCallRaiseChance, HP.street2CheckCallDone, HP.street2CheckRaiseDone, "
        "HP.street3CheckCallRaiseChance, HP.street3CheckCallDone, HP.street3CheckRaiseDone "
        "FROM Hands H JOIN HandsPlayers HP ON HP.handId = H.id "
        "JOIN Players P ON P.id = HP.playerId ORDER BY H.siteHandNo, P.name"
    )
    rows = cursor.fetchall()
    actual = {
        (hand_no, player): tuple(values)
        for hand_no, player, *values in rows
        if any(values)
    }

    # Native raw-history ledger (hand IDs and ordered actions from the three
    # source files):
    # - 4234567890: Player2 discard -> check -> bet faced -> call.
    # - 52591619991: Player4 stands pat -> check -> Player3 bets -> call, once
    #   after each of the three draws.
    # - 35839001292: rumble1111 discards -> check -> bet -> raise -> fold; the
    #   intervening raise exists, but this player folds rather than calling or
    #   raising. The pre-draw cap and second-draw all-in call have no check lead.
    expected = {
        (4234567890, "Player2"): (1, 1, 0, 0, 0, 0, 0, 0, 0),
        (52591619991, "Player4"): (1, 1, 0, 1, 1, 0, 1, 1, 0),
        (35839001292, "rumble1111"): (1, 0, 0, 0, 0, 0, 0, 0, 0),
    }
    assert actual == expected

    cursor.execute(
        "SELECT P.name, "
        "SUM(HC.street1CheckCallRaiseChance), SUM(HC.street1CheckCallDone), SUM(HC.street1CheckRaiseDone), "
        "SUM(HC.street2CheckCallRaiseChance), SUM(HC.street2CheckCallDone), SUM(HC.street2CheckRaiseDone), "
        "SUM(HC.street3CheckCallRaiseChance), SUM(HC.street3CheckCallDone), SUM(HC.street3CheckRaiseDone) "
        "FROM HudCache HC JOIN Players P ON P.id = HC.playerId "
        "GROUP BY P.name ORDER BY P.name"
    )
    hud_rows = cursor.fetchall()
    hud_actual = {player: tuple(values) for player, *values in hud_rows if any(values)}
    assert hud_actual == {
        "Player2": (1, 1, 0, 0, 0, 0, 0, 0, 0),
        "Player4": (1, 1, 0, 1, 1, 0, 1, 1, 0),
        "rumble1111": (1, 0, 0, 0, 0, 0, 0, 0, 0),
    }
    fresh_db.rebuild_cache(None, None, "HudCache")
    cursor.execute(
        "SELECT P.name, "
        "SUM(HC.street1CheckCallRaiseChance), SUM(HC.street1CheckCallDone), SUM(HC.street1CheckRaiseDone), "
        "SUM(HC.street2CheckCallRaiseChance), SUM(HC.street2CheckCallDone), SUM(HC.street2CheckRaiseDone), "
        "SUM(HC.street3CheckCallRaiseChance), SUM(HC.street3CheckCallDone), SUM(HC.street3CheckRaiseDone) "
        "FROM HudCache HC JOIN Players P ON P.id = HC.playerId "
        "GROUP BY P.name ORDER BY P.name"
    )
    assert cursor.fetchall() == hud_rows

    # The currently pinned native corpus has no check-through or check-then-
    # raise-after-pat trace. The only post-check raise is an opponent's
    # intervening raise before rumble1111 folds; it must not become a raise-done
    # for the checker. The all-in call-only trace is also correctly outside the
    # check-call-raise counters because its caller did not check first.


@pytest.mark.parametrize(
    ("fixture_name", "hand_id", "expected"),
    [
        ("check_raise_short_all_in_after_check.txt", "999999999991", (0, 0)),
        ("check_raise_normal_bet_after_check.txt", "999999999992", (1, 0)),
        ("check_raise_through_after_check.txt", "999999999993", (0, 0)),
        ("check_raise_after_check.txt", "999999999994", (1, 1)),
        ("check_raise_multiway_all_in_with_responder.txt", "999999999995", (1, 0)),
    ],
)
def test_native_check_raise_v2_persists_and_rebuilds(importer, fresh_db, fixture_name, hand_id, expected):
    """The versioned legal denominator survives import and cache rebuild."""
    fixture = ROOT / "tests/fixtures/hands/pokerstars/holdem" / fixture_name
    add_declared_fixture(importer, fixture, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1

    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT HP.street1CheckRaiseChanceV2, HP.street1CheckRaiseDoneV2 "
        "FROM Hands H JOIN HandsPlayers HP ON HP.handId = H.id "
        "JOIN Players P ON P.id = HP.playerId "
        f"WHERE H.siteHandNo = {hand_id} AND P.name = 'Hero'"
    )
    assert cursor.fetchall() == [expected]

    def hud_ledger():
        cursor.execute(
            "SELECT SUM(HC.street1CheckRaiseChanceV2), SUM(HC.street1CheckRaiseDoneV2) "
            "FROM HudCache HC JOIN Players P ON P.id = HC.playerId WHERE P.name = 'Hero'"
        )
        return cursor.fetchall()

    assert hud_ledger() == [expected]
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert hud_ledger() == [expected]
