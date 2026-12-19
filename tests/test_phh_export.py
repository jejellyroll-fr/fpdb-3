"""Lossless PHH export and semantic round-trip coverage."""

from __future__ import annotations

import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.phh_export import (
    PHH_EXPORT_CAPABILITIES,
    compare_hand_semantics,
    compare_native_round_trip,
    export_hand_to_phh,
    main,
    phh_export_capability,
    round_trip_phh,
)
from fpdb_3_legacy.phh_import import PHHDocument, PHHImportError, build_hand, iter_documents

FIXTURES = Path(__file__).parent / "fixtures" / "phh"
PHH_FIXTURES = tuple(sorted(FIXTURES.glob("*.phh")))


@pytest.mark.parametrize("fixture", PHH_FIXTURES, ids=lambda path: path.stem)
def test_an_fpdb_hand_exports_and_reimports_with_the_same_semantics(fixture: Path, tmp_path: Path) -> None:
    document = next(item for item in iter_documents(fixture) if isinstance(item, PHHDocument))
    original = build_hand(document)
    # Model a Hand produced by a native room parser: it has no PHH source metadata to copy.
    del original._phh_source_data

    exported = export_hand_to_phh(original)
    path = tmp_path / "roundtrip.phh"
    path.write_text(exported, encoding="utf-8")
    rebuilt = build_hand(next(item for item in iter_documents(path) if isinstance(item, PHHDocument)))

    assert compare_hand_semantics(original, rebuilt) is None


@pytest.mark.parametrize("fixture", PHH_FIXTURES, ids=lambda path: path.stem)
def test_a_phh_hand_keeps_its_semantics_after_export(fixture: Path) -> None:
    document = next(item for item in iter_documents(fixture) if isinstance(item, PHHDocument))
    original, rebuilt, difference = round_trip_phh(document)

    assert difference is None
    assert compare_hand_semantics(original, rebuilt) is None


def test_capability_matrix_covers_every_phh_import_variant() -> None:
    from fpdb_3_legacy.phh_import import GAMES

    assert set(PHH_EXPORT_CAPABILITIES) == set(GAMES)
    assert all(capability.supported and capability.lossless for capability in PHH_EXPORT_CAPABILITIES.values())


def test_unsupported_categories_fail_with_a_specific_reason() -> None:
    capability = phh_export_capability({"base": "hold", "category": "5_omahahi", "limitType": "pl"})

    assert not capability.supported
    assert not capability.lossless
    assert "four hole cards" in capability.reason


def test_ofc_is_explicitly_rejected() -> None:
    capability = phh_export_capability({"base": "ofc", "category": "ofc", "limitType": "pl"})

    assert not capability.supported
    assert not capability.lossless
    assert "no lossless mapping" in capability.reason


def test_hand_with_too_many_known_hole_cards_is_rejected() -> None:
    document = next(item for item in iter_documents(FIXTURES / "pl_omaha.phh") if isinstance(item, PHHDocument))
    hand = build_hand(document)
    hand.holecards["PREFLOP"]["p2"][1].append("2s")

    with pytest.raises(PHHImportError, match="more than 4 private cards"):
        export_hand_to_phh(hand)


def test_hand_with_rake_is_rejected_when_rake_cannot_be_encoded() -> None:
    document = next(item for item in iter_documents(FIXTURES / "nl_holdem_side_pots.phh") if isinstance(item, PHHDocument))
    hand = build_hand(document)
    hand.rake = Decimal(1)

    with pytest.raises(PHHImportError, match="does not represent the rake"):
        export_hand_to_phh(hand)


def test_a_blind_posted_out_of_position_is_refused() -> None:
    """An entering player's big blind would be re-imported as a straddle.

    PHH reads every post after the big blind as a straddle, which starts the action
    after it: exporting the post as it lies would export a different hand, so the
    export refuses instead.
    """
    hand = _native_hand("nl_holdem_side_pots.phh")
    posted = {str(action[0]) for action in hand.actions.get("BLINDSANTES", [])}
    entering = next(str(player[1]) for player in hand.players if str(player[1]) not in posted)
    hand.addBlind(entering, "big blind", "10")

    with pytest.raises(PHHImportError, match=f"{entering} posted big blind where PHH reads a"):
        export_hand_to_phh(hand)


