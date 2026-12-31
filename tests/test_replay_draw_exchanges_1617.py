"""Draw exchanges, stand pat and seat order when stepping through an A-5 hand (#1617).

Both native A-5 Triple Draw histories of #1557 are imported into a disposable
SQLite store and replayed. Every exchange keeps its own replay step, anchored
by round, actor and source action, and the betting sequence of the historical
#1571 baseline is left as it was.
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.replay_context import STEP_ACTION, ReplayContexts, replay_handsplayers
from fpdb_3_legacy.replay_draw_exchanges import (
    STATUS_DRAW,
    STATUS_PAT,
    STATUS_RECORDED_ZERO,
    STATUS_UNKNOWN,
    STATUS_UNRECORDED,
    exchange_for_action,
    exchange_support,
    hand_exchanges,
    read_count,
)
from fpdb_3_legacy.replay_history import replay_history_entries
from fpdb_3_legacy.replay_labels import exchange_label
from fpdb_3_legacy.replay_render import build_replay_model, frame_from_state

ROOT = Path(__file__).resolve().parents[1]
KINGSCLUB = ROOT / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"
MERGE = ROOT / "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"
BETTING = {"checks", "bets", "calls", "raises", "folds"}
DRAW_STREETS = {"DRAWONE", "DRAWTWO", "DRAWTHREE"}


def _import(importer, fresh_db, legacy_config, tmp_path, source: Path, site: str, text: str | None = None):
    copy_path = tmp_path / source.name
    if text is None:
        shutil.copy(source, copy_path)
    else:
        copy_path.write_text(text, encoding="utf-8")
    importer.addImportFile(str(copy_path), site)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id DESC LIMIT 1")
    ((hand_id,),) = cursor.fetchall()
    return hand_factory(hand_id, legacy_config, fresh_db)


def _model(hand):
    return build_replay_model(hand, info="")


def _exchange_rows(model):
    return [
        (exchange.round, exchange.actor, exchange.status, exchange.count, exchange.action_no)
        for exchange in hand_exchanges(model.states)
    ]


def _badges(hand, state):
    return {player.name: player.draw_badge for player in frame_from_state(hand, state).players if player.draw_badge}


def _betting(model):
    return [
        (step.action_street, step.actor, step.action)
        for step in model.steps
        if step.kind == STEP_ACTION and step.action_street in DRAW_STREETS and step.action in BETTING
    ]


def _frame_before(model, action_no):
    """The frame a seek to ``action_no`` shows: every earlier action applied, not this one."""
    return max(index for index, step in enumerate(model.steps) if step.actions_applied == action_no - 1)


@pytest.fixture
def kingsclub(importer, fresh_db, legacy_config, tmp_path):
    return _import(importer, fresh_db, legacy_config, tmp_path, KINGSCLUB, "KingsClub")


@pytest.fixture
def merge(importer, fresh_db, legacy_config, tmp_path):
    return _import(importer, fresh_db, legacy_config, tmp_path, MERGE, "Merge")


def test_kingsclub_exchanges_are_anchored_by_round_actor_and_action(kingsclub):
    model = _model(kingsclub)
    assert exchange_support(kingsclub) is None
    assert _exchange_rows(model) == [
        (1, "Player2", STATUS_DRAW, 2, 17),
        (1, "Player3", STATUS_PAT, 0, 18),
        (1, "Hero", STATUS_DRAW, 1, 19),
        (2, "Player2", STATUS_DRAW, 1, 24),
        (2, "Player3", STATUS_PAT, 0, 25),
        (2, "Hero", STATUS_DRAW, 1, 26),
        (3, "Player3", STATUS_DRAW, 1, 32),
        (3, "Hero", STATUS_PAT, 0, 33),
    ]
    # Each exchange is its own replay step, numbered as HandsActions numbers it.
    for exchange in hand_exchanges(model.states):
        (step,) = [
            step for step in model.steps if step.kind == STEP_ACTION and step.actions_applied == exchange.action_no
        ]
        assert (step.action_street, step.actor) == (exchange.street, exchange.actor)
        assert step.action in {"discards", "stands pat"}
    # Round 1 in order: Player2 D2, Player3 PAT, Hero D1.
    first = [
        index
        for index, step in enumerate(model.steps)
        if step.actions_applied in (17, 18, 19) and step.kind == STEP_ACTION
    ]
    assert [_badges(kingsclub, model.states[index]) for index in first] == [
        {"Player2": "D2"},
        {"Player2": "D2", "Player3": "PAT"},
        {"Player2": "D2", "Player3": "PAT", "Hero": "D1"},
    ]
    # Round 3: Player3 D1 then Hero PAT, then check, bet and fold.
    third = [step for step in model.steps if step.street == "DRAWTHREE" and step.kind == STEP_ACTION]
    assert [(step.actor, step.action) for step in third] == [
        ("Player3", "discards"),
        ("Hero", "stands pat"),
        ("Player3", "checks"),
        ("Hero", "bets"),
        ("Player3", "folds"),
    ]


def test_kingsclub_seek_before_the_fold_shows_the_bet_and_no_fold(kingsclub):
    model = _model(kingsclub)
    index = _frame_before(model, 36)
    frame = frame_from_state(kingsclub, model.states[index])
    players = {player.name: player for player in frame.players}
    assert model.steps[index].actor == "Hero" and model.steps[index].action == "bets"
    assert players["Hero"].action == "bets" and players["Hero"].justacted
    assert players["Player3"].action == "checks"
    assert not model.states[index].players["Player3"].folded
    assert _badges(kingsclub, model.states[index]) == {"Player3": "D1", "Hero": "PAT"}
    # The exchange keeps the Hero's real hand on screen, the result frame too.
    assert players["Hero"].holecards == ["2d", "Ah", "4s", "5s", "6h"]
    final = {player.name: player for player in frame_from_state(kingsclub, model.states[-1]).players}
    assert final["Hero"].holecards == ["2d", "Ah", "4s", "5s", "6h"]


def test_kingsclub_hero_cards_follow_each_exchange(kingsclub):
    model = _model(kingsclub)
    hero = [exchange for exchange in hand_exchanges(model.states) if exchange.actor == "Hero"]
    assert [(exchange.discarded, exchange.replacements) for exchange in hero] == [
        (("Jd",), ("As",)),
        (("As",), ("6h",)),
        ((), ()),
    ]
    assert hero[2].kept == ("2d", "Ah", "4s", "5s", "6h")
    # Opponents' cards are never read: counts only.
    assert all(
        not exchange.discarded and not exchange.replacements
        for exchange in hand_exchanges(model.states)
        if exchange.actor != "Hero"
    )
    texts = [entry.text for entry in replay_history_entries(model.states, "USD")]
    assert "Player2: discards 2" in texts
    assert "Player3: stands pat" in texts
    assert "Hero: discards 1 [Jd] → [As]" in texts
    hidden = [
        entry.text for entry in replay_history_entries(model.states, "USD", shows_cards=lambda name: name != "Hero")
    ]
    assert "Hero: discards 1" in hidden and not any("[Jd]" in text for text in hidden)


def test_betting_sequence_and_badges_never_become_wagering_opportunities(kingsclub, merge):
    """The 20 historical betting actions keep their order; the 14 exchanges are not decisions."""
    total_exchanges = total_betting = 0
    for hand in (kingsclub, merge):
        model = _model(hand)
        total_exchanges += len([row for row in _exchange_rows(model) if row[4] is not None])
        total_betting += len(_betting(model))
        contexts = ReplayContexts(hand, model.states, model.steps, replay_handsplayers(hand), None).all()
        for context in contexts:
            if context.next_action is not None and context.next_action.kind == "draw":
                assert context.decision is None
    assert (total_exchanges, total_betting) == (14, 20)
    assert _betting(_model(kingsclub))[:4] == [
        ("DRAWONE", "Player2", "checks"),
        ("DRAWONE", "Player3", "bets"),
        ("DRAWONE", "Hero", "calls"),
        ("DRAWONE", "Player2", "calls"),
    ]


def test_merge_recorded_zero_is_not_a_pat(merge):
    model = _model(merge)
    assert _exchange_rows(model) == [
        (1, "Player3", STATUS_DRAW, 1, 7),
        (1, "Hero", STATUS_DRAW, 2, 8),
        (2, "Player3", STATUS_DRAW, 1, 11),
        (2, "Hero", STATUS_DRAW, 1, 12),
        (3, "Player3", STATUS_RECORDED_ZERO, 0, 16),
        (3, "Hero", STATUS_DRAW, 1, 17),
    ]
    zero = [exchange for exchange in hand_exchanges(model.states) if exchange.status == STATUS_RECORDED_ZERO]
    assert [exchange.badge for exchange in zero] == ["D0"]
    assert not zero[0].certain
    texts = [entry.text for entry in replay_history_entries(model.states, "USD")]
    assert "Player3: draws 0 (recorded, pat not stated)" in texts
    assert not any(text.startswith("Player3: stands pat") for text in texts)
    assert "Hero: discards 2 [Td Js] → [Ad 9s]" in texts


def test_merge_deleted_exchange_shows_uncertainty(importer, fresh_db, legacy_config, tmp_path):
    text = MERGE.read_text(encoding="utf-8")
    deleted = text.replace('\t\t<event sequence="16" type="DRAW" timestamp="1304457319171" player="3" text="0"/>\n', "")
    assert deleted != text
    hand = _import(importer, fresh_db, legacy_config, tmp_path, MERGE, "Merge", deleted)
    model = _model(hand)
    third = [row for row in _exchange_rows(model) if row[0] == 3]
    assert third == [(3, "Hero", STATUS_DRAW, 1, 16), (3, "Player3", STATUS_UNRECORDED, None, None)]
    (missing,) = [exchange for exchange in hand_exchanges(model.states) if exchange.status == STATUS_UNRECORDED]
    assert missing.badge == "D?" and missing.status != STATUS_PAT
    texts = [entry.text for entry in replay_history_entries(model.states, "USD")]
    assert "Player3: no draw recorded" in texts
    # The uncertainty appears only once the round's exchange is over: not on the Hero's draw.
    hero_draw = next(i for i, step in enumerate(model.steps) if step.actions_applied == 16 and step.kind == STEP_ACTION)
    assert _badges(hand, model.states[hero_draw]) == {"Hero": "D1"}
    assert _badges(hand, model.states[hero_draw + 1]) == {"Hero": "D1", "Player3": "D?"}


def test_future_showdown_cards_do_not_change_earlier_frames(merge):
    model = _model(merge)
    mutated = copy.copy(merge)
    mutated.holecards = copy.deepcopy(merge.holecards)
    for street, players in mutated.holecards.items():
        if "Player3" in players and street == "DRAWTHREE":
            players["Player3"] = [[], ["As", "2c", "3d", "4h", "5s"]]
    changed = _model(mutated)
    assert len(changed.states) == len(model.states)
    for index in range(len(model.states) - 1):
        assert frame_from_state(mutated, changed.states[index]) == frame_from_state(merge, model.states[index]), index
    assert hand_exchanges(changed.states) == hand_exchanges(model.states)
    before = [entry for entry in replay_history_entries(model.states, "USD") if entry.index < len(model.states) - 1]
    after = [entry for entry in replay_history_entries(changed.states, "USD") if entry.index < len(model.states) - 1]
    assert before == after


def test_parsed_hand_and_sqlite_reload_agree(kingsclub, legacy_config, tmp_path):
    path = tmp_path / "parsed.txt"
    shutil.copy(KINGSCLUB, path)
    (parsed,) = KingsClub(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert _exchange_rows(_model(parsed)) == _exchange_rows(_model(kingsclub))
    assert _betting(_model(parsed)) == _betting(_model(kingsclub))


def test_direct_seek_matches_linear_playback(kingsclub):
    model = _model(kingsclub)
    linear = [frame_from_state(kingsclub, state) for state in model.states]
    for index in (39, 21, 0, 41, 36, 19):
        assert frame_from_state(kingsclub, model.states[index]) == linear[index]
    # A rebuilt model (as after a reload) gives the same frames.
    rebuilt = _model(kingsclub)
    assert [frame_from_state(kingsclub, state) for state in rebuilt.states] == linear


def test_non_draw_control_and_unsupported_draw_formats_keep_the_plain_replay():
    assert exchange_support(SimpleNamespace(gametype={"base": "hold", "category": "holdem"})) == "not_draw"
    assert exchange_support(SimpleNamespace(gametype={"base": "draw", "category": "fivedraw"})) == (
        "unsupported_variant:fivedraw"
    )
    assert exchange_support(SimpleNamespace(gametype={"base": "draw", "category": "a5_1draw"})) == (
        "unsupported_variant:a5_1draw"
    )
    assert (
        exchange_support(SimpleNamespace(gametype={"base": "draw", "category": "a5_3draw"}, drawBoardStreets={"x": 1}))
        == "unsupported_variant:a5_3draw"
    )


def test_read_count_never_infers_a_pat():
    assert read_count(("p", "stands pat")) == (STATUS_PAT, 0)
    assert read_count(("p", "discards", 0)) == (STATUS_RECORDED_ZERO, 0)
    assert read_count(("p", "discards", "2")) == (STATUS_DRAW, 2)
    assert read_count(("p", "discards", "x")) == (STATUS_UNKNOWN, None)
    assert read_count(("p", "discards")) == (STATUS_UNKNOWN, None)


@pytest.mark.parametrize("value", [True, False, 2.5, 2.0, "2.5", "-1", "２", "x", None])
def test_read_count_rejects_non_integer_evidence(value):
    assert read_count(("p", "discards", value)) == (STATUS_UNKNOWN, None)


def test_read_count_accepts_exact_decimal_counts():
    from decimal import Decimal

    assert read_count(("p", "discards", Decimal("2.00"))) == (STATUS_DRAW, 2)
    assert read_count(("p", "discards", Decimal("2.5"))) == (STATUS_UNKNOWN, None)
    assert read_count(("p", "discards", Decimal("NaN"))) == (STATUS_UNKNOWN, None)
    assert read_count(("p", "discards", Decimal("Infinity"))) == (STATUS_UNKNOWN, None)
    assert read_count(("p", "discards", Decimal(0))) == (STATUS_RECORDED_ZERO, 0)
    assert read_count(("p", "calls", 2)) == (STATUS_UNKNOWN, None)
    assert read_count(()) == (STATUS_UNKNOWN, None)


def test_conflicting_cards_fall_back_to_the_count():
    hand = SimpleNamespace(gametype={"base": "draw", "category": "a5_3draw"}, handid="1")
    before = ["2d", "Ah", "Jd", "4s", "5s"]
    after = ["2d", "Ah", "4s", "5s", "As"]
    # The source says two cards, the frames show one: keep the count, drop the cards.
    exchange = exchange_for_action(hand, "DRAWONE", ("Hero", "discards", 2), 5, 7, before, after)
    assert (exchange.status, exchange.count, exchange.discarded, exchange.replacements) == (STATUS_DRAW, 2, (), ())
    # Hidden cards on either side: count only.
    hidden = exchange_for_action(hand, "DRAWONE", ("Hero", "discards", 1), 5, 7, ["0x"] * 5, after)
    assert (hidden.count, hidden.discarded) == (1, ())
    # A pat whose cards change is not reported with cards.
    pat = exchange_for_action(hand, "DRAWONE", ("Hero", "stands pat"), 5, 7, before, after)
    assert (pat.status, pat.kept) == (STATUS_PAT, ())
    assert exchange_label(pat) == "stands pat"


def test_stand_pat_clears_an_earlier_discard_count(kingsclub):
    model = _model(kingsclub)
    pat = next(i for i, step in enumerate(model.steps) if step.actions_applied == 33 and step.kind == STEP_ACTION)
    hero = model.states[pat].players["Hero"]
    assert hero.action == "stands pat" and hero.discardCount == 0 and hero.discardCards == []


def test_replayer_widget_builds_the_same_model(kingsclub):
    replayer = GuiReplayer.__new__(GuiReplayer)
    replayer._format_hand_info = lambda hand: ""
    model = replayer._build_replay_model(kingsclub)
    assert _exchange_rows(model) == _exchange_rows(_model(kingsclub))


def test_exchange_words_are_translated_in_french(monkeypatch):
    from fpdb_3_legacy import i18n_compile

    messages = i18n_compile.parse_po(ROOT / "locale" / "fpdb-fr_FR.po")
    monkeypatch.setattr("builtins._", lambda text: messages.get(text, text), raising=False)
    words = {
        status: exchange_label(SimpleNamespace(status=status, count=count))
        for status, count in (
            (STATUS_PAT, 0),
            (STATUS_DRAW, 2),
            (STATUS_RECORDED_ZERO, 0),
            (STATUS_UNKNOWN, None),
            (STATUS_UNRECORDED, None),
        )
    }
    assert words == {
        STATUS_PAT: "reste servi",
        STATUS_DRAW: "jette 2",
        STATUS_RECORDED_ZERO: "tire 0 (enregistré, servi non indiqué)",
        STATUS_UNKNOWN: "tire un nombre inconnu de cartes",
        STATUS_UNRECORDED: "aucun tirage enregistré",
    }


def _slots(hand, model, action_no):
    index = next(i for i, s in enumerate(model.steps) if s.kind == STEP_ACTION and s.actions_applied == action_no)
    return {p.name: p.replaced_slots for p in frame_from_state(hand, model.states[index]).players if p.replaced_slots}


def test_drawn_cards_land_in_the_slots_the_frame_shows(kingsclub, merge):
    model = _model(kingsclub)
    assert _slots(kingsclub, model, 17) == {"Player2": (3, 4)}  # two backs: the last two slots
    assert _slots(kingsclub, model, 18) == {}  # a pat draws nothing
    assert _slots(kingsclub, model, 19) == {"Hero": (4,)}  # the As, where the hand shows it
    assert _slots(kingsclub, model, 20) == {}  # betting: nothing arrives
    merge_model = _model(merge)
    assert _slots(merge, merge_model, 8) == {"Hero": (2, 4)}  # Ad and 9s
    assert _slots(merge, merge_model, 16) == {}  # a recorded zero draws nothing
