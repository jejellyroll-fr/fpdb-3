"""Regression tests for the Stud Hi/Lo showdown frame and its renderer."""

from decimal import Decimal
from types import MethodType, SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QRectF

from fpdb_3_legacy import Card
from fpdb_3_legacy.GuiReplayer import (
    GuiReplayer,
    Player,
    ReplayFrame,
    ReplayPlayer,
    build_replay_layout,
    stud_hilo_winners,
)


@pytest.fixture
def stud_replayer():
    players = [
        ReplayPlayer(
            "Hero", 1, Decimal(0), Decimal("23.30"), "collected", True, ["5s", "6d", "7d", "8s", "4s", "Kd", "5h"]
        ),
        ReplayPlayer(
            "Player5", 5, Decimal(0), Decimal("23.30"), "collected", True, ["2h", "Ac", "As", "7c", "Ks", "4c", "8h"]
        ),
    ]
    hand = SimpleNamespace(
        gametype={"base": "stud", "category": "studhilo"},
        collectees={p.name: p.chips for p in players},
        showdownStrings={},
        winningHand={},
    )
    state = SimpleNamespace(
        players={p.name: p for p in players},
        ended=True,
        street="SEVENTH",
        board={},
        renderBoard=set(),
        newpot=Decimal(0),
        computePots=lambda: [],
    )
    replayer = SimpleNamespace(
        replay_model=SimpleNamespace(hand=hand),
        states=[state],
        stateSlider=SimpleNamespace(value=lambda: 0),
        Heroes="Hero",
        showCards=SimpleNamespace(isChecked=lambda: True),
        currency_code="USD",
        width=lambda: 1600,
        height=lambda: 900,
        cardwidth=70,
        cardheight=100,
        _replay_skin=lambda: None,
    )
    for method in (
        "_normalized_cards",
        "_frame_from_state",
        "_draw_cards",
        "_amount",
        "_active_big_blind",
        "_showdown_result_items",
        "_canvas_width",
        "_canvas_height",
        "_reserved_bottom",
    ):
        setattr(replayer, method, MethodType(getattr(GuiReplayer, method), replayer))
    return replayer


@pytest.mark.parametrize("explicit_cards", [False, True])
def test_showdown_frame_uses_only_the_won_half(stud_replayer, explicit_cards):
    state = stud_replayer.states[0]
    if explicit_cards:
        stud_replayer.replay_model.hand.winningHand = {p.name: p.holecards for p in state.players.values()}

    hero, low_winner = stud_replayer._frame_from_state(state).players

    assert hero.hi_winner and not hero.lo_winner
    assert hero.winning_cards == {"5s", "6d", "7d", "8s", "4s"}
    assert low_winner.lo_winner and not low_winner.hi_winner
    assert low_winner.winning_cards == {"8h", "7c", "4c", "2h", "Ac"}
    assert len(low_winner.winning_cards) == 5
    assert low_winner.is_winner


def test_no_winning_highlights_before_showdown(stud_replayer):
    state = stud_replayer.states[0]
    state.ended = False
    for player in stud_replayer._frame_from_state(state).players:
        assert not player.winning_cards
        assert not player.hi_winner and not player.lo_winner