def test_semantic_diff_identifies_street_player_and_amount() -> None:
    document = next(item for item in iter_documents(FIXTURES / "fl_holdem.phh") if isinstance(item, PHHDocument))
    expected = build_hand(document)
    actual = build_hand(document)
    amount = actual.actions["FLOP"][1][2]
    actual.actions["FLOP"][1] = ("p4", "bets", amount + Decimal(1), False)

    difference = compare_hand_semantics(expected, actual)

    assert difference is not None
    assert difference["field"] == "actions.FLOP[1][2]"
    assert difference["street"] == "FLOP"
    assert difference["player"] == "p4"
    assert difference["expected"] == "2"
    assert difference["actual"] == "3"


def test_cli_imports_and_exports_a_single_hand(tmp_path: Path) -> None:
    source = FIXTURES / "nl_holdem_side_pots.phh"
    destination = tmp_path / "exported.phh"

    assert main([str(source), str(destination)]) == 0
    exported = next(item for item in iter_documents(destination) if isinstance(item, PHHDocument))
    original = build_hand(next(item for item in iter_documents(source) if isinstance(item, PHHDocument)))
    rebuilt = build_hand(exported)
    assert compare_hand_semantics(original, rebuilt) is None


def _reimport(exported: str, tmp_path: Path):
    path = tmp_path / "roundtrip.phh"
    path.write_text(exported, encoding="utf-8")
    return build_hand(next(item for item in iter_documents(path) if isinstance(item, PHHDocument)))


def _native_hand(fixture: str):
    """A PHH-fixture hand with its source metadata removed: what a room parser builds."""
    document = next(item for item in iter_documents(FIXTURES / fixture) if isinstance(item, PHHDocument))
    hand = build_hand(document)
    del hand._phh_source_data
    return hand


def test_native_round_trip_normalizes_seat_numbering(tmp_path: Path) -> None:
    """Absolute seats and the button position are PHH representation, not meaning."""
    hand = _native_hand("fl_holdem.phh")
    hand.players = [[player[0] + 10, *player[1:]] for player in hand.players]
    hand.buttonpos += 10

    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)

    assert compare_hand_semantics(hand, rebuilt) is not None  # the strict comparison sees the seats
    assert compare_native_round_trip(hand, rebuilt) is None


def test_native_round_trip_drops_zero_amounts(tmp_path: Path) -> None:
    """A zero entry carries no information, and not every side records them."""
    hand = _native_hand("nl_holdem_side_pots.phh")
    hand.collected.append(["Nobody", "0.00"])

    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)

    assert compare_native_round_trip(hand, rebuilt) is None


def test_native_round_trip_reports_the_first_difference_with_its_street_and_player(tmp_path: Path) -> None:
    hand = _native_hand("fl_holdem.phh")
    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)
    amount = rebuilt.actions["FLOP"][1][2]
    rebuilt.actions["FLOP"][1] = ("p4", "bets", amount + Decimal(1), False)

    difference = compare_native_round_trip(hand, rebuilt)

    assert difference is not None
    assert difference["field"].startswith("actions.FLOP")
    assert difference["street"] == "FLOP"
    assert difference["player"] == "p4"


def test_export_emits_no_show_marker_for_a_folded_player(tmp_path: Path) -> None:
    """Show/muck markers are showdown actions: a folder takes none, even when his cards are known.

    Rooms that reveal every card in their history mark folders as shown too; emitting
    a marker for one would be an action after his fold, which PHH refuses.
    """
    hand = _native_hand("nl_holdem_side_pots.phh")
    hand.shown.add("Dee")  # Dee folded; the alive shown players are Ann, Ben and Cid

    exported = export_hand_to_phh(hand)
    _reimport(exported, tmp_path)

    assert exported.count(" sm") == 3


def test_export_emits_no_show_marker_when_the_hand_has_no_showdown(tmp_path: Path) -> None:
    """An uncontested hand reaches no showdown, so it carries no show/muck marker."""
    hand = _native_hand("nl_holdem_heads_up.phh")
    hand.shown.add("Bob")  # Bob folded preflop; Alice wins uncontested

    exported = export_hand_to_phh(hand)
    _reimport(exported, tmp_path)

    assert " sm" not in exported


def _deals(exported: str, tmp_path: Path) -> list[str]:
    """The deal actions of an exported document, in order."""
    path = tmp_path / "deals.phh"
    path.write_text(exported, encoding="utf-8")
    document = next(item for item in iter_documents(path) if isinstance(item, PHHDocument))
    return [action for action in document.data["actions"] if action.startswith("d dh")]


