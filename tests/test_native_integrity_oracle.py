"""Tests for the independent source ledger used in native-import QA."""

from pathlib import Path

import pytest
from defusedxml.common import EntitiesForbidden

from tools.native_integrity_oracle import ipoker_ledger, summarize_ipoker  # pylint: disable=import-error

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "regression-test-files/cash/iPoker/Flop/NLHE-6max-USD-0.01-0.02-201111.Spanish.sample.xml"


def test_native_sample_matches_annotated_source():
    # Pin the repository's LF bytes across Git's Windows checkout conversion.
    data = NATIVE.read_bytes().replace(b"\r\n", b"\n")
    assert summarize_ipoker(data) == {
        "sha256": "71096e0be9d700e08cbc87dc0880d372abb04452d3e5c617460618a5b59da639",
        "hands": 1,
        "occupied_seats": 3,
        "actions": 11,
        "decisions": 9,
        "all_in_actions": 0,
        "knockout_children": 0,
        "cashout_fields": 0,
        "cashout_fee_fields": 0,
        "rakeamount_fields": 0,
        "board_award_fields": 0,
    }
    (game,) = ipoker_ledger(data)
    assert game["gamecode"] == "3013573623"
    assert [(p["attributes"]["seat"], p["attributes"]["name"], p["attributes"]["win"]) for p in game["players"]] == [
        ("3", "Player3", "$0"),
        ("6", "Player6", "$0.08"),
        ("10", "Hero", "$0"),
    ]
    assert [r["number"] for r in game["rounds"]] == ["0", "1", "2", "3", "4"]
    assert [[(a["player"], a["type"]) for a in r["actions"]] for r in game["rounds"]] == [
        [("Player6", "1"), ("Hero", "2")],
        [("Player3", "0"), ("Player6", "3"), ("Hero", "4")],
        [("Player6", "4"), ("Hero", "4")],
        [("Player6", "4"), ("Hero", "4")],
        [("Player6", "5"), ("Hero", "0")],
    ]
    assert [(c["attributes"]["type"], c["text"]) for r in game["rounds"] for c in r["cards"]] == [
        ("Pocket", "X X"),
        ("Pocket", "X X"),
        ("Pocket", "H3 CJ"),
        ("Flop", "D10 H7 H6"),
        ("Turn", "C5"),
        ("River", "C10"),
    ]


def test_synthetic_nested_players_and_board_awards_are_scoped_to_each_game():
    # Constructed XML exercises the oracle, not evidence of a native hand.
    data = b"""<root><game gamecode="1"><general><players>
      <player seat="1" name="A &amp; B" win="2" board1win="1" board2win="1" cashout="1" cashout_fee="0.10">
        <knockout winner="C" amount="2"/>
      </player><player seat="2" name="C" win="0"/><player seat="3" name=""/>
      </players></general><round no="1"><action player="A &amp; B" type="5" sum="2"/>
      <cards type="Pocket" player="A &amp; B">AS KS</cards></round></game>
      <game gamecode="2"><general><players><player seat="1" name="C" win="0"/></players></general>
      <round no="0"><action player="C" type="2" sum="1"/></round></game></root>"""
    first, second = ipoker_ledger(data)
    assert len(first["players"]) == 2
    assert first["players"][0]["attributes"]["name"] == "A & B"
    assert first["players"][0]["children"][0]["tag"] == "knockout"
    assert first["rounds"][0]["actions"][0]["player"] == "A & B"
    assert second["players"][0]["attributes"]["seat"] == "1"
    summary = summarize_ipoker(data)
    assert (summary["hands"], summary["occupied_seats"], summary["actions"], summary["decisions"]) == (2, 3, 2, 1)
    assert (summary["knockout_children"], summary["cashout_fields"], summary["cashout_fee_fields"]) == (1, 1, 1)
    assert summary["board_award_fields"] == 2


def test_action_cannot_use_a_player_from_another_game():
    data = b"""<root><game><general><players><player seat="1" name="A"/></players></general></game>
      <game><general><players><player seat="1" name="B"/></players></general>
      <round no="1"><action player="A" type="0"/></round></game></root>"""
    with pytest.raises(ValueError, match="Unknown action player"):
        ipoker_ledger(data)


def test_duplicate_occupied_seat_is_rejected():
    data = b"""<game><general><players><player seat="1" name="A"/>
      <player seat="1" name="B"/></players></general></game>"""
    with pytest.raises(ValueError, match="duplicate occupied seat"):
        ipoker_ledger(data)


def test_entities_are_rejected():
    with pytest.raises(EntitiesForbidden):
        ipoker_ledger(b'<!DOCTYPE root [<!ENTITY x "A">]><root>&x;</root>')


def test_native_ipoker_parser_matches_independent_source_ledger(tmp_path):
    from decimal import Decimal

    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.iPoker.base import iPoker

    (game,) = ipoker_ledger(NATIVE.read_bytes())
    parser = iPoker(Config(file=str(tmp_path / "HUD_config.xml")), in_path=str(NATIVE), autostart=False)
    hand_texts = parser.allHandsAsList()
    assert len(hand_texts) == 1
    hand = parser.processHand(hand_texts[0])

    def amount(raw):
        return Decimal(raw.removeprefix("$"))

    def card(raw):
        rank = "T" if raw[1:] == "10" else raw[1:]
        return rank + raw[0].lower()

    players = [player["attributes"] for player in game["players"]]
    assert [(str(p[0]), p[1], Decimal(p[2])) for p in hand.players] == [
        (p["seat"], p["name"], amount(p["chips"])) for p in players
    ]
    assert hand.collectees == {p["name"]: amount(p["win"]) for p in players}

    streets = {"0": "BLINDSANTES", "1": "PREFLOP", "2": "FLOP", "3": "TURN", "4": "RIVER"}
    verbs = {"0": "folds", "1": "small blind", "2": "big blind", "3": "calls", "4": "checks", "5": "bets"}
    for street in game["rounds"]:
        expected = []
        for action in street["actions"]:
            verb = verbs[action["type"]]
            row = (action["player"], verb)
            if verb in ("small blind", "big blind", "calls", "bets"):
                row += (amount(action["sum"]), False)
            expected.append(row)
        assert hand.actions.get(streets[street["number"]], []) == expected
        if street["number"] in ("2", "3", "4"):
            board = [card(token) for cards in street["cards"] for token in cards["text"].split()]
            assert hand.board[streets[street["number"]]] == board
    pockets = game["rounds"][1]["cards"]
    for pocket in pockets:
        name = pocket["attributes"]["player"]
        tokens = pocket["text"].split()
        expected = ["0x" if token == "X" else card(token) for token in tokens]
        assert hand.holecards["PREFLOP"][name][1] == expected
