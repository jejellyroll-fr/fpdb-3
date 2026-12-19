"""Face-down cards of the stud games in the replayer, checked on the regression hands (#1013)."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.replay_down_cards import down_card_slots
from fpdb_3_legacy.replay_tourney_header import mixed_game_label

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files"

STARS = ("PokerStarsToFpdb", "PokerStars")
FULLTILT = ("FulltiltToFpdb", "Fulltilt")
IPOKER = ("iPokerToFpdb", "iPoker")
MERGE = ("MergeToFpdb", "Merge")


def parse(config, parser, relative):
    module, name = parser
    cls = getattr(importlib.import_module(f"fpdb_3_legacy.{module}"), name)
    return cls(config=config, in_path=str(ROOT / relative), autostart=True).getProcessedHands()


def frames_of(hand):
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter
    replayer._format_hand_info = lambda _hand: ""
    replayer._active_big_blind = lambda: None
    model = GuiReplayer._build_replay_model(replayer, hand)
    replayer.replay_model = model
    return replayer, [GuiReplayer._frame_from_state(replayer, state) for state in model.states]


def _down_slots(replayer):
    """The face-down slots the scene painter marks for the replayer's hand (#1112).

    The slot logic moved from ``GuiReplayer._down_card_slots`` to the shared scene
    painter, which reads the game type from its prepared options rather than the widget.
    """
    from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions

    gametype = replayer.replay_model.hand.gametype
    return ReplayScenePainter(SceneOptions(gametype=gametype))._down_card_slots()


@pytest.mark.parametrize(
    ("base", "category", "slots"),
    [
        ("stud", "studhi", {0, 1, 6}),
        ("stud", "studhilo", {0, 1, 6}),
        ("stud", "razz", {0, 1, 6}),
        ("stud", "27_razz", {0, 1, 6}),
        ("stud", "5_studhi", {0}),
        ("hold", "holdem", set()),
        ("draw", "27_3draw", set()),
        ("draw", "badugi", set()),
        (None, None, set()),
    ],
)
def test_down_card_slots_by_game(base, category, slots) -> None:
    assert down_card_slots(base, category) == slots


@pytest.mark.parametrize(
    ("parser", "relative"),
    [
        (STARS, "cash/Stars/Stud/7-Stud-USD-0.04-0.08-200911.txt"),
        (STARS, "cash/Stars/Stud/7-StudHL-USD-0.04-0.08-200911.Cardtest.txt"),
        (FULLTILT, "cash/FTP/Stud/Razz-USD-0.10-0.20-201012.CCT.and.ET.timeformat.txt"),
    ],
)
def test_the_down_slots_are_where_the_replayer_hides_the_cards(legacy_config, parser, relative) -> None:
    """On real hands, an opponent's face-down cards are exactly the slots the replayer marks as down."""
    hands = parse(legacy_config, parser, relative)
    assert hands
    for hand in hands:
        replayer, frames = frames_of(hand)
        slots = _down_slots(replayer)
        assert slots == {0, 1, 6}
        hidden = {
            index
            for frame in frames
            for player in frame.players
            for index, card in enumerate(player.holecards)
            if card in {"0", "0x"}
        }
        assert hidden <= slots, f"a card hidden outside the down slots in hand {hand.handid}: {hidden}"


def test_five_card_stud_has_a_single_down_card(legacy_config) -> None:
    hands = parse(legacy_config, IPOKER, "cash/iPoker/Stud/5-StudL-USD-0.05-0.10-201111.Sample.with.showdown.xml")
    assert hands
    replayer, frames = frames_of(hands[0])
    assert _down_slots(replayer) == {0}
    hidden = {
        index
        for frame in frames
        for player in frame.players
        for index, card in enumerate(player.holecards)
        if card in {"0", "0x"}
    }
    assert hidden <= {0}


@pytest.mark.parametrize(
    ("parser", "relative"),
    [
        (FULLTILT, "cash/FTP/Draw/3-Draw-Limit-USD-0.10-0.20-201011.txt"),
        (FULLTILT, "cash/FTP/Draw/Badugi-FL-USD-0.10-0.20-201305.New.to.the.Game.txt"),
        (FULLTILT, "cash/FTP/Draw/5-Carddraw-Limit-USD-0.10-0.20-201011.Sample.Not.UTF16.txt"),
        (STARS, "cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt"),
    ],
)
def test_draw_and_community_games_have_no_down_slots(legacy_config, parser, relative) -> None:
    hand = parse(legacy_config, parser, relative)[0]
    replayer, _frames = frames_of(hand)
    assert _down_slots(replayer) == frozenset()