def test_export_deals_only_the_new_cards_of_a_cumulative_stud_entry(tmp_path: Path) -> None:
    """A parser that stores each street's cards cumulatively must not re-deal them.

    Some room parsers keep every card known before a street in the open slot and
    leave the closed slot empty, so the street's own new card only shows up in the
    next street's entry. The export deals the difference against what each player
    was already dealt, whatever the convention.
    """
    hand = _native_hand("stud_hi.phh")
    hand.holecards = {
        "THIRD": {"p1": ([], []), "p2": (["Ah", "Ad"], []), "p3": ([], [])},
        "FOURTH": {"p2": (["Ah", "Ad", "9c"], []), "p3": (["Kd"], [])},
        "FIFTH": {"p2": (["Ah", "Ad", "9c", "4h"], []), "p3": (["Kd", "Ks"], [])},
        "SIXTH": {"p2": (["Ah", "Ad", "9c", "4h", "7s"], []), "p3": (["Kd", "Ks", "3d"], [])},
    }

    exported = export_hand_to_phh(hand)

    assert _deals(exported, tmp_path) == [
        "d dh p1 ??????",
        "d dh p2 AhAd??",
        "d dh p3 ??????",
        "d dh p2 9c",
        "d dh p3 Kd",
        "d dh p2 4h",
        "d dh p3 Ks",
        "d dh p2 7s",
        "d dh p3 3d",
    ]
    _reimport(exported, tmp_path)  # the re-import accepts the deals


def test_export_deals_an_unknown_card_to_a_live_player_without_an_entry(tmp_path: Path) -> None:
    """PHH requires every player still in to be dealt before the street's betting."""
    hand = _native_hand("stud_hilo_split.phh")
    del hand.holecards["SEVENTH"]["p2"]  # a parser that never recorded the river card

    exported = export_hand_to_phh(hand)

    assert _deals(exported, tmp_path)[-2:] == ["d dh p1 6h", "d dh p2 ??"]
    _reimport(exported, tmp_path)


def test_export_deals_no_stud_card_once_the_hand_is_over(tmp_path: Path) -> None:
    """A fold that leaves one player ends the hand: no later street is dealt."""
    hand = _native_hand("razz.phh")  # p3 folds on fourth street, leaving p2 alone

    exported = export_hand_to_phh(hand)

    assert len(_deals(exported, tmp_path)) == 5  # three on third, two on fourth
    _reimport(exported, tmp_path)


def test_export_deals_no_stud_card_to_a_player_folded_on_an_earlier_street(tmp_path: Path) -> None:
    """A parser may keep recording a folded player's cards; PHH refuses to deal them."""
    hand = _native_hand("stud_hi.phh")
    hand.holecards["FOURTH"]["p1"] = (["2c"], ["0x", "0x", "2c"])  # p1 folded on third street

    exported = export_hand_to_phh(hand)

    assert [deal for deal in _deals(exported, tmp_path) if " p1 " in deal] == ["d dh p1 ????2c"]
    _reimport(exported, tmp_path)


def test_export_deals_the_hero_river_card_from_the_open_slot(tmp_path: Path) -> None:
    """The hero's seventh-street card sits in the open slot, not at the closed slot's end."""
    hand = _native_hand("stud_hilo_split.phh")
    hand.hero = "p1"
    hand.holecards["SEVENTH"]["p1"] = (["6h"], ["Ad", "2d", "3c", "4c", "9h", "Th"])

    exported = export_hand_to_phh(hand)

    assert _deals(exported, tmp_path)[-2:] == ["d dh p1 6h", "d dh p2 8d"]
    _reimport(exported, tmp_path)


def test_a_call_above_the_street_level_is_refused_explicitly() -> None:
    """A call putting in more than the street level has no bare-cc PHH form."""
    document = next(item for item in iter_documents(FIXTURES / "nl_holdem_side_pots.phh") if isinstance(item, PHHDocument))
    hand = build_hand(document)
    del hand._phh_source_data
    street = hand.actions["PREFLOP"]
    index = next(i for i, action in enumerate(street) if action[1] == "calls")
    player, _, amount, all_in = street[index]
    street[index] = (player, "calls", amount + Decimal(1), all_in)

    capability = phh_export_capability(hand)
    assert not capability.supported
    assert f"calls {amount + 1}" in capability.reason
    assert "bare call as" in capability.reason
    with pytest.raises(PHHImportError, match="bare call as"):
        export_hand_to_phh(hand)


