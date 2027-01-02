"""Unknown pre-action rights must survive postflop statistic calculation."""

from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy import derived_stats_postflop
from fpdb_3_legacy.cbet_responses import direct_cbet_responses
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.player_situations import enumerate_situations
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_cbet import _multiway_hand
from tests.test_wave2_postflop_raises import _hand


@pytest.mark.parametrize(
    ("index", "player", "chance", "done"),
    [
        (3, "Small", "street1CheckRaiseChanceV2", "street1CheckRaiseDoneV2"),
        (5, "Btn", "street1_3BChance", "street1_3BDone"),
    ],
)
def test_unknown_rights_are_not_measured_as_false(monkeypatch, index, player, chance, done):
    original = derived_stats_postflop.hand_decision_timeline

    def unknown_at_source(hand):
        timeline = original(hand)
        key = ("FLOP", index)
        decisions = dict(timeline.decisions)
        decision = decisions[key]
        decisions[key] = replace(decision, actions=replace(decision.actions, can_raise=None))
        return replace(timeline, decisions=decisions)

    monkeypatch.setattr(derived_stats_postflop, "hand_decision_timeline", unknown_at_source)
    _, stats = _parsed_stats(_hand())
    assert stats.handsplayers[player][chance] is None
    assert stats.handsplayers[player][done] is None


def test_unknown_four_bet_rights_are_not_a_negative(monkeypatch):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: folds
Btn: raises $0.80 to $2.00
Small: folds
Uncalled bet ($0.80) returned to Btn
Btn collected $3.30 from pot"""
    original = derived_stats_postflop.hand_decision_timeline

    def unknown_at_source(hand):
        timeline = original(hand)
        decisions = dict(timeline.decisions)
        key = ("FLOP", 6)
        decision = decisions[key]
        decisions[key] = replace(decision, actions=replace(decision.actions, can_raise=None))
        return replace(timeline, decisions=decisions)

    monkeypatch.setattr(derived_stats_postflop, "hand_decision_timeline", unknown_at_source)
    _, stats = _parsed_stats(_hand(line=line, total="3.30", winner="Btn"))
    assert stats.handsplayers["Small"]["street1_4BChance"] is None
    assert stats.handsplayers["Small"]["street1_4BDone"] is None


@pytest.mark.parametrize(
    ("tail", "expected"),
    [
        ([("A", "folds", 0)], [("A", "folds", 0)]),
        ([("A", "calls", 4), ("B", "folds", 0)], [("A", "calls", 4), ("B", "folds", 0)]),
        ([("A", "raises", 12), ("B", "folds", 0)], [("A", "raises", 12)]),
        ([("A", "calls", 4), ("B", "raises", 12), ("C", "folds", 0), ("A", "folds", 0)],
         [("A", "calls", 4), ("B", "raises", 12)]),
        ([("A", "raises", 12), ("PFR", "raises", 20)], [("A", "raises", 12)]),
    ],
)
def test_direct_response_stops_at_the_first_intervening_wager(tail, expected):
    actions = [("A", "checks", 0), ("PFR", "bets", 4), *tail]
    assert list(direct_cbet_responses(actions, 1)) == expected


def test_all_in_raiser_does_not_remove_other_live_responder():
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20 and is all-in
Big: calls $1.20
Btn: folds
Big collected $2.90 from pot"""
    _, stats = _parsed_stats(_hand(small_stack="1.50", line=line, total="2.90", winner="Big"))
    assert stats.handsplayers["Btn"]["street1_3BChance"] is True
    assert stats.handsplayers["Btn"]["street1_3BDone"] is False


