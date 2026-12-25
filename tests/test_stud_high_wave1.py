"""Synthetic Stud High street transitions for #1503 and #1497.

These exercise the existing decision and import APIs. Room-specific sizing
rights and the proposed contextual HUD rates are not certified by these tests.
"""

import tomllib

import pytest

from fpdb_3_legacy import analytics_definitions
from fpdb_3_legacy.phh_import import PHHDocument, PHHImportError, build_hand, import_file
from fpdb_3_legacy.player_situations import decision_contexts, enumerate_situations
from fpdb_3_legacy.razz_public_context import fourth_street_catch


def _hand(actions, stacks=(100, 100)):
    data = tomllib.loads(
        'variant = "F7S"\n'
        "antes = [1, 1]\n"
        "bring_in = 2\nsmall_bet = 5\nbig_bet = 10\n"
        f"starting_stacks = {list(stacks)}\n"
        f"actions = {actions!r}\n"
    )
    return build_hand(PHHDocument("synthetic.phh", "stud-high", 1, data))


THIRD = ["d dh p1 ????Kc", "d dh p2 ????9c", "p2 pb", "p1 cbr 5", "p2 cc"]
FOURTH = ["d dh p1 Kd", "d dh p2 2h"]


@pytest.mark.parametrize("size", [5, 10])
def test_s13_paired_door_can_open_small_or_big_under_phh_rules(size):
    hand = _hand(THIRD + FOURTH + [f"p1 cbr {size}", "p2 f"])
    assert hand.holecards["THIRD"]["p1"][0] == ["Kc"]
    assert hand.holecards["FOURTH"]["p1"][0] == ["Kd"]
    assert hand.actions["FOURTH"][0][:2] == ("p1", "bets")
    assert hand.actions["FOURTH"][0][2] == size
    assert hand.actions["FOURTH"][1][:2] == ("p2", "folds")


def test_s13_check_then_other_player_bets_is_not_paired_door_opening_bet():
    hand = _hand(THIRD + FOURTH + ["p1 cc", "p2 cbr 5", "p1 cc", "d dh p1 3c", "d dh p2 4h", "p1 cbr 10", "p2 f"])
    assert fourth_street_catch(["Kc"], "Kd") == "PAIRED"
    assert fourth_street_catch(["9c"], "2h") != "PAIRED"
    hand.totalPot()
    hand.stats.getStats(hand)
    contexts = decision_contexts(hand)
    fourth = [(c.player_id, c.to_call, c.facing_player) for c in contexts if c.street == 1]
    assert fourth == [("p1", 0, None), ("p2", 0, None), ("p1", 500, "p2")]


def test_s13_later_pair_does_not_authorize_fourth_big_bet():
    actions = THIRD + ["d dh p1 Qd", "d dh p2 2h", "p1 cbr 10", "p2 f", "d dh p1 Kd"]
    with pytest.raises(PHHImportError, match="goes to 5, not 10"):
        _hand(actions)

    hand = _hand(
        THIRD + ["d dh p1 Qd", "d dh p2 2h", "p1 cc", "p2 cc", "d dh p1 Kd", "d dh p2 4h", "p1 cbr 10", "p2 f"]
    )
    fifth = next(c for c in _contexts(hand) if c.street == 2)
    assert ("p1", "THIRD", ("Kc",)) in fifth.exposed_upcards
    assert ("p1", "FOURTH", ("Qd",)) in fifth.exposed_upcards
    assert ("p1", "FIFTH", ("Kd",)) in fifth.exposed_upcards


def test_s13_big_fourth_bet_requires_big_raise_increment():
    hand = _hand(THIRD + FOURTH + ["p1 cbr 10", "p2 cbr 20", "p1 f"])
    assert [a[3] for a in hand.actions["FOURTH"] if a[1] == "raises"] == [20]
    with pytest.raises(PHHImportError, match="goes to 10 or 15, not 20"):
        _hand(THIRD + FOURTH + ["p1 cbr 5", "p2 cbr 20", "p1 f"])


