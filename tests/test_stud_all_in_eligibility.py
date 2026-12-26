"""Independent synthetic prefixes for Stud final-street eligibility (M07)."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules
from fpdb_3_legacy.player_situations import decision_contexts, enumerate_situations


def _hand(variant="studhi"):
    return SimpleNamespace(
        handid=501,
        gametype={"category": variant, "type": "ring"},
        actionStreets=["BLINDSANTES", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"],
        board={},
        hero="A",
    )


def _row(number, street, player, action, *, all_in=False, price=0):
    return {
        "actionNo": number,
        "street": street,
        "player": player,
        "actionType": action,
        "allIn": int(all_in),
        "toCall": price,
    }


PLAYERS = {"A": {}, "B": {}, "C": {}}


@pytest.mark.parametrize("variant", ["studhi", "studhilo", "razz", "5_studhi"])
@pytest.mark.parametrize(
    "street,action",
    [
        (-1, "ante"),
        (0, "bringin"),
        (0, "calls"),
        (1, "calls"),
        (2, "calls"),
        (3, "calls"),
    ],
)
def test_m07_prior_all_in_cannot_create_a_later_final_call(variant, street, action):
    # The source contains a contradictory later call. Preserve it as raw evidence
    # but never interpret it as a decision by a player with no remaining chips.
    rows = [
        _row(1, street, "A", action, all_in=True, price=25),
        _row(2, 4, "B", "bets"),
        _row(3, 4, "A", "calls", price=100),
    ]
    situations = enumerate_situations(_hand(variant), PLAYERS, rows)
    assert [(s.player, s.action_no) for s in situations] == ([("A", 1), ("B", 2)] if action == "calls" else [("B", 2)])
    assert [(c.player_id, c.action_no) for c in decision_contexts(_hand(variant), PLAYERS, rows)] == [
        (s.player, s.action_no) for s in situations
    ]
    assert rows[-1]["actionType"] == "calls"


@pytest.mark.parametrize("variant", ["studhi", "studhilo", "razz"])
def test_m07_real_final_call_can_itself_be_all_in(variant):
    rows = [
        _row(1, 3, "A", "calls", price=50),
        _row(2, 4, "B", "bets", all_in=True),
        _row(3, 4, "A", "calls", all_in=True, price=100),
    ]
    decisions = enumerate_situations(_hand(variant), PLAYERS, rows)
    assert [(s.player, s.street, s.response, s.is_all_in) for s in decisions] == [
        ("A", 3, "call", False),
        ("B", 4, "bet", True),
        ("A", 4, "call", True),
    ]


def test_m07_actionless_runout_has_no_invented_final_decision():
    rows = [_row(1, -1, "A", "ante", all_in=True), _row(2, 0, "B", "bringin"), _row(3, 0, "C", "calls", price=25)]
    decisions = enumerate_situations(_hand(), PLAYERS, rows)
    assert [(s.player, s.street) for s in decisions] == [("C", 0)]
    assert not [s for s in decisions if s.street == 4]


def test_m07_does_not_change_board_game_situations():
    rows = [
        _row(1, 0, "A", "calls", all_in=True, price=25),
        _row(2, 4, "B", "bets"),
        _row(3, 4, "A", "calls", price=100),
    ]
    # Preserve the existing public model for unrelated variants, including
    # malformed source records. This change is scoped to Stud.
    decisions = enumerate_situations(_hand("holdem"), PLAYERS, rows)
    assert [(s.player, s.action_no) for s in decisions] == [("A", 1), ("B", 2), ("A", 3)]


def test_m07_ante_all_in_never_emits_a_seventh_street_call():
    rows = [_row(1, -1, "A", "ante", all_in=True), _row(2, 4, "B", "bets"), _row(3, 4, "A", "calls", price=100)]
    assert [(s.player, s.response) for s in enumerate_situations(_hand(), PLAYERS, rows)] == [("B", "bet")]


def test_m07_legal_call_is_independent_of_observed_response():
    # A has already committed every chip. C has only half the price left
    # and may make a genuine short call. No response is needed to ask either
    # question, so the oracle does not infer a right from a recorded call.
    state = FixedLimitRound(
        stacks={"A": Decimal(0), "B": Decimal(100), "C": Decimal(50)},
        commitments={"A": Decimal(0), "B": Decimal(100), "C": Decimal(0)},
        live_price=Decimal(100),
        all_in={"A"},
    )
    rules = FixedLimitRules(bet_size=Decimal(100), max_full_bets=4)
    assert state.decision("A", rules).can_call is False
    assert state.decision("B", rules).can_call is False
    assert state.decision("C", rules).can_call is True
    assert state.decision("C", rules).call_amount == Decimal(50)


def test_m07_missing_all_in_evidence_is_not_assumed():
    rows = [_row(1, 0, "A", "calls", price=25), _row(2, 4, "B", "bets"), _row(3, 4, "A", "calls", price=100)]
    rows[0]["allIn"] = None
    assert [(s.player, s.response) for s in enumerate_situations(_hand(), PLAYERS, rows)] == [
        ("A", "call"),
        ("B", "bet"),
        ("A", "call"),
    ]


@pytest.mark.parametrize("variant", ["studhi", "studhilo", "razz", "5_studhi"])
def test_stud_context_ignores_contradictory_post_all_in_fold(variant):
    rows = [
        _row(1, 0, "A", "calls", all_in=True, price=25),
        _row(2, 1, "A", "folds"),
        _row(3, 1, "B", "bets"),
        _row(4, 1, "C", "calls", price=100),
    ]
    actual = decision_contexts(_hand(variant), PLAYERS, rows)
    clean = decision_contexts(_hand(variant), PLAYERS, [rows[0], rows[2], rows[3]])
    assert actual == clean
    assert actual[-1].active_opponents == ("A", "B")
    assert actual[-1].street_action_index == 1
    assert rows[1]["actionType"] == "folds"


@pytest.mark.parametrize("early_all_in", [False, True])
def test_m07_persisted_stud_runout_and_rebuild(fresh_db, legacy_config, tmp_path, early_all_in):
    from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
    from fpdb_3_legacy.phh_import import import_file
    from tests.test_stud_high_wave1 import _showdown_phh

    path = tmp_path / "synthetic-stud.phh"
    path.write_text(_showdown_phh(early_all_in=early_all_in), encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result

    def final_decisions():
        cursor = fresh_db.get_cursor()
        cursor.execute(
            "SELECT P.name, S.response FROM HandsSituations S JOIN Players P ON P.id=S.playerId "
            "WHERE S.street=4 ORDER BY S.actionNo"
        )
        return cursor.fetchall()

    expected = [] if early_all_in else [("p1", "bet"), ("p2", "raise"), ("p1", "call")]
    assert final_decisions() == expected
    rebuilt = AnalyticsRebuilder(fresh_db, None).run(["situations"])
    assert rebuilt.failed == 0 and rebuilt.rebuilt == 1
    assert final_decisions() == expected


@pytest.mark.parametrize("variant,holes", [("NT", ("AsAd", "KsKd")), ("PO", ("AsAdQhJc", "KsKdTh9d"))])
def test_capture_import_persists_situations_and_strength_for_board_games(
    fresh_db, legacy_config, tmp_path, variant, holes
):
    from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
    from fpdb_3_legacy.phh_import import import_file

    actions = [
        f"d dh p1 {holes[0]}",
        f"d dh p2 {holes[1]}",
        "p2 cc",
        "p1 cc",
        "d db 2c3d4h",
        "p1 cc",
        "p2 cc",
        "d db 5s",
        "p1 cc",
        "p2 cc",
        "d db 9c",
        "p1 cc",
        "p2 cc",
        "p1 sm -",
        "p2 sm -",
    ]
    raw = (
        f'variant = "{variant}"\nantes = [0, 0]\nblinds_or_straddles = [1, 2]\nmin_bet = 2\n'
        f"starting_stacks = [100, 100]\nwinnings = [4, 0]\nactions = {actions!r}\n"
    )
    path = tmp_path / "synthetic-board.phh"
    path.write_text(raw, encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result

    def snapshot():
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT handId, playerId, actionNo, street, response FROM HandsSituations ORDER BY actionNo")
        situations = cursor.fetchall()
        cursor.execute("SELECT COUNT(*) FROM HandStates")
        states = cursor.fetchone()[0]
        return situations, states

    before, states = snapshot()
    assert len(before) == 8
    assert states > 0
    rebuilt = AnalyticsRebuilder(fresh_db, None).run(["situations", "hand_strength"])
    assert rebuilt.failed == 0 and rebuilt.rebuilt == 1
    assert snapshot() == (before, states)


@pytest.mark.parametrize("method", ["insertHandsSituations", "insertHandStates"])
def test_capture_import_rolls_back_if_situation_or_strength_write_fails(
    fresh_db, legacy_config, tmp_path, monkeypatch, method
):
    from fpdb_3_legacy.Hand import Hand
    from fpdb_3_legacy.phh_import import import_file
    from tests.test_stud_high_wave1 import _showdown_phh

    def fail_write(*_args, **_kwargs):
        raise RuntimeError("synthetic write failure")

    monkeypatch.setattr(Hand, method, fail_write)
    path = tmp_path / "rollback.phh"
    path.write_text(_showdown_phh(), encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 0 and result.errors and "synthetic write failure" in result.errors[0]
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT (SELECT COUNT(*) FROM Hands), (SELECT COUNT(*) FROM HandsPlayers), "
        "(SELECT COUNT(*) FROM HandsActions), (SELECT COUNT(*) FROM HandsSituations), "
        "(SELECT COUNT(*) FROM HandStates)"
    )
    assert cursor.fetchone() == (0, 0, 0, 0, 0)


def test_m07_scoped_rebuild_removes_previously_persisted_impossible_decisions(fresh_db, legacy_config, tmp_path):
    from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder, RebuildScope
    from fpdb_3_legacy.phh_import import import_file
    from tests.test_stud_high_wave1 import _showdown_phh

    path = tmp_path / "old-derived-rows.phh"
    path.write_text(_showdown_phh(), encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    # Model a previously persisted contradictory source and derived rows.
    cursor.execute(
        "UPDATE HandsActions SET allIn=1 WHERE street=3 AND actionType='bets' "
        "AND playerId IN (SELECT id FROM Players WHERE name='p1')"
    )
    assert cursor.rowcount == 1
    fresh_db.commit()

    def final_p1_count(table):
        sql = {
            "HandsSituations": "SELECT COUNT(*) FROM HandsSituations S JOIN Players P ON P.id=S.playerId "
            "WHERE S.street=4 AND P.name='p1'",
            "HandsActions": "SELECT COUNT(*) FROM HandsActions S JOIN Players P ON P.id=S.playerId "
            "WHERE S.street=4 AND P.name='p1'",
        }
        cursor.execute(sql[table])
        return cursor.fetchone()[0]

    assert final_p1_count("HandsSituations") == 2
    assert final_p1_count("HandsActions") == 2
    rebuilt = AnalyticsRebuilder(fresh_db, None).run(["situations"], scope=RebuildScope(hand_ids=[hand_id]))
    assert (rebuilt.rebuilt, rebuilt.failed) == (1, 0)
    assert final_p1_count("HandsSituations") == 0
    assert final_p1_count("HandsActions") == 2