def test_shared_seventh_card_stays_on_the_table_in_the_replayer():
    private = ["As", "Ah", "Kd", "Qd", "Js", "2c"]
    hand = SimpleNamespace(
        gametype={"base": "stud", "category": "studhi"},
        actionStreets=["BLINDSANTES", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"],
        maxseats=8,
        sharedCard7="8s",
        sharedCard7Players={"Hero"},
        join_holecards=lambda _name, asList=False: [*private, "8s"],
    )

    player = Player(hand, "Hero", 100, 0, hero_name="Hero")

    assert player.holecards == private[:3]
    assert player.streetcards["SIXTH"] == private
    assert player.streetcards["SEVENTH"] == private


def test_replayer_renders_a_shared_seventh_card_for_razz():
    frame = ReplayFrame(
        street="SEVENTH",
        board={"SEVENTH": ["As"]},
        render_board={"SEVENTH"},
        pot=Decimal(0),
        players=[],
        category="razz",
        base="stud",
    )
    draw_cards = Mock()
    from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions

    scene = ReplayScenePainter(SceneOptions(gametype={"base": "stud", "category": "razz"}))
    scene._draw_cards = draw_cards  # pylint: disable=method-assignment  # capture the board cards drawn
    layout = SimpleNamespace(board_rect=QRectF(0, 0, 500, 140), card_height=100)

    scene._draw_board(Mock(), frame, layout)

    assert draw_cards.call_args.args[1] == ["As"]


def test_stud_hilo_winners_are_evaluated_for_each_eligible_pot():
    short = ReplayPlayer("Short", 1, Decimal(0), Decimal(0), "calls", False, ["Ks", "Kh", "Kc", "2d", "4h", "7s", "9c"])
    hero = ReplayPlayer("Hero", 2, Decimal(0), Decimal(0), "calls", False, ["As", "Ah", "Qc", "Jd", "9h", "7c", "4s"])
    deep = ReplayPlayer("Deep", 3, Decimal(0), Decimal(0), "calls", False, ["5s", "6d", "7h", "8c", "4d", "2s", "3c"])

    high, low, cards = stud_hilo_winners(
        [short, hero, deep],
        [(Decimal("10"), {"Short", "Hero"}), (Decimal("10"), {"Hero", "Deep"})],
    )

    assert high == {"Short", "Deep"}
    assert low == {"Deep"}
    assert cards["Short"] == {"Ks", "Kh", "Kc", "9c", "7s"}
    assert cards["Deep"] == {"5s", "6d", "7h", "8c", "4d", "2s", "3c"}


def test_stud_hilo_skips_uncontested_singleton_pots():
    survivor = ReplayPlayer(
        "Survivor",
        1,
        Decimal(0),
        Decimal(0),
        "collected",
        True,
        ["As", "Ah", "Ad", "2c", "3d", "4h", "6s"],
    )

    high, low, cards = stud_hilo_winners(
        [survivor],
        [(Decimal("10"), {"Survivor"})],
    )

    assert high == set()
    assert low == set()
    assert cards == {}


@pytest.mark.parametrize(
    ("hero_cards", "opponent_cards", "low_winners", "hero_highlights"),
    [
        # A scoop can legitimately use all seven cards across its two halves.
        (
            ["As", "Ah", "Ad", "2c", "3d", "4h", "6s"],
            ["Ks", "Kh", "Qc", "Jc", "9c", "8d", "7d"],
            {"Hero"},
            {"As", "Ah", "Ad", "2c", "3d", "4h", "6s"},
        ),
        # A tied low belongs to both players, with only one Ace per low hand.
        (
            ["As", "Ah", "Ad", "2c", "3d", "4h", "6s"],
            ["Ac", "2d", "3c", "4d", "6h", "Kd", "Qh"],
            {"Hero", "Player5"},
            {"As", "Ah", "Ad", "2c", "3d", "4h", "6s"},
        ),
        # Without a qualifying low, the high hand takes the whole pot.
        (
            ["As", "Ah", "Ad", "Tc", "9d", "4h", "6s"],
            ["Ks", "Kh", "Qc", "Jc", "9c", "8d", "7d"],
            set(),
            {"As", "Ah", "Ad", "Tc", "9d"},
        ),
    ],
)
def test_frame_handles_scoops_ties_and_no_low(
    stud_replayer,
    hero_cards,
    opponent_cards,
    low_winners,
    hero_highlights,
):
    state = stud_replayer.states[0]
    state.players["Hero"].holecards = hero_cards
    state.players["Player5"].holecards = opponent_cards
    stud_replayer.replay_model.hand.collectees = {name: Decimal("23.30") for name in {"Hero"} | low_winners}

    players = stud_replayer._frame_from_state(state).players

    assert {p.name for p in players if p.hi_winner} == {"Hero"}
    assert {p.name for p in players if p.lo_winner} == low_winners
    assert players[0].winning_cards == hero_highlights
    assert players[1].winning_cards == ({"Ac", "2d", "3c", "4d", "6h"} if "Player5" in low_winners else set())


@pytest.mark.qt
def test_low_winner_render_highlights_five_cards_and_dims_other_two(stud_replayer, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
    player = stud_replayer._frame_from_state(stud_replayer.states[0]).players[1]
    layout = build_replay_layout(1600, 900, ["Hero", "Player5"], hero_name="Hero")
    # Use card tokens as pixmap sentinels to inspect the actual drawing calls.
    # The sentinels carry the pixmap dimensions the draw sites fit against (#1184).
    sentinels = {}
    for card in player.holecards:
        sentinel = Mock()
        sentinel.width.return_value = 70
        sentinel.height.return_value = 90
        sentinel.token = card
        sentinels[Card.encodeCard(card)] = sentinel
    cards_painter = Mock()
    # The scene painter draws from prepared options, not the widget (#1112).
    from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions

    scene = ReplayScenePainter(
        SceneOptions(
            gametype=stud_replayer.replay_model.hand.gametype,
            heroes=stud_replayer.Heroes,
            show_cards_checked=stud_replayer.showCards.isChecked(),
            currency_code=stud_replayer.currency_code,
            big_blind=stud_replayer._active_big_blind(),
            canvas_width=1600,
            canvas_height=900,
            reserved_bottom=0,
            card_images=sentinels,
            card_width=70,
            card_height=100,
            render_card_width=70,
            render_card_height=100,
        )
    )
    real_draw_cards = scene._draw_cards
    scene._draw_cards = Mock(  # pylint: disable=method-assignment  # capture the card-drawing call
        side_effect=lambda _painter, *args, **kwargs: real_draw_cards(cards_painter, *args, **kwargs)
    )
    painter = Mock()

    scene._draw_player(painter, player, layout.seats[player.name], layout, "SEVENTH", True)

    kwargs = scene._draw_cards.call_args.kwargs
    assert kwargs["highlight"] == {"8h", "7c", "4c", "2h", "Ac"}
    assert kwargs["dim_others"] is True
    # Five winning outlines, plus a tint on each of the three face-down stud cards.
    assert cards_painter.drawRoundedRect.call_count == 5 + 3
    dimmed = []
    faded = False
    for call in cards_painter.method_calls:
        if call[0] == "setOpacity":
            faded = call.args[0] < 1
        elif call[0] == "restore":
            faded = False
        elif call[0] == "drawPixmap" and faded:
            dimmed.append(call.args[1].token)
    assert dimmed == ["As", "Ks"]
    assert any("LO winner" in call.args[-1] for call in painter.drawText.call_args_list)


@pytest.mark.parametrize("with_descriptions", [False, True])
def test_timeline_identifies_each_half_even_without_showdown_descriptions(stud_replayer, with_descriptions):
    if with_descriptions:
        stud_replayer.replay_model.hand.showdownStrings = {
            "Hero": "HI: a straight, Four to Eight; LO: 8,7,6,5,4",
            "Player5": "HI: a pair of Aces; LO: 8,7,4,2,A",
        }

    entries = GuiReplayer._timeline_entries(stud_replayer)

    assert any(entry.startswith("Hero:") and "HI winner" in entry for entry in entries)
    assert any(entry.startswith("Player5:") and "LO winner" in entry for entry in entries)