def test_s13_short_opening_all_in_is_observed_without_a_full_size_choice():
    hand = _hand(THIRD + FOURTH + ["p1 cbr 3", "p2 f"], stacks=(9, 100))
    assert hand.actions["FOURTH"][0][:3] == ("p1", "bets", 3)
    assert hand.actions["FOURTH"][1][:2] == ("p2", "folds")


def _contexts(hand):
    hand.totalPot()
    hand.stats.getStats(hand)
    return decision_contexts(hand)


@pytest.mark.parametrize("response", ["p1 f", "p1 cc", "p1 cbr 20"])
def test_s14_first_fifth_street_wager_after_check_and_change_of_lead(response):
    # p1 opens fourth, then checks fifth. p2 makes the first big wager.
    actions = THIRD + FOURTH + ["p1 cbr 5", "p2 cc", "d dh p1 3c", "d dh p2 4h", "p1 cc", "p2 cbr 10", response]
    if response == "p1 cc":
        actions += ["d dh p1 5d", "d dh p2 6h", "p1 cbr 10", "p2 f"]
    elif response == "p1 cbr 20":
        actions += ["p2 cbr 30", "p1 cc", "d dh p1 5d", "d dh p2 6h", "p1 cbr 10", "p2 f"]
    hand = _hand(actions)
    contexts = _contexts(hand)
    fifth = [(c.player_id, c.to_call, c.facing_player) for c in contexts if c.street == 2]
    assert fifth[:3] == [("p1", 0, None), ("p2", 0, None), ("p1", 1000, "p2")]
    first_response = [s.response for s in enumerate_situations(hand) if s.street == 2][2]
    assert first_response == {"p1 f": "fold", "p1 cc": "call", "p1 cbr 20": "raise"}[response]
    if response == "p1 cbr 20":
        # The closing call is a separate decision and faces the reraise.
        assert fifth[3:] == [("p2", 1000, "p1"), ("p1", 1000, "p2")]
    else:
        assert len(fifth) == 3


def test_s13_check_through_is_not_an_opening_bet():
    actions = THIRD + FOURTH + ["p1 cc", "p2 cc", "d dh p1 3c", "d dh p2 4h", "p1 cbr 10", "p2 f"]
    contexts = _contexts(_hand(actions))
    assert [(c.player_id, c.to_call) for c in contexts if c.street == 1] == [("p1", 0), ("p2", 0)]


def test_s13_other_players_pair_does_not_change_heros_door():
    hand = _hand(THIRD + ["d dh p1 Qd", "d dh p2 9d", "p2 cbr 10", "p1 f"])
    assert hand.holecards["THIRD"]["p1"][0] == ["Kc"]
    assert hand.holecards["FOURTH"]["p1"][0] == ["Qd"]
    assert hand.holecards["THIRD"]["p2"][0] == ["9c"]
    assert hand.holecards["FOURTH"]["p2"][0] == ["9d"]
    assert fourth_street_catch(["Kc"], "Qd") != "PAIRED"
    assert fourth_street_catch(["9c"], "9d") == "PAIRED"


