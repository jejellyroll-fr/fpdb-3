"""writeHand() no longer crashes on hands with incomplete parser data (#1267).

A history may not name every dealt player's cards, may record a discard
action without filing the discarded cards under that street, or may call
``actionString`` with no street at all. The export path looked those values
up unguarded and raised ``KeyError``, which crashed "Copy hand history" in
the hand viewers (they call ``writeHand()`` with no error handling).

The guards added here skip what is not on file instead of raising:

- the dealt loop writes ``Dealt to`` only for players with a hole-cards entry;
- the discards join omits the bracket when no cards are on file;
- the draw-round exchange line is written only when both the hole cards and
  the discards are on file.

Byte identity is the constraint: every hand that exported before must export
byte-identically. The subtle cases are pinned below -- an existing-but-empty
discards entry still renders ``" []"``, a player with an existing-but-empty
card list still renders ``Dealt to X []``, and a non-hero discard never had a
bracket. The corpus-wide per-hand sweep (base vs fixed, fixed
``PYTHONHASHSEED``) proves the constraint globally: ok->ok byte-identical,
ok->crash forbidden, crash->ok only at the guarded sites.

The game-line name-table crashes (``MS['none']``, ``LIMIT_TYPE_NAMES['hp']``)
are a different fix class and are tracked in #1268, not here.
"""

from __future__ import annotations

import io
from typing import Any

import pytest

from fpdb_3_legacy.Hand import DrawHand, Hand
from tests.test_live_parser_regression import CASES

CASE_MAP = {key: (parser_class, path) for key, parser_class, path in CASES}

# Representative fixtures for each guarded site. Every hand of each of these
# files raised KeyError in writeHand() before #1267.
DEALT_LOOP_FIXTURES = [
    pytest.param("regression/GGPoker/Flop/NL-ShortDeck-5max-USD-0.2-202103.txt", id="shortdeck-4-hands"),
    pytest.param("regression/GGPoker/Flop/PLO-6max-USD-0.50-1.00-202004.txt", id="ggpoker-plo-many-hands"),
    pytest.param("ggpoker/plo_cash.txt", id="ggpoker-plo-cash"),
    pytest.param("unibet/manual_export_cash_plo_banzai_2026.txt", id="unibet-named-players"),
]
DISCARD_JOIN_FIXTURES = [
    pytest.param("regression/FTP/Flop/NL-Irish-6max-USD-2.00-4.00-201304.txt", id="irish-no-street"),
    pytest.param("regression/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt", id="merge-a5-3"),
    pytest.param("regression/Merge/Draw/3-Draw-Limit-USD-1-2-201104.Multi.hand.sample.txt", id="merge-3draw-multi"),
    pytest.param("pokerstars/draw/badugi.txt", id="pokerstars-badugi"),
]
SHORTDECK = "regression/GGPoker/Flop/NL-ShortDeck-5max-USD-0.2-202103.txt"
IRISH = "regression/FTP/Flop/NL-Irish-6max-USD-2.00-4.00-201304.txt"
MERGE_A5_3 = "regression/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"


