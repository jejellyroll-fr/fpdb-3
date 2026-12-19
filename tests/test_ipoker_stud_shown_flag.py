"""The iPoker parser must not mark a player as having shown on a deal street (#1206).

``Hand.shown`` means "these cards were tabled at showdown". The iPoker parser set
it on every deal street for every non-hero, because
``_process_standard_hole_cards`` passed ``shown=True`` unconditionally: an
opponent's up card -- public by the rules of stud, not a revelation -- marked
them as having tabled their hand. On
``regression-test-files/cash/iPoker/Stud/7-StudL-USD-0.05-0.10-201009.txt`` that
put seven of the eight players in ``shown``, including all four who folded, and
on the second hand six players who folded plus the winner of an uncontested pot.

Two consumers trust the flag:

* ``replay_share.build_export_view`` (the #1203 sanitized export) publishes every
  known card of a player in ``shown`` as a showdown reveal when ``results`` is
  on. On the second hand of that fixture it published six "showdown" reveals,
  one for each player who had folded.
* ``hand_share.render_hand`` (the #400 renderer) prints "shows [cards]" for a
  player in ``shown``.

An iPoker export masks the cards a player was not seen to table, so the flag is
now set only when the history reveals a card that the street deals face down.
The hero readers are not touched: an iPoker export always lists the hero's own
cards unmasked, so for the hero an unmasked card carries no showdown signal and
deciding what marks the hero as having tabled is a separate question.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy import hand_share, replay_share
from fpdb_3_legacy.iPokerToFpdb import iPoker

REGRESSION = Path(__file__).resolve().parents[1] / "regression-test-files"
SEVEN_STUD = REGRESSION / "cash" / "iPoker" / "Stud" / "7-StudL-USD-0.05-0.10-201009.txt"
FIVE_STUD = REGRESSION / "cash" / "iPoker" / "Stud" / "5-StudL-USD-0.05-0.10-201111.Sample.with.showdown.xml"

#: Opponents in the first seven-card hand, by what their third street reveals.
#: The four who folded read ``X X <up card>`` -- down cards masked; the two who
#: stayed in read all three cards unmasked, so the export says they tabled.
MASKED_OPPONENT = "WurmX"
TABLED_OPPONENTS = ("Qekz406", "Zsuzsanna")


def parse(path: Path, config: Any) -> list[Any]:
    """Every hand of one iPoker export, as the importer sees it."""
    return iPoker(config=config, in_path=str(path), autostart=True).getProcessedHands()


def test_a_folded_opponent_is_not_marked_as_having_shown(legacy_config: Any) -> None:
    hand = parse(SEVEN_STUD, legacy_config)[0]

    assert hand.folded == {"WurmX", "FENGLIUDUSHENG", "komanchi7", "axi0matic"}
    assert hand.shown.isdisjoint(hand.folded)


def test_an_up_card_alone_does_not_mark_the_player_as_having_shown(legacy_config: Any) -> None:
    """WurmX's third street reads ``X X H6``: two down cards masked, one up card."""
    hand = parse(SEVEN_STUD, legacy_config)[0]

    assert MASKED_OPPONENT not in hand.shown
    # The up card is still recorded, in the open slot, as it always was.
    assert hand.holecards["THIRD"][MASKED_OPPONENT] == [["6h"], []]


def test_an_uncontested_pot_does_not_mark_the_winner_as_having_shown(legacy_config: Any) -> None:
    """Second hand: six players fold, komanchi7 takes the pot without a showdown.

    Their third street reads ``X X H9`` -- the down cards are masked, so nothing
    was tabled -- yet the old code put them in ``shown`` like everyone else.
    """
    hand = parse(SEVEN_STUD, legacy_config)[1]

    assert hand.collectees.get("komanchi7") is not None
    assert "komanchi7" not in hand.folded
    assert "komanchi7" not in hand.shown


def test_a_player_who_tabled_their_down_cards_is_still_marked_as_shown(legacy_config: Any) -> None:
    """Guard against over-correcting: a real revelation must keep the flag.

    Qekz406 and Zsuzsanna stayed in and their third street reads ``H9 S6 C7``
    and ``D8 HJ HK`` -- down cards unmasked, so the export says they tabled.
    """
    hand = parse(SEVEN_STUD, legacy_config)[0]

    assert set(TABLED_OPPONENTS).isdisjoint(hand.folded)
    assert set(TABLED_OPPONENTS) <= hand.shown


def test_five_card_stud_keeps_the_flag_for_a_revealed_hole_card(legacy_config: Any) -> None:
    """Second street deals one card down and one up; Player1's hole card is unmasked."""
    hand = parse(FIVE_STUD, legacy_config)[0]

    assert hand.gametype["category"] == "5_studhi"
    assert "Player1" not in hand.folded
    assert "Player1" in hand.shown


def test_the_export_publishes_no_showdown_reveal_for_a_folded_opponent(legacy_config: Any) -> None:
    """The #1203 export trusted ``shown`` and published six reveals for folders."""
    hand = parse(SEVEN_STUD, legacy_config)[1]
    folded_seats = {int(seat) for seat, name, *_ in hand.players if name in hand.folded}

    assert len(folded_seats) == 6
    view = replay_share.build_export_view(hand, replay_share.ExportOptions(results=True))

    assert all(reveal.seat not in folded_seats for reveal in view.showdown)


def test_the_export_still_publishes_exactly_the_hands_that_were_tabled(legacy_config: Any) -> None:
    hand = parse(SEVEN_STUD, legacy_config)[0]
    tabled_seats = {int(seat) for seat, name, *_ in hand.players if name in TABLED_OPPONENTS}

    view = replay_share.build_export_view(hand, replay_share.ExportOptions(results=True))

    assert {reveal.seat for reveal in view.showdown} == tabled_seats


@pytest.mark.parametrize("index", [0, 1])
def test_the_share_renderer_reports_no_showdown_for_a_player_who_folded(legacy_config: Any, index: int) -> None:
    """The #400 renderer, with real names, must not print "shows" for a folder.

    This holds before the fix too -- the renderer subtracts the folded players
    and refuses unknown cards -- and pins that the parser change does not alter
    the output it already got right.
    """
    hand = parse(SEVEN_STUD, legacy_config)[index]

    text = hand_share.render_hand(hand, hand_share.ShareOptions(anonymize="none"))

    shown_lines = [line for line in text.splitlines() if " shows [" in line]
    for line in shown_lines:
        name = line.split(" shows [", 1)[0]
        assert name not in hand.folded
    if index == 0:
        assert {line.split(" shows [", 1)[0] for line in shown_lines} == {"Hero", *TABLED_OPPONENTS}
    else:
        assert shown_lines == []