def test_a_full_big_blind_call_over_a_short_all_in_blind_is_refused() -> None:
    """The PartyPoker fixture calls the full big blind over a short all-in posted big blind.

    PHH reads the street level from what was posted, so the native call has no lossless
    form: a bare ``cc`` would come back as the shorter posted amount. The export refuses
    it explicitly instead of emitting a document that reimports into a different hand.
    """
    from fpdb_3_legacy.Configuration import Config  # noqa: PLC0415
    from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker  # noqa: PLC0415

    path = (
        Path(__file__).parent.parent
        / "regression-test-files" / "cash" / "PartyPoker" / "Flop"
        / "NLHE-USD-0.01-0.02-20100731.bigBlindIsForcedAllIn.txt"
    )
    parser = PartyPoker(config=Config(), in_path=str(path), autostart=True)
    hand = parser.getProcessedHands()[0]

    capability = phh_export_capability(hand)
    assert not capability.supported
    assert "calls 0.02" in capability.reason
    assert "bare call as 0.01" in capability.reason
    with pytest.raises(PHHImportError, match="bare call as 0.01"):
        export_hand_to_phh(hand)


PRESERVED_STAKES_DOCUMENT = """variant = "NT"
antes = [0, 0]
blinds_or_straddles = [1, 2]
min_bet = 1
starting_stacks = [100, 100]
players = ["Alice", "Bob"]
actions = [
  "d dh p1 AsKs",
  "d dh p2 QhJd",
  "p2 cc",
  "p1 cc",
  "d db 2s3h4d",
  "p1 cbr 1",
  "p2 cc",
  "d db 9c",
  "p1 cc",
  "p2 cc",
  "d db Ts",
  "p1 cc",
  "p2 cc",
  "p1 sm AsKs",
  "p2 sm QhJd",
]
winnings = [6, 0]
"""


def test_a_preserved_source_hand_keeps_its_own_stakes_on_export(tmp_path: Path) -> None:
    """A PHH-imported hand re-emits its source document, stakes included.

    The importer derives gametype bb from the blinds (2) but validates betting
    against the document's min_bet (1), so the non-all-in flop bet of 1 imports.
    The export must not refuse it: the preserved document is re-emitted verbatim
    and round-trips. Without the source data the same hand model is genuinely
    inexpressible at bb = 2 stakes, and the walk still refuses it.
    """
    source = tmp_path / "stakes.phh"
    source.write_text(PRESERVED_STAKES_DOCUMENT, encoding="utf-8")
    hand = build_hand(next(item for item in iter_documents(source) if isinstance(item, PHHDocument)))
    assert hand.gametype["bb"] == Decimal(2)  # derived from the blinds, not from min_bet

    capability = phh_export_capability(hand)
    assert capability.supported, capability.reason
    exported = export_hand_to_phh(hand)
    rebuilt_path = tmp_path / "rebuilt.phh"
    rebuilt_path.write_text(exported, encoding="utf-8")
    rebuilt = build_hand(next(item for item in iter_documents(rebuilt_path) if isinstance(item, PHHDocument)))
    assert compare_hand_semantics(hand, rebuilt) is None

    del hand._phh_source_data
    with pytest.raises(PHHImportError, match="requires a raise to at least 2"):
        export_hand_to_phh(hand)


def test_native_round_trip_matches_a_cumulative_bracket_stud_hand(tmp_path: Path) -> None:
    """Cumulative-bracket hole cards compare by known cards, not by slot (#1220).

    A parser that keeps every card known before a street in the open slot and
    leaves the closed slot empty stores the same knowledge as the PHH adapter's
    per-street entries; the native comparison canonicalizes both to the running
    known cards, so the round trip matches. Each player's last street card is
    absent from the mutation, as the convention only shows it in the next
    street's bracket, and the export mirrors that exactly.
    """
    hand = _native_hand("stud_hi.phh")
    hand.holecards = {
        "THIRD": {"p1": ([], []), "p2": (["Ah", "Ad"], []), "p3": ([], [])},
        "FOURTH": {"p2": (["Ah", "Ad", "9c"], []), "p3": (["Kd"], [])},
        "FIFTH": {"p2": (["Ah", "Ad", "9c", "4h"], []), "p3": (["Kd", "Ks"], [])},
        "SIXTH": {"p2": (["Ah", "Ad", "9c", "4h", "7s"], []), "p3": (["Kd", "Ks", "3d"], [])},
    }

    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)

    assert compare_native_round_trip(hand, rebuilt) is None