def test_an_8_game_tournament_is_named_and_each_of_its_games_has_a_felt_label(legacy_config) -> None:
    hands = parse(legacy_config, STARS, "tour/Stars/Mixed/8-Game-2max-STT-play-100-201306.homeGame.shootout.txt")
    assert mixed_game_label((hand.gametype["category"], hand.gametype["limitType"]) for hand in hands) == "8-Game"
    labels = {}
    for hand in hands:
        replayer, _frames = frames_of(hand)
        labels[(hand.gametype["category"], hand.gametype["limitType"])] = replayer._felt_game_label()
    assert set(labels.values()) >= {
        "2-7 Triple Draw",
        "Limit Hold'em",
        "Omaha Hi/Lo",
        "Razz",
        "7 Card Stud",
        "7 Card Stud Hi/Lo",
        "Hold'em",
        "Omaha",
    }


def test_a_horse_tournament_is_named_horse_and_its_stud_games_have_down_cards(legacy_config) -> None:
    hands = parse(legacy_config, MERGE, "tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml")
    assert {hand.gametype["category"] for hand in hands} == {"holdem", "omahahilo", "razz", "studhi", "studhilo"}
    assert mixed_game_label((hand.gametype["category"], hand.gametype["limitType"]) for hand in hands) == "HORSE"
    slots_by_category = {}
    for hand in hands:
        replayer, _frames = frames_of(hand)
        slots_by_category[hand.gametype["category"]] = _down_slots(replayer)
    assert slots_by_category == {
        "holdem": frozenset(),
        "omahahilo": frozenset(),
        "razz": {0, 1, 6},
        "studhi": {0, 1, 6},
        "studhilo": {0, 1, 6},
    }


def test_hose_hands_from_the_forums_parse_and_replay(legacy_config) -> None:
    stud = parse(legacy_config, STARS, "cash/Stars/Stud/7-StudHL-USD-0.04-0.08-200801.HOSE.two.hands.txt")
    omaha = parse(legacy_config, STARS, "cash/Stars/Flop/Omaha8-FL-USD-200802.HOSE.txt")
    assert [hand.gametype["category"] for hand in stud] == ["studhilo", "studhilo"]
    assert [hand.gametype["category"] for hand in omaha] == ["omahahilo"]
    for hand in stud:
        replayer, frames = frames_of(hand)
        assert _down_slots(replayer) == {0, 1, 6}
        assert frames
    replayer, frames = frames_of(omaha[0])
    assert _down_slots(replayer) == frozenset()
    # Two of the four HOSE games are not enough to name the rotation.
    games = [(hand.gametype["category"], hand.gametype["limitType"]) for hand in stud + omaha]
    assert mixed_game_label(games) == "Mixed games"


def test_a_full_tilt_10_game_badugi_hand_replays(legacy_config) -> None:
    hand = parse(legacy_config, FULLTILT, "tour/FTP/Draw/Badugi-FL-USD-150-Guarantee-201306.10Game.txt")[0]
    replayer, frames = frames_of(hand)
    assert hand.gametype["category"] == "badugi"
    assert _down_slots(replayer) == frozenset()
    assert frames


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_down_cards_are_drawn_lower_and_tinted() -> None:
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

    from fpdb_3_legacy.GuiReplayer import GuiReplayer
    from fpdb_3_legacy.replay_down_cards import DOWN_CARD_DROP

    width, height = 30, 42
    white = QPixmap(width, height)
    white.fill(QColor("white"))
    fake = SimpleNamespace(cardImages=[white] * 53, cardwidth=width, cardheight=height)
    background = QColor("#14452f")

    def render(down: frozenset[int]) -> QImage:
        image = QImage(400, 120, QImage.Format.Format_ARGB32)
        image.fill(background)
        painter = QPainter(image)
        GuiReplayer._draw_cards(
            fake, painter, ["2s", "3s", "4s", "5s", "6s", "7s", "8s"], QRectF(0, 20, 400, 80), down_indices=down
        )
        painter.end()
        return image

    from fpdb_3_legacy.GuiReplayer import CARD_SPACING_RATIO

    spacing = width * CARD_SPACING_RATIO
    first_x = 200 - (width + spacing * 6) / 2
    drop = int(height * DOWN_CARD_DROP)
    flat, stud = render(frozenset()), render(frozenset({0, 1, 6}))

    def pixel(image: QImage, card: int, dy: int) -> QColor:
        return QColor(image.pixel(int(first_x + spacing * card + width / 2), 20 + dy))

    assert pixel(flat, 0, 1) == QColor("white")  # row of cards, all on one line
    assert pixel(stud, 0, 1) == background  # a down card starts lower...
    assert pixel(stud, 0, drop + 2).lightness() < 255  # ...and is tinted
    assert pixel(stud, 3, 1) == QColor("white")  # an up card stays where it was, untinted
    assert pixel(stud, 6, 1) == background  # the seventh street is down too
