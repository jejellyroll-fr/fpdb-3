"""Draw exchanges for 2-7 Triple Draw, 2-7 Single Draw and Badugi (#1617, second slice).

Native histories from KingsClub, PokerStars, Full Tilt and Merge go through a
disposable SQLite store. Each format declares its hand size and its number of
draws; any other Draw format keeps the plain replay and says why.
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.replay_context import STEP_ACTION, ReplayContexts, replay_handsplayers
from fpdb_3_legacy.replay_draw_exchanges import (
    STATUS_DRAW,
    STATUS_PAT,
    STATUS_UNKNOWN,
    SUPPORTED_DRAW_FORMATS,
    exchange_support,
    hand_exchanges,
    read_count,
)
from fpdb_3_legacy.replay_history import replay_history_entries
from fpdb_3_legacy.replay_render import build_replay_model, frame_from_state

FILES = Path(__file__).resolve().parents[1] / "regression-test-files/cash"
TRIPLE_27 = FILES / "KingsClub/Draw/2-7 Triple Draw Lowball-FL-USD-40-80-202101.txt"
TRIPLE_27_SHOWDOWN = FILES / "KingsClub/Draw/2-7 Triple Draw Lowball-FL-USD-44-88-202012.rake.txt"
BADUGI_KC = FILES / "KingsClub/Draw/Badugi-Limit-USD-30-60-202010.txt"
SINGLE_27_ALL_IN = FILES / "KingsClub/Draw/NL-2-7-SD-USD-25-50-202108.1.RIT.txt"
SINGLE_27_FTP = FILES / "FTP/Draw/1-Draw-NL-USD-0.10-0.20-201103.txt"
BADUGI_STARS = FILES / "Stars/Draw/Badugi-USD-0.25-0.50-201009.txt"
BADUGI_MERGE = FILES / "Merge/Draw/Badugi-PL-USD-0.05-0.10-201101.Sample.txt"


def _hands(importer, fresh_db, legacy_config, tmp_path, source: Path, site: str):
    path = tmp_path / source.name
    shutil.copy(source, path)
    importer.addImportFile(str(path), site)
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return [hand_factory(hand_id, legacy_config, fresh_db) for (hand_id,) in cursor.fetchall()]


def _rows(hand):
    model = build_replay_model(hand, info="")
    return [
        (exchange.round, exchange.actor, exchange.status, exchange.count, exchange.action_no)
        for exchange in hand_exchanges(model.states)
    ]


@pytest.fixture
def load(importer, fresh_db, legacy_config, tmp_path):
    def run(source: Path, site: str):
        return _hands(importer, fresh_db, legacy_config, tmp_path, source, site)

    return run


def test_formats_declare_hand_size_and_draw_count():
    assert SUPPORTED_DRAW_FORMATS == {
        "a5_3draw": (5, 3),
        "27_3draw": (5, 3),
        "27_1draw": (5, 1),
        "badugi": (4, 3),
    }
    for category in ("fivedraw", "a5_1draw", "badacey", "badeucey", "27_razz"):
        hand = SimpleNamespace(gametype={"base": "draw", "category": category})
        assert exchange_support(hand) == f"unsupported_variant:{category}"
    drawmaha = SimpleNamespace(gametype={"base": "draw", "category": "27_3draw"}, drawBoardStreets={"DRAWONE": "FLOP"})
    assert exchange_support(drawmaha) == "unsupported_variant:27_3draw"


def test_a_draw_beyond_the_format_round_limit_is_not_modelled():
    single = SimpleNamespace(
        gametype={"base": "draw", "category": "27_1draw"},
        actions={"DRAWONE": [("a", "discards", 1)], "DRAWTWO": [("a", "discards", 1)]},
    )
    assert exchange_support(single) == "round_limit_exceeded:27_1draw"
    single.actions["DRAWTWO"] = []
    assert exchange_support(single) is None


def test_a_count_larger_than_the_hand_is_unknown():
    assert read_count(("p", "discards", 4), 4) == (STATUS_DRAW, 4)
    assert read_count(("p", "discards", 5), 4) == (STATUS_UNKNOWN, None)
    assert read_count(("p", "discards", 5), 5) == (STATUS_DRAW, 5)


def test_27_triple_draw_exchanges_and_hero_cards(load):
    (hand,) = load(TRIPLE_27, "KingsClub")
    assert exchange_support(hand) is None
    assert _rows(hand) == [
        (1, "Hero", STATUS_DRAW, 2, 5),
        (1, "Player0", STATUS_DRAW, 2, 6),
        (2, "Hero", STATUS_DRAW, 1, 10),
        (2, "Player0", STATUS_PAT, 0, 11),
        (3, "Hero", STATUS_PAT, 0, 16),
        (3, "Player0", STATUS_PAT, 0, 17),
    ]
    model = build_replay_model(hand, info="")
    hero = [exchange for exchange in hand_exchanges(model.states) if exchange.actor == "Hero"]
    assert [(exchange.discarded, exchange.replacements) for exchange in hero[:2]] == [
        (("Ts", "Jh"), ("3c", "6c")),
        (("6c",), ("2c",)),
    ]
    # The Hero stood pat on the last draw and keeps the hand on the result frame.
    final = {player.name: player for player in frame_from_state(hand, model.states[-1]).players}
    assert final["Hero"].holecards == ["3c", "8h", "2c", "4c", "6h"]


def test_27_triple_draw_pat_marker_is_replaced_by_the_next_draw(load):
    (hand,) = load(TRIPLE_27_SHOWDOWN, "KingsClub")
    model = build_replay_model(hand, info="")
    badges = []
    for state, step in zip(model.states, model.steps):
        if step.kind == STEP_ACTION and step.actor == "Player3" and step.action in {"discards", "stands pat"}:
            player = next(p for p in frame_from_state(hand, state).players if p.name == "Player3")
            badges.append((step.street, player.draw_badge))
    assert badges == [("DRAWONE", "D3"), ("DRAWTWO", "D2"), ("DRAWTHREE", "PAT")]
    # Each new round starts with no marker left from the previous one.
    for state, step in zip(model.states, model.steps):
        if step.kind == "phase" and step.street in {"DRAWTWO", "DRAWTHREE"}:
            assert not any(p.draw_badge for p in frame_from_state(hand, state).players)


def test_future_showdown_cards_do_not_change_earlier_27_frames(load):
    (hand,) = load(TRIPLE_27_SHOWDOWN, "KingsClub")
    model = build_replay_model(hand, info="")
    mutated = copy.copy(hand)
    mutated.holecards = copy.deepcopy(hand.holecards)
    # Only the showdown street carries Player2's real cards.
    assert any(card != "0x" for card in mutated.holecards["DRAWTHREE"]["Player2"][1])
    mutated.holecards["DRAWTHREE"]["Player2"] = [[], ["As", "3s", "4s", "5s", "7d"]]
    changed = build_replay_model(mutated, info="")
    last = len(model.states) - 1
    for index in range(last):
        assert frame_from_state(mutated, changed.states[index]) == frame_from_state(hand, model.states[index]), index
    assert hand_exchanges(changed.states) == hand_exchanges(model.states)
    before = [e for e in replay_history_entries(model.states, "USD") if e.index < last]
    after = [e for e in replay_history_entries(changed.states, "USD") if e.index < last]
    assert before == after


def test_27_single_draw_all_in_players_still_draw_without_a_wager(load):
    (hand,) = load(SINGLE_27_ALL_IN, "KingsClub")
    assert _rows(hand) == [(1, "Player4", STATUS_DRAW, 2, 18), (1, "Player2", STATUS_PAT, 0, 19)]
    model = build_replay_model(hand, info="")
    pat = next(i for i, s in enumerate(model.steps) if s.kind == STEP_ACTION and s.actions_applied == 19)
    players = {p.name: p for p in frame_from_state(hand, model.states[pat]).players}
    assert players["Player4"].allin and players["Player4"].draw_badge == "D2"
    assert players["Player2"].allin and players["Player2"].draw_badge == "PAT"
    contexts = ReplayContexts(hand, model.states, model.steps, replay_handsplayers(hand), None).all()
    assert all(c.decision is None for c in contexts if c.next_action is not None and c.next_action.kind == "draw")
    # No wager follows the all-in exchange.
    assert not [
        s
        for s in model.steps
        if s.kind == STEP_ACTION and s.action_street == "DRAWONE" and s.action not in {"discards", "stands pat"}
    ]


def test_27_single_draw_full_tilt(load):
    (hand,) = load(SINGLE_27_FTP, "Fulltilt")
    assert _rows(hand) == [
        (1, "Wayren", STATUS_DRAW, 1, 13),
        (1, "Sonny090", STATUS_DRAW, 1, 14),
        (1, "Hero", STATUS_DRAW, 2, 15),
    ]
    texts = [entry.text for entry in replay_history_entries(build_replay_model(hand, info="").states, "USD")]
    assert "Hero: discards 2 [Ah Ts] → [Qc 5s]" in texts


def test_badugi_keeps_four_card_hands(load):
    (kingsclub,) = load(BADUGI_KC, "KingsClub")
    assert [row[3] for row in _rows(kingsclub)] == [2, 2, 2, 2, 1, 1]
    assert {row[0] for row in _rows(kingsclub)} == {1, 2, 3}


def test_badugi_merge_hero_exchanges(load):
    (hand,) = load(BADUGI_MERGE, "Merge")
    model = build_replay_model(hand, info="")
    hero = [e for e in hand_exchanges(model.states) if e.actor == "Hero"]
    assert [(e.round, e.count, e.discarded, e.replacements) for e in hero] == [
        (1, 2, ("Jh", "3s"), ("Ah", "6s")),
        (2, 2, ("3h", "6s"), ("Qd", "9d")),
        (3, 2, ("Qd", "9d"), ("7d", "Kc")),
    ]
    assert all(len(e.kept) == 2 for e in hero)


def test_badugi_pokerstars_rounds_and_pats(load):
    hands = load(BADUGI_STARS, "PokerStars")
    assert len(hands) == 4
    first = _rows(hands[0])
    assert len(first) == 13
    assert [(r[0], r[1], r[2]) for r in first if r[2] == STATUS_PAT] == [
        (2, "buddyboy3399", STATUS_PAT),
        (3, "Scorpio2000", STATUS_PAT),
        (3, "buddyboy3399", STATUS_PAT),
    ]
    for hand in hands:
        assert exchange_support(hand) is None
        assert all(row[0] <= 3 and 0 <= (row[3] or 0) <= 4 for row in _rows(hand))


def test_parsed_27_hand_and_sqlite_reload_agree(load, legacy_config, tmp_path):
    (stored,) = load(TRIPLE_27_SHOWDOWN, "KingsClub")
    path = tmp_path / "parsed.txt"
    shutil.copy(TRIPLE_27_SHOWDOWN, path)
    (parsed,) = KingsClub(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert _rows(parsed) == _rows(stored)