def test_native_round_trip_canonicalizes_the_completion_kind_but_not_a_reraise(tmp_path: Path) -> None:
    """A third-street raise facing only the bring-in is a completion (#1220).

    Room parsers label it 'raises' where the PHH importer labels it
    'completes'; the amounts already agree, so the native comparison
    canonicalizes the label on both sides. The re-raise over the completion
    faces a bet above the bring-in and keeps its 'raises' label on both
    sides, so the normalization cannot blanket-rewrite third-street raises.
    """
    hand = _native_hand("razz.phh")
    row = hand.actions["THIRD"][1]
    assert row[1] == "completes"
    hand.actions["THIRD"][1] = (row[0], "raises", *row[2:])  # a room parser's label

    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)

    assert compare_native_round_trip(hand, rebuilt) is None
    assert rebuilt.actions["THIRD"][1][1] == "completes"
    assert rebuilt.actions["THIRD"][2][1] == "raises"  # the re-raise, on both sides


def test_native_round_trip_ignores_unknown_card_placeholders(tmp_path: Path) -> None:
    """An unknown card recorded as '0x' on one side and not recorded on the other (#1220)."""
    hand = _native_hand("stud_hi.phh")
    hand.holecards["THIRD"]["p1"] = (["2c"], [])  # the parser recorded no down cards

    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)

    assert rebuilt.holecards["THIRD"]["p1"] == (["2c"], ["0x", "0x"])
    assert compare_native_round_trip(hand, rebuilt) is None


def test_native_round_trip_still_diverges_on_different_known_cards(tmp_path: Path) -> None:
    """The normalizations hide representation, never a different known card (#1220)."""
    hand = _native_hand("stud_hi.phh")
    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)
    rebuilt.holecards["FOURTH"]["p2"][0][0] = "4s"  # was '4h'

    difference = compare_native_round_trip(hand, rebuilt)

    assert difference is not None
    assert difference["field"].startswith("holecards.FOURTH")


def test_native_round_trip_still_diverges_on_a_street_shift(tmp_path: Path) -> None:
    """A card known one street later on one side is a real difference (#1220)."""
    hand = _native_hand("stud_hi.phh")
    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)
    rebuilt.holecards["FOURTH"]["p2"], rebuilt.holecards["FIFTH"]["p2"] = (
        rebuilt.holecards["FIFTH"]["p2"],
        rebuilt.holecards["FOURTH"]["p2"],
    )

    difference = compare_native_round_trip(hand, rebuilt)

    assert difference is not None
    assert difference["field"].startswith("holecards.FOURTH")


def test_native_round_trip_still_diverges_on_a_mislabeled_reraise(tmp_path: Path) -> None:
    """Only a raise facing the bring-in is canonicalized; a re-raise label stands (#1220)."""
    hand = _native_hand("razz.phh")
    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)
    row = rebuilt.actions["THIRD"][2]
    assert row[1] == "raises"
    rebuilt.actions["THIRD"][2] = (row[0], "completes", *row[2:])  # mislabel the re-raise

    difference = compare_native_round_trip(hand, rebuilt)

    assert difference is not None
    assert difference["field"] == "actions.THIRD[2][1]"


def test_stud_known_cards_ignore_the_up_down_split() -> None:
    """The split is not compared: the hole-card conventions disagree on it (#1220).

    Re-slotting the same known cards of the same streets — everything in the
    open slot, closed empty — canonicalizes to the same running known cards.
    """
    from fpdb_3_legacy.phh_export import _stud_known_cards

    hand = _native_hand("stud_hi.phh")
    per_street = _stud_known_cards(hand)
    for street, players in hand.holecards.items():
        for name, (open_cards, closed_cards) in players.items():
            hand.holecards[street][name] = (list(open_cards) + list(closed_cards), [])

    assert _stud_known_cards(hand) == per_street