@pytest.mark.parametrize(("stack", "eligible"), [("1.49", False), ("1.50", False), ("1.60", True), ("10", True)])
def test_call_only_and_short_raise_stacks_facing_postflop_raise(stack, eligible):
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: calls $1.20
Btn: calls $0.80
*** TURN *** [2s 7d 9c] [Jh]
Small: checks
Big: checks
Btn: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Big: checks
Btn: checks
Small collected $3.70 from pot"""
    history = _hand(line=line, total="3.70", winner="Small").replace(
        "Seat 3: Big ($10", f"Seat 3: Big (${stack}"
    )
    if stack == "1.49":
        history = history.replace("Big: calls $1.20", "Big: calls $1.19 and is all-in")
    elif stack == "1.50":
        history = history.replace("Big: calls $1.20", "Big: calls $1.20 and is all-in")
    if stack in {"1.49", "1.50"}:
        history = history.replace("Small: checks\nBig: checks\nBtn: checks", "Small: checks\nBtn: checks")
    _, stats = _parsed_stats(history)
    assert stats.handsplayers["Big"]["street1_3BChance"] is eligible
    assert stats.handsplayers["Big"]["street1_3BDone"] is False


def test_public_squeeze_four_bet_hand_has_no_postflop_decision():
    path = (Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop/"
            "NLHE-6max-USD-0.05-0.10-200912.Allin-pre.txt")
    body = path.read_text(encoding="utf-8-sig", errors="replace")
    hand_text = next("PokerStars Game #" + part for part in body.split("PokerStars Game #")[1:]
                     if part.startswith("37165169101:"))
    hand, stats = _parsed_stats(hand_text)
    seats = {p[1]: p[0] for p in hand.players}
    situations = {s.action_no: s for s in enumerate_situations(hand, stats.getHandsPlayers(), stats.getHandsActions())}
    squeeze, four_bet, fold = (situations[n] for n in (7, 9, 10))
    assert (seats[squeeze.player], seats[squeeze.facing_player], squeeze.facing_amount) == (3, 5, 65)
    assert "squeeze" in squeeze.labels
    assert (seats[four_bet.player], seats[four_bet.facing_player], four_bet.facing_amount) == (5, 3, 150)
    assert "facing_3bet" in four_bet.labels
    assert (seats[fold.player], seats[fold.facing_player], fold.facing_amount) == (6, 5, 500)
    assert "facing_4bet" in fold.labels
    assert not any(s.street > 0 for s in situations.values())
    assert all(not hp.get("foldToStreet1CBChance") for hp in stats.handsplayers.values())


def test_native_pot_limit_raise_rights_remain_unknown_without_policy():
    history = _hand().replace("Hold'em No Limit", "Omaha Pot Limit").replace(
        "Dealt to Btn [4c 8h]", "Dealt to Btn [4c 8h 5d 6d]"
    )
    _, stats = _parsed_stats(history)
    assert stats.handsplayers["Btn"]["street1_3BChance"] is None
    assert stats.handsplayers["Btn"]["street1_3BDone"] is None


def test_native_pot_limit_unknown_survives_sql_and_cache_rebuild(tmp_path, monkeypatch):
    monkeypatch.setattr(derived_stats_postflop, "resolve_pot_limit_policy", lambda _hand: None)
    history = _hand().replace("Hold'em No Limit", "Omaha Pot Limit").replace(
        "Dealt to Btn [4c 8h]", "Dealt to Btn [4c 8h 5d 6d]"
    )
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    path = tmp_path / "synthetic.txt"
    path.write_text(history, encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db

    def verify():
        cursor = db.get_cursor()
        # PositionsCache does not retain these postflop 3-bet counters.
        for query in (
            "SELECT t.street1_3BChance, t.street1_3BDone FROM HandsPlayers t "
            "JOIN Players p ON p.id = t.playerId WHERE p.name = 'Btn'",
            "SELECT t.street1_3BChance, t.street1_3BDone FROM HudCache t "
            "JOIN Players p ON p.id = t.playerId WHERE p.name = 'Btn'",
        ):
            cursor.execute(query)
            assert cursor.fetchone() == (None, None)

    try:
        add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 1
        verify()
        for table in ("HudCache", "PositionsCache"):
            db.rebuild_cache(None, None, table)
        verify()
    finally:
        importer.close()
        db.disconnect()
    db = Database(config)
    try:
        verify()
    finally:
        db.disconnect()


def test_future_board_and_turn_actions_do_not_change_flop_responses():
    original = _multiway_hand("call")
    changed = original.replace("[Jh]", "[Jd]").replace("[2s 7d 9c Jh]", "[2s 7d 9c Jd]")
    changed = changed.replace("[Qs]", "[Qh]").replace("[2s 7d 9c Jh Qs]", "[2s 7d 9c Jd Qh]")
    changed = changed.replace(
        "*** TURN *** [2s 7d 9c] [Jd]\nSmall: checks\nBtn: checks",
        "*** TURN *** [2s 7d 9c] [Jd]\nSmall: bets $0.40\nBtn: calls $0.40",
    )

    def flop_projection(history):
        hand, stats = _parsed_stats(history)
        situations = enumerate_situations(hand, stats.getHandsPlayers(), stats.getHandsActions())
        return [
            (s.action_no, s.player, s.facing_action, s.facing_player, s.facing_amount, s.labels)
            for s in situations if s.street == 1
        ], {
            player: tuple(values.get(key) for key in
                          ("foldToStreet1CBChance", "foldToStreet1CBDone", "enum_f_cbet_action"))
            for player, values in stats.handsplayers.items()
        }

    assert flop_projection(original) == flop_projection(changed)


def test_donk_and_call_do_not_transfer_the_continuation_bet_chain():
    prefix = _multiway_hand("call").split("*** FLOP ***")[0]
    history = prefix + """*** FLOP *** [2s 7d 9c]
Small: bets $0.40
Big: calls $0.40
Btn: calls $0.40
*** TURN *** [2s 7d 9c] [Jh]
Small: bets $0.80
Big: calls $0.80
Btn: folds
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Big: checks
Big collected $4.50 from pot
*** SUMMARY ***
Total pot $4.50 | Rake $0
Board [2s 7d 9c Jh Qs]
"""
    hand, stats = _parsed_stats(history)
    assert not stats.handsplayers["Small"].get("street2CBChance", False)
    assert stats.handsplayers["Big"].get("enum_t_cbet_action", "N") == "N"
    situations = enumerate_situations(hand, stats.getHandsPlayers(), stats.getHandsActions())
    assert not any("facing_cbet" in s.labels for s in situations if s.street == 2)