def parse_case(key: str, legacy_config: Any) -> list[Any]:
    """Every hand of one corpus file, as the importer sees it."""
    parser_class, path = CASE_MAP[key]
    return list(parser_class(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands())


def export(hand: Any) -> str:
    buf = io.StringIO()
    hand.writeHand(buf)
    return buf.getvalue()


@pytest.mark.parametrize("key", [p.values[0] for p in DEALT_LOOP_FIXTURES + DISCARD_JOIN_FIXTURES])
def test_every_hand_of_the_crashing_fixtures_exports(key: str, legacy_config: Any) -> None:
    """These files raised KeyError in writeHand() before #1267."""
    hands = parse_case(key, legacy_config)
    assert hands
    for hand in hands:
        text = export(hand)
        assert text.startswith("PokerStars Game #")


def test_dealt_loop_skips_only_the_players_without_cards_on_file(legacy_config: Any) -> None:
    """Players with no hole-cards entry lose their Dealt-to line, nothing else."""
    (hand,) = parse_case(SHORTDECK, legacy_config)[:1]
    text = export(hand)

    # Hero has cards on file and keeps the line, byte-identical to before.
    assert "Dealt to Hero [Tc Ac]" in text
    # These players were dealt in (they act) but their cards are not named in
    # the history: no Dealt-to line, and they still appear everywhere else.
    assert "Dealt to f1da9c5a" not in text
    assert "Dealt to 11294517" not in text
    assert "f1da9c5a: posts the ante" in text
    assert "11294517: folds" in text


def test_discard_action_without_cards_on_file_renders_no_bracket(legacy_config: Any) -> None:
    """The Irish hand records the discard but not the cards: no bracket, no crash."""
    (hand,) = parse_case(IRISH, legacy_config)
    text = export(hand)

    line = next(line for line in text.splitlines() if line.startswith("Hero: discards"))
    assert line == "Hero: discards 2 cards"
    assert "*** SUMMARY ***" in text


def test_draw_exchange_line_skipped_when_data_is_not_on_file(legacy_config: Any) -> None:
    """The Merge A-5 hand has hero discard actions with nothing on file."""
    (hand,) = parse_case(MERGE_A5_3, legacy_config)
    text = export(hand)

    assert "Hero: discards 2 cards" in text
    assert "Hero: discards 1 card" in text
    # No kept/new exchange line: neither the hole cards nor the discards of
    # those rounds are on file, so there is nothing to render.
    assert sum(line.startswith("Dealt to Hero [") for line in text.splitlines()) == 1  # Opening deal only.
    assert "*** SHOW DOWN ***" in text


def make_hand(hero: str, discards: dict) -> Hand:
    hand = Hand.__new__(Hand)
    hand.hero = hero
    hand.discards = discards
    return hand


def test_discards_bracket_kept_when_entry_exists_but_is_empty() -> None:
    """Pin the subtle case: an existing empty entry renders " []", as before."""
    hand = make_hand("Hero", {"DRAWONE": {"Hero": set()}})
    assert hand.actionString(("Hero", "discards", 2, False), "DRAWONE") == "Hero: discards 2 cards []"


def test_discards_bracket_omitted_when_entry_missing() -> None:
    hand = make_hand("Hero", {"DRAWONE": {}})
    assert hand.actionString(("Hero", "discards", 2, False), "DRAWONE") == "Hero: discards 2 cards"


def test_discards_bracket_omitted_when_street_missing() -> None:
    """writeHand calls actionString with no street for some rounds."""
    hand = make_hand("Hero", {})
    assert hand.actionString(("Hero", "discards", 1, False)) == "Hero: discards 1 card"
    hand = make_hand("Hero", {"DRAWONE": {"Hero": {"8d Ks"}}})
    assert hand.actionString(("Hero", "discards", 1, False)) == "Hero: discards 1 card"


def test_discards_bracket_never_rendered_for_non_hero() -> None:
    hand = make_hand("Hero", {"DRAWONE": {"Villain": {"8d"}}})
    assert hand.actionString(("Villain", "discards", 1, False), "DRAWONE") == "Villain: discards 1 card"


def test_discards_bracket_lists_the_cards_when_on_file() -> None:
    hand = make_hand("Hero", {"DRAWONE": {"Hero": {"8d Ks"}}})
    assert hand.actionString(("Hero", "discards", 2, False), "DRAWONE") == "Hero: discards 2 cards [8d Ks]"


def make_draw_hand(holecards: dict, discards: dict) -> DrawHand:
    hand = DrawHand.__new__(DrawHand)
    hand.holecards = holecards
    hand.discards = discards
    return hand


def test_draw_exchange_written_when_both_on_file() -> None:
    hand = make_draw_hand(
        {"DRAWONE": {"Hero": [["2c"], ["Ac", "Kd"]]}},
        {"DRAWONE": {"Hero": {"Ac"}}},
    )
    buf = io.StringIO()
    hand._write_draw_exchange(buf, "DRAWONE", "Hero")
    assert buf.getvalue() == "Dealt to Hero [Kd] [2c]\n"


def test_draw_exchange_written_when_discards_entry_empty() -> None:
    """Pin the subtle case: an existing empty discards set still writes the line."""
    hand = make_draw_hand(
        {"DRAWONE": {"Hero": [["2c"], ["Ac"]]}},
        {"DRAWONE": {"Hero": set()}},
    )
    buf = io.StringIO()
    hand._write_draw_exchange(buf, "DRAWONE", "Hero")
    assert buf.getvalue() == "Dealt to Hero [Ac] [2c]\n"


def test_draw_exchange_skipped_when_holecards_missing() -> None:
    hand = make_draw_hand({"DRAWONE": {}}, {"DRAWONE": {"Hero": {"Ac"}}})
    buf = io.StringIO()
    hand._write_draw_exchange(buf, "DRAWONE", "Hero")
    assert buf.getvalue() == ""


def test_draw_exchange_skipped_when_discards_missing() -> None:
    hand = make_draw_hand({"DRAWONE": {"Hero": [["2c"], ["Ac"]]}}, {"DRAWONE": {}})
    buf = io.StringIO()
    hand._write_draw_exchange(buf, "DRAWONE", "Hero")
    assert buf.getvalue() == ""


def test_draw_exchange_skipped_when_street_missing() -> None:
    hand = make_draw_hand({}, {})
    buf = io.StringIO()
    hand._write_draw_exchange(buf, "DRAWTWO", "Hero")
    assert buf.getvalue() == ""