def test_stud_first_difference_report_is_deterministic_across_hash_seeds() -> None:
    """The reported first difference must not depend on PYTHONHASHSEED (#1220).

    _stud_known_cards built its per-street player mapping by iterating a set,
    so when several players' known cards differ, which player's difference was
    reported first varied with the hash seed — and tools/corpus/run.py records
    that report in the baseline, making identical runs look like changes.
    """
    code = (
        "import sys; sys.path.insert(0, '.')\n"
        "from types import SimpleNamespace\n"
        "from fpdb_3_legacy.phh_export import _first_difference, _stud_known_cards\n"
        "def hand(alice, bob):\n"
        "    return SimpleNamespace(holecards={'THIRD': {'Alice': (alice, []), 'Bob': (bob, [])}})\n"
        "left = _stud_known_cards(hand(['As'], ['Ks']))\n"
        "right = _stud_known_cards(hand(['Ah'], ['Kd']))\n"
        "print(_first_difference(left, right, 'holecards')['field'])\n"
    )
    root = Path(__file__).resolve().parent.parent
    fields = set()
    for seed in ("0", "1", "2", "3", "42"):
        env = dict(
            os.environ,
            PYTHONHASHSEED=seed,
            PYTHONPATH=str(root) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        )
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        result = subprocess.run(  # nosec B603 - fixed argv, no shell
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            env=env,
            cwd=root,
            check=True,
        )
        fields.add(result.stdout.strip())
    assert fields == {"holecards.THIRD.Alice[0]"}, fields


# -- dead-money posts (#1232) -----------------------------------------------------------


def _add_dead_post(hand: Any, name: str, kind: str, amount: Decimal, winner: str) -> None:
    """Book a dead post the way a room parser does: common money, won by the winner."""
    hand.actions["BLINDSANTES"].append((name, kind, amount, False))
    hand.pot.addCommonMoney(name, amount)
    hand.stacks[name] -= amount
    for entry in hand.collected:
        if entry[0] == winner:
            entry[1] = str(Decimal(entry[1]) + amount)
    hand.collectees[winner] = hand.collectees.get(winner, Decimal(0)) + amount
    hand.totalcollected += amount


def test_a_second_small_blind_round_trips_as_a_pooled_ante(tmp_path: Path) -> None:
    """A dead post is common money; PHH carries it as a pooled ante, which the
    importer books as common money too, so the hand round-trips whole (#1232)."""
    hand = _native_hand("nl_holdem_side_pots.phh")
    _add_dead_post(hand, "Dee", "secondsb", Decimal(5), "Ann")

    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)

    assert compare_native_round_trip(hand, rebuilt) is None


def test_the_dead_post_comparison_still_diverges_on_a_different_amount(tmp_path: Path) -> None:
    """Canonicalizing the dead-post kinds must not hide a real money difference."""
    hand = _native_hand("nl_holdem_side_pots.phh")
    _add_dead_post(hand, "Dee", "secondsb", Decimal(5), "Ann")
    rebuilt = _reimport(export_hand_to_phh(hand), tmp_path)
    row = next(row for row in rebuilt.actions["BLINDSANTES"] if row[0] == "Dee")
    rebuilt.actions["BLINDSANTES"][rebuilt.actions["BLINDSANTES"].index(row)] = (
        row[0],
        row[1],
        row[2] + Decimal(1),
        row[3],
    )

    difference = compare_native_round_trip(hand, rebuilt)

    assert difference is not None
    assert difference["field"].startswith("actions.BLINDSANTES")


def test_export_refuses_a_both_post_whose_live_blind_sits_out_of_position() -> None:
    """The live part of a both-blinds post is a blind; out of position PHH would
    read it back as a straddle and move the action order, so the hand is refused."""
    hand = _native_hand("nl_holdem_side_pots.phh")
    hand.actions["BLINDSANTES"].append(("Dee", "both", Decimal(15), False))

    with pytest.raises(PHHImportError, match="where PHH reads a straddle"):
        export_hand_to_phh(hand)


def test_export_refuses_a_post_kind_it_cannot_represent() -> None:
    """Posted money is never dropped silently: an unknown post kind refuses."""
    hand = _native_hand("nl_holdem_side_pots.phh")
    hand.actions["BLINDSANTES"].append(("Dee", "dead blind", Decimal(5), False))

    with pytest.raises(PHHImportError, match="cannot represent"):
        export_hand_to_phh(hand)


def test_export_splits_a_both_post_into_its_dead_and_live_parts() -> None:
    """A both post in big-blind position exports as a pooled ante for the dead
    small-blind part and a big blind for the live part."""
    import tomllib

    hand = _native_hand("nl_holdem_side_pots.phh")
    rows = hand.actions["BLINDSANTES"]
    rows[rows.index(next(row for row in rows if row[0] == "Ben"))] = ("Ben", "both", Decimal(15), False)

    data = tomllib.loads(export_hand_to_phh(hand))

    assert data["antes"] == [0, 5, 0, 0]
    assert data["blinds_or_straddles"] == [5, 10, 0, 0]
