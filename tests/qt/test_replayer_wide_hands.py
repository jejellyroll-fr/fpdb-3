"""Five and six card hands on the replayer's table: every card drawn, and nothing covered.

They are the widest hands a board game deals. The checks are those of the
certification (#1116): they read the rectangles the painter was given, not its pixels.
An amount is still as wide as the system's font makes it, which is one reason to run
them on each system. Whether a rank and a suit can be read in the strip an overlap
leaves is another question, which #1190 has.
"""

from __future__ import annotations

from typing import Any

import pytest

from tools.replayer_certification import hands, scenes, skins

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]

HERO_CARDS = ["Ah", "Kh", "Qs", "Js", "6d", "5c"]

#: The canvas the replayer has in a window of half a 1920x1080 screen, and in one of 960x620.
HALF_SCREEN, SHORT = (888, 882), (888, 462)


def _omaha(dealt: int, boards: int) -> Any:
    """The certified bomb pot with ``dealt`` cards each, on both of its boards or on the first."""
    hand = hands.double_board_bomb_pot()
    hand.gametype = {**hand.gametype, "category": f"{dealt}_omahahi"}
    hand.dealt = dealt
    hand.cards = {"alice": HERO_CARDS[:dealt]}
    if boards == 1:
        hand.allStreets = hand.actionStreets = ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"]
        hand.board = {street: hand.board[f"{street}1"] for street in ("FLOP", "TURN", "RIVER")}
        hand.actions = {
            "BLINDSANTES": hand.actions["BLINDSANTES"],
            "PREFLOP": [],
            "FLOP": hand.actions["FLOP1"],
            "TURN": [],
            "RIVER": [],
        }
    return hand


@pytest.mark.parametrize("step", [hands.LAST_ACTION, hands.END])
# Two boards on the tall canvas put a bet nearer another seat than its owner's, however many
# cards are dealt: a fault of the layout (#1116), not of a wide hand.
@pytest.mark.parametrize(("canvas", "boards"), [(HALF_SCREEN, 1), (SHORT, 1), (SHORT, 2)])
@pytest.mark.parametrize("dealt", [5, 6])
def test_a_wide_hand_is_whole_and_covers_nothing(dealt: int, canvas: tuple[int, int], boards: int, step: str) -> None:
    scenario = hands.Scenario(hands.double_board_bomb_pot, "a wide hand", 6, boards=boards)

    shot = scenes.render(_omaha(dealt, boards), scenario, step, skins.Look(skins.BUILTIN), scenes.View(*canvas))

    assert shot.problems == []
    scene = shot.scene
    assert scene.faces["alice"] == HERO_CARDS[:dealt]
    assert {name: len(faces) for name, faces in scene.faces.items()} == dict.fromkeys(scene.faces, dealt)
    assert len(scene.board_areas) == boards
    # Each card moves on by the same step from the one before it: none is squeezed in or left out.
    options = scene.options
    width = options.render_card_width + (dealt - 1) * options.render_card_spacing
    assert scene.card_areas["alice"].width() == pytest.approx(width, abs=1)