def _showdown_phh(*, shared=False, early_all_in=False, sixth_only=False):
    # All cards, actions and awards are independently invented for this fixture.
    actions = [
        "d dh p1 AsAhKc",
        "d dh p2 QsQh9c",
        "p2 pb",
        "p1 cbr 5",
        "p2 cc",
        "d dh p1 Kd",
        "d dh p2 2h",
        "p1 cc",
        "p2 cc",
        "d dh p1 3c",
        "d dh p2 4h",
        "p1 cbr 10",
        "p2 cc",
    ]
    if early_all_in:
        # p2 has invested 16 including the ante and is all-in on fifth.
        actions += ["d dh p1 5d", "d dh p2 6h"]
        actions += ["d db 7c"] if shared else ["d dh p1 7c", "d dh p2 8d"]
        actions += ["p1 sm -", "p2 sm -"]
        stacks, winnings = [100, 16], [32, 0]
    else:
        actions += ["d dh p1 5d", "d dh p2 6h", "p1 cbr 10", "p2 cc"]
        actions += ["d db 7c"] if shared else ["d dh p1 7c", "d dh p2 8d"]
        if sixth_only:
            actions += ["p1 cc", "p2 cc", "p1 sm -", "p2 sm -"]
            winnings = [52, 0]
        else:
            # The original bettor calls p2's raise.
            actions += ["p1 cbr 10", "p2 cbr 20", "p1 cc", "p1 sm -", "p2 sm -"]
            winnings = [92, 0]
        stacks = [100, 100]
    return (
        f'variant = "F7S"\nantes = [1, 1]\nbring_in = 2\nsmall_bet = 5\nbig_bet = 10\n'
        f"starting_stacks = {stacks}\nwinnings = {winnings}\nactions = {actions!r}\n"
    )


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("case", ["raised", "sixth_only", "early_all_in"])
def test_s10_s12_final_calls_are_distinct_player_hands(importer, fresh_db, legacy_config, tmp_path, shared, case):
    path = tmp_path / "synthetic.phh"
    path.write_text(
        _showdown_phh(shared=shared, early_all_in=case == "early_all_in", sixth_only=case == "sixth_only"),
        encoding="utf-8",
    )
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result
    definition = analytics_definitions.load_default_registry().resolve("stud7_final_street_call_win_frequency_v1")
    rows = analytics_definitions.run_definition(fresh_db, definition).rows
    actual = {row.group["player"]: (row.opportunities, row.actions) for row in rows}
    # p1 calls a raise on seventh and wins.
    # A sixth-only call and a fifth-street all-in have no final-call population.
    assert actual == ({"p1": (1, 1)} if case == "raised" else {})
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT P.name, A.street FROM HandsActions A JOIN Players P ON P.id=A.playerId "
        "WHERE A.actionType='calls' AND A.street IN (3,4) ORDER BY A.actionNo"
    )
    calls = cursor.fetchall()
    expected = [("p2", 3), ("p1", 4)] if case == "raised" else [("p2", 3)] if case == "sixth_only" else []
    assert calls == expected
    # Card encoding uses ranks 2..A in each suit block h,d,c,s.
    # p1's Kc/Kd pair belongs to third/fourth, p2's 9c/2h does not pair.
    cursor.execute(
        "SELECT P.name, HP.card3, HP.card4 FROM HandsPlayers HP JOIN Players P ON P.id=HP.playerId ORDER BY P.name"
    )
    assert cursor.fetchall() == [("p1", 38, 25), ("p2", 34, 1)]


def test_s10_short_seventh_call_returns_unmatched_bet(importer, fresh_db, legacy_config, tmp_path):
    raw = _showdown_phh()
    # p2 has five chips left after investing 26 on prior streets.
    raw = raw.replace("starting_stacks = [100, 100]", "starting_stacks = [100, 31]")
    raw = raw.replace("'p2 cbr 20', ", "").replace("'p1 cc', 'p1 sm -'", "'p2 cc', 'p1 sm -'")
    raw = raw.replace("winnings = [92, 0]", "winnings = [62, 0]")
    hand = build_hand(PHHDocument("short.phh", "short", 1, tomllib.loads(raw)))
    hand.totalPot()
    assert dict(hand.pot.returned) == {"p1": 5}
    path = tmp_path / "short.phh"
    path.write_text(raw, encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result
    definition = analytics_definitions.load_default_registry().resolve("stud7_final_street_call_win_frequency_v1")
    rows = analytics_definitions.run_definition(fresh_db, definition).rows
    assert {row.group["player"]: (row.opportunities, row.actions) for row in rows} == {"p2": (1, 0)}
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT A.amount, A.allIn FROM HandsActions A JOIN Players P ON P.id=A.playerId "
        "WHERE P.name='p2' AND A.street=4 AND A.actionType='calls'"
    )
    assert cursor.fetchall() == [(500, 1)]


