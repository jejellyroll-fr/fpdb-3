"""Bovada shown attribution (#1320).

re_showdown_action (BovadaToFpdb.py:225) matches the hole-card DEAL lines
("Card dealt to a spot"), not showdown actions, and readShowdownActions calls
hand.addShownCards(cards, player) with the default shown=True for every dealt
player, so hand.shown over-counts: preflop folders and mucking players are
marked as having shown. The real showdown lines are read by readShownCards
through re_shown_hand, which only matched "Mucks|Shows" and required a trailing
"(combo)", so "Showdown [...]" lines were never captured and the over-marked
deal lines were the only source of `shown`.

Measured on the unfixed code (development @ 04308a775), corpus-wide Bovada:
2024 of the 2043 flop-base (hold'em and Omaha) hands carry a shown set that
differs from the players named on Showdown/Mucks lines, and 244 hands have
mucked ∩ shown ≠ ∅. The round-trip comparison flags exactly one of them
(LHE old.format #152, hand 2596800422) because the exporter's mucked-first +
alive filter accidentally writes correct markers from the over-marked set.

These tests are the red proof: on the unfixed code the shown assertions and
the round-trip assertion below fail; with the fix they pass. The pin tests
(MVS, stud, holecards, winningHand, showdownStrings) pass on both and guard
the scope of the fix: stud showdown lines keep their current handling, and
confirming a show must not route the printed five-card combination into
holecards or winningHand.
"""

from __future__ import annotations

from pathlib import Path

from fpdb_3_legacy import phh_export, phh_import
from fpdb_3_legacy.BovadaToFpdb import Bovada
from fpdb_3_legacy.Configuration import Config

OLD_FILE = Path("regression-test-files/cash/Bovada/Flop/LHE-USD-8-16-201204.old.format.txt")
ZONE_FILE = Path("tests/fixtures/hands/bovada/zone_poker.txt")
MVS_FILE = Path("regression-test-files/cash/Bovada/Flop/NLHE-USD - $0.25-$0.50 - 202103.MVS.version.txt")
PLO_FILE = Path("regression-test-files/cash/Bovada/Flop/PLO-USD-2.00-4.00-201205.multiway.allin.txt")
STUD_FILE = Path("regression-test-files/cash/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt")


def _hand(path: Path, handid: str):
    parser = Bovada(config=Config(), in_path=str(path), autostart=True)
    for hand in parser.getProcessedHands():
        if hand.handid == handid:
            return hand
    raise AssertionError(f"hand {handid} not found in {path}")


def test_old_format_deal_lines_do_not_mark_every_dealt_player_as_shown() -> None:
    """Hand 2596800422: three players folded preflop, the Big Blind mucked.

    Only the Small Blind (Seat 5) showed; the unfixed code marks all five
    dealt seats, including the folders and the mucking Big Blind.
    """
    hand = _hand(OLD_FILE, "2596800422")

    assert hand.shown == {"Seat 5"}
    assert hand.mucked == {"Seat 1"}
    assert not (hand.shown & hand.mucked)


def test_new_format_showdown_line_marks_only_the_shower() -> None:
    """Zone Poker hand 4101241126: the Big Blind showed, UTG+2 mucked.

    The unfixed code marks all six dealt seats as shown.
    """
    hand = _hand(ZONE_FILE, "4101241126")

    assert hand.shown == {"Seat 4"}
    assert hand.mucked == {"Seat 1"}


def test_plo_showdown_lines_mark_only_the_showers() -> None:
    """Omaha hand 2605762685: Dealer (Hero), Big Blind and UTG showed.

    Omaha shares the "hold" base with hold'em, so the same deal-line
    over-marking applies; the unfixed code marks all six dealt seats.
    """
    hand = _hand(PLO_FILE, "2605762685")

    assert hand.shown == {"Hero", "Seat 4", "Seat 5"}
    assert not hand.mucked


def test_the_diverging_hand_round_trips_to_match(tmp_path: Path) -> None:
    """Hand 2596800422 must export, re-import and compare equal.

    Red proof for #1320: on the unfixed code the comparison reports
    {"field": "shown[0]", "expected": "Seat 1", "actual": "Seat 5"} because the
    native parse carries the mucking Big Blind in `shown` while the faithful
    PHH rebuild does not.
    """
    hand = _hand(OLD_FILE, "2596800422")

    exported = phh_export.export_hand_to_phh(hand)
    document_path = tmp_path / "2596800422.phh"
    document_path.write_text(exported, encoding="utf-8")
    items = list(phh_import.iter_documents(document_path))
    document = next((item for item in items if isinstance(item, phh_import.PHHDocument)), None)
    assert document is not None, f"re-import refused hand 2596800422: {items}"

    rebuilt = phh_import.build_hand(document)
    assert phh_export.compare_native_round_trip(hand, rebuilt) is None


def test_mvs_showdown_participants_keep_their_shown_marks() -> None:
    """MVS hand 4086249181 prints no deal lines for folded players, so the
    unfixed code accidentally marks exactly the three showdown participants.

    The fix must reproduce that set from the "Showdown [...]" lines, which in
    MVS carry no trailing "(combo)": if the capture misses the combo-less
    lines, this pin fails after the fix.
    """
    hand = _hand(MVS_FILE, "4086249181")

    assert hand.shown == {"Hero", "Seat 1", "Seat 4"}
    assert not hand.mucked


def test_stud_showdown_lines_keep_their_current_handling() -> None:
    """Stud is out of scope for #1320: its showdown lines stay unmatched.

    Pins the base behavior (empty shown/mucked, no winningHand) so the fix
    cannot silently reroute stud showdown cards through addShownCards.
    """
    hand = _hand(STUD_FILE, "2604291510")

    assert not hand.shown
    assert not hand.mucked
    assert not hand.winningHand


def test_confirming_a_show_does_not_route_the_printed_combination() -> None:
    """The "Showdown [8h 8c Ad Ks Td]" line prints the best five-card hand.

    Marking the show must not push those board cards into holecards or
    winningHand: the hole cards come from the deal lines, and populating
    winningHand/showdownStrings would change the DB feed and the replayer,
    which is out of scope for #1320. Pins the base values.
    """
    hand = _hand(OLD_FILE, "2596800422")

    assert not hand.winningHand
    assert hand.showdownStrings == {"Seat 1": "One pair"}
    assert hand.holecards["PREFLOP"] == {
        "Hero": [[], ["7c", "9s"]],
        "Seat 1": [[], ["5d", "9d"]],
        "Seat 2": [[], ["4d", "7d"]],
        "Seat 4": [[], ["2d", "5c"]],
        "Seat 5": [[], ["Ad", "4h"]],
    }