def test_s10_positive_split_counts_caller_once(importer, fresh_db, legacy_config, tmp_path):
    raw = _showdown_phh(shared=True).replace("QsQh9c", "AcAd9c")
    # Both players hold aces and kings with a queen kicker. The seventh
    # is private for this split, with matching queen ranks in different suits.
    raw = raw.replace("'d dh p2 4h'", "'d dh p2 Ks'").replace("'d dh p2 6h'", "'d dh p2 Kh'")
    raw = raw.replace("'d db 7c'", "'d dh p1 Qc', 'd dh p2 Qd'")
    raw = raw.replace("winnings = [92, 0]", "winnings = [46, 46]")
    path = tmp_path / "split.phh"
    path.write_text(raw, encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result
    definition = analytics_definitions.load_default_registry().resolve("stud7_final_street_call_win_frequency_v1")
    rows = analytics_definitions.run_definition(fresh_db, definition).rows
    assert {row.group["player"]: (row.opportunities, row.actions) for row in rows} == {"p1": (1, 1)}


def test_s11_early_all_in_does_not_hide_other_players_final_call(fresh_db, legacy_config, tmp_path):
    actions = [
        "d dh p1 AsAhKc",
        "d dh p2 QsQh9c",
        "d dh p3 7s7h2c",
        "p3 pb",
        "p1 cbr 5",
        "p2 cc",
        "p3 cc",
        "d dh p1 Kd",
        "d dh p2 2h",
        "d dh p3 8c",
        "p1 cc",
        "p2 cc",
        "d dh p1 3c",
        "d dh p2 4h",
        "d dh p3 Jc",
        "p1 cc",
        "p2 cc",
        "d dh p1 5d",
        "d dh p2 6h",
        "d dh p3 Qc",
        "p1 cc",
        "p2 cc",
        "d dh p1 7c",
        "d dh p2 8d",
        "d dh p3 9d",
        "p1 cbr 10",
        "p2 cc",
        "p1 sm -",
        "p2 sm -",
        "p3 sm -",
    ]
    raw = (
        'variant = "F7S"\nantes = [1, 1, 1]\nbring_in = 2\nsmall_bet = 5\nbig_bet = 10\n'
        f"starting_stacks = [100, 100, 6]\nwinnings = [38, 0, 0]\nactions = {actions!r}\n"
    )
    path = tmp_path / "three-way.phh"
    path.write_text(raw, encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result
    definition = analytics_definitions.load_default_registry().resolve("stud7_final_street_call_win_frequency_v1")
    rows = analytics_definitions.run_definition(fresh_db, definition).rows
    assert {row.group["player"]: (row.opportunities, row.actions) for row in rows} == {"p2": (1, 0)}
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT P.name FROM HandsActions A JOIN Players P ON P.id=A.playerId WHERE A.street=4 AND A.actionType='calls'"
    )
    assert cursor.fetchall() == [("p2",)]

    # Catalog applicability control only. Five-card Stud has no seventh street.
    cursor.execute("UPDATE Gametypes SET category='5_studhi'")
    assert analytics_definitions.run_definition(fresh_db, definition).rows == []


def test_s10_holdem_final_call_is_not_a_stud_call(fresh_db, legacy_config, tmp_path):
    actions = [
        "d dh p1 AsAd",
        "d dh p2 KsKd",
        "p2 cc",
        "p1 cc",
        "d db 2c3c4c",
        "p1 cc",
        "p2 cc",
        "d db 5h",
        "p1 cc",
        "p2 cc",
        "d db 9s",
        "p1 cbr 2",
        "p2 cc",
        "p1 sm -",
        "p2 sm -",
    ]
    raw = (
        'variant = "NT"\nantes = [0, 0]\nblinds_or_straddles = [1, 2]\nmin_bet = 2\n'
        f"starting_stacks = [100, 100]\nwinnings = [8, 0]\nactions = {actions!r}\n"
    )
    path = tmp_path / "holdem-control.phh"
    path.write_text(raw, encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT P.name, A.street FROM HandsActions A JOIN Players P ON P.id=A.playerId "
        "WHERE A.street=3 AND A.actionType='calls'"
    )
    assert cursor.fetchall() == [("p2", 3)]
    definition = analytics_definitions.load_default_registry().resolve("stud7_final_street_call_win_frequency_v1")
    assert analytics_definitions.run_definition(fresh_db, definition).rows == []
