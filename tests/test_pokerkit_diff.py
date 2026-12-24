"""Differential validation of PHH hands against PokerKit (#385).

PokerKit is not a dependency of fpdb, so the whole module skips without it.
Run from the repository root with PokerKit installed:

    uv run --no-project --with pokerkit python -m pytest tests/test_pokerkit_diff.py
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy import pokerkit_diff
from fpdb_3_legacy.pokerkit_diff import (
    available,
    compare_snapshots,
    diff_hand,
    fpdb_snapshot,
    pokerkit_snapshot,
)

pokerkit = pytest.importorskip("pokerkit", reason="PokerKit is an optional tool, not a dependency")

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "phh"
PHH_FIXTURES = tuple(sorted(FIXTURES.glob("*.phh")))


def test_pokerkit_is_available() -> None:
    assert available()


@pytest.mark.parametrize("fixture", PHH_FIXTURES, ids=lambda path: path.stem)
def test_every_phh_fixture_agrees_with_pokerkit(fixture: Path) -> None:
    """Both engines derive the same net result per player on every fixture."""
    result = diff_hand(fixture.read_text(encoding="utf-8"))

    assert result["outcome"] == "match", result["detail"]


def test_the_comparator_reports_a_corrupted_payoff_with_its_player() -> None:
    """Corruption between the engines is caught with the player and amounts."""
    text = (FIXTURES / "nl_holdem_side_pots.phh").read_text(encoding="utf-8")
    left = pokerkit_snapshot(text)
    right = fpdb_snapshot(text)
    right["payoffs"]["Ben"] += Decimal(1)

    difference = compare_snapshots(left, right)

    assert difference is not None
    assert difference["field"] == "payoffs"
    assert difference["player"] == "Ben"
    assert difference["pokerkit"] == str(left["payoffs"]["Ben"])
    assert difference["fpdb"] == str(right["payoffs"]["Ben"])


def test_the_comparator_reports_a_player_only_one_engine_knows() -> None:
    left = {"payoffs": {"Ann": Decimal(1)}}
    right = {"payoffs": {"Ann": Decimal(1), "Ben": Decimal(-1)}}

    difference = compare_snapshots(left, right)

    assert difference is not None
    assert difference["player"] == "Ben"
    assert difference["pokerkit"] == "None"


def test_equal_snapshots_have_no_difference() -> None:
    snapshot = {"payoffs": {"Ann": Decimal(1), "Ben": Decimal(-1)}}

    assert compare_snapshots(snapshot, dict(snapshot)) is None


def test_a_declared_winning_fpdb_cannot_verify_is_refused_not_trusted() -> None:
    """PokerKit echoes a declaration; fpdb verifies it, so the corrupted hand is
    classified fpdb-refused rather than compared against an echo."""
    text = (FIXTURES / "nl_holdem_side_pots.phh").read_text(encoding="utf-8")
    corrupted = text.replace("winnings = [720, 0, 0, 0]", "winnings = [999, 0, 0, 0]")

    result = diff_hand(corrupted)

    assert result["outcome"] == "fpdb-refused"
    assert "collected from a pot of" in result["detail"]


@pytest.mark.parametrize("step", ["_fpdb_hand", "_fpdb_snapshot_of", "fpdb_action_stream"])
def test_a_crash_of_fpdb_is_an_error_not_a_refusal(monkeypatch: pytest.MonkeyPatch, step: str) -> None:
    def failing(*_args: object) -> None:
        raise RuntimeError("injected")

    monkeypatch.setattr(pokerkit_diff, step, failing)

    result = diff_hand((FIXTURES / "nl_holdem_side_pots.phh").read_text(encoding="utf-8"))

    assert result == {"outcome": "fpdb-error", "detail": "RuntimeError: injected"}


def test_a_hand_pokerkit_cannot_play_is_classified() -> None:
    text = (FIXTURES / "nl_holdem_side_pots.phh").read_text(encoding="utf-8")
    corrupted = text.replace('variant = "NT"', 'variant = "XX"')

    result = diff_hand(corrupted)

    assert result["outcome"] == "pokerkit-error"


def test_the_missing_pokerkit_path_is_classified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pokerkit_diff, "available", lambda: False)
    text = (FIXTURES / "nl_holdem_side_pots.phh").read_text(encoding="utf-8")

    result = diff_hand(text)

    assert result["outcome"] == "pokerkit-missing"


def test_the_snapshot_reads_the_play_not_the_declaration() -> None:
    """PokerKit's winnings field echoes the declaration; the snapshot must not.

    A corrupted declaration leaves the played payoffs untouched, which is what
    makes the comparison independent of what a document claims.
    """
    text = (FIXTURES / "nl_holdem_side_pots.phh").read_text(encoding="utf-8")
    corrupted = text.replace("winnings = [720, 0, 0, 0]", "winnings = [999, 0, 0, 0]")

    assert pokerkit_snapshot(corrupted)["payoffs"] == pokerkit_snapshot(text)["payoffs"]


# -- the action stream -------------------------------------------------------------------


def test_action_streams_agree_on_a_fixture() -> None:
    """Both engines walk the same betting actions, in the same order."""
    from fpdb_3_legacy.pokerkit_diff import fpdb_action_stream, pokerkit_action_stream

    text = (FIXTURES / "nl_holdem_heads_up.phh").read_text(encoding="utf-8")
    hand = pokerkit_diff._fpdb_hand(text)

    assert pokerkit_action_stream(text) == fpdb_action_stream(hand)


def test_an_action_corruption_is_reported_with_its_street_player_and_amount() -> None:
    from fpdb_3_legacy.pokerkit_diff import compare_action_streams, fpdb_action_stream, pokerkit_action_stream

    text = (FIXTURES / "nl_holdem_heads_up.phh").read_text(encoding="utf-8")
    hand = pokerkit_diff._fpdb_hand(text)
    left = pokerkit_action_stream(text)
    right = fpdb_action_stream(hand)
    index = next(i for i, entry in enumerate(right) if entry[2] == "raise-to")
    street, player, verb, amount = right[index]
    right[index] = (street, player, verb, amount + Decimal(1))

    difference = compare_action_streams(left, right)

    assert difference is not None
    assert difference["field"] == "actions"
    assert difference["index"] == index
    assert difference["fpdb"][1] == player
    assert difference["pokerkit"][3] == str(amount)


def test_an_action_stream_length_difference_is_reported() -> None:
    from fpdb_3_legacy.pokerkit_diff import compare_action_streams

    stream = [("PREFLOP", "Ann", "fold", None)]
    difference = compare_action_streams(stream, [])

    assert difference is not None
    assert difference["fpdb"] is None
    assert difference["pokerkit"][1] == "Ann"


STUD_DRAW_FIXTURES = (
    "stud_hi.phh",
    "stud_hilo_split.phh",
    "razz.phh",
    "single_draw.phh",
    "triple_draw_all_in_runout.phh",
    "triple_draw_yockey_arieh.phh",
    "badugi.phh",
)


@pytest.mark.parametrize("fixture", STUD_DRAW_FIXTURES)
def test_stud_and_draw_action_streams_agree_on_every_fixture(fixture: str) -> None:
    """Both engines walk the same stud/draw actions, street by street.

    The PokerKit side walks the state_actions pairs (its operations carry no
    street label), the fpdb side its own action streets; bring-ins, completions,
    stands pat and discard counts are canonicalized on both sides.
    """
    from fpdb_3_legacy.pokerkit_diff import fpdb_action_stream, pokerkit_action_stream

    text = (FIXTURES / fixture).read_text(encoding="utf-8")
    hand = pokerkit_diff._fpdb_hand(text)

    assert pokerkit_action_stream(text) == fpdb_action_stream(hand)


def test_a_stud_action_corruption_is_reported_with_its_street_and_player() -> None:
    from fpdb_3_legacy.pokerkit_diff import compare_action_streams, fpdb_action_stream, pokerkit_action_stream

    text = (FIXTURES / "stud_hi.phh").read_text(encoding="utf-8")
    hand = pokerkit_diff._fpdb_hand(text)
    left = pokerkit_action_stream(text)
    right = fpdb_action_stream(hand)
    index = next(i for i, entry in enumerate(right) if entry[0] == "THIRD" and entry[2] == "raise-to")
    street, player, verb, amount = right[index]
    right[index] = (street, player, verb, amount + Decimal(1))

    difference = compare_action_streams(left, right)

    assert difference is not None
    assert difference["field"] == "actions"
    assert difference["index"] == index
    assert difference["fpdb"][0] == "THIRD"
    assert difference["fpdb"][1] == player


def test_a_draw_discard_corruption_is_reported() -> None:
    from fpdb_3_legacy.pokerkit_diff import compare_action_streams, fpdb_action_stream, pokerkit_action_stream

    text = (FIXTURES / "badugi.phh").read_text(encoding="utf-8")
    hand = pokerkit_diff._fpdb_hand(text)
    left = pokerkit_action_stream(text)
    right = fpdb_action_stream(hand)
    index = next(i for i, entry in enumerate(right) if entry[2] == "discard")
    street, player, verb, amount = right[index]
    right[index] = (street, player, verb, amount + Decimal(1))

    difference = compare_action_streams(left, right)

    assert difference is not None
    assert difference["index"] == index
    assert difference["fpdb"][2] == "discard"


# -- forced-post canonicalization -----------------------------------------------------------

# These documents mirror TRIMMED_SHORT_ANTE, UNEVEN_TRIMMED_ANTES and the lone
# big-blind ante of tests/test_phh_import.py. They are inlined rather than
# imported because tests/ is not a package, and rather than added to
# tests/fixtures/phh because that directory feeds the fpdb-phh-fixtures corpus
# baseline, which new files would shift.

TRIMMED_SHORT_ANTE = """
variant = "NT"
antes = [10, 10, 10]
blinds_or_straddles = [1, 2, 0]
min_bet = 2
starting_stacks = [5, 100, 100]
ante_trimming_status = true
actions = [
  "d dh p1 AsAh",
  "d dh p2 2c3d",
  "d dh p3 KsKh",
  "p3 cbr 6",
  "p2 f",
  "d db 7c4d2s",
  "d db Jh",
  "d db 9c",
  "p1 sm AsAh",
  "p3 sm KsKh",
]
"""

UNEVEN_TRIMMED_ANTES = TRIMMED_SHORT_ANTE.replace("antes = [10, 10, 10]", "antes = [10, 20, 10]")

LONE_TRIMMED_ANTE = """
variant = "NT"
antes = [0, 10, 0]
blinds_or_straddles = [1, 2, 0]
min_bet = 2
starting_stacks = [100, 100, 100]
ante_trimming_status = true
actions = ["d dh p1 ????", "d dh p2 ????", "d dh p3 ????", "p3 cbr 6", "p1 f", "p2 f"]
# On the fold-out fpdb returns only the unmatched surplus of the raise and
# counts the matched chips in the pot p3 collects (5), where PokerKit returns
# the whole street bet and pushes only the other players' money (3): the same
# net result under both gross attributions.
winnings = [0, 0, 5]
"""


def test_a_zero_sized_forced_post_is_bookkeeping_not_an_action() -> None:
    """When an ante exhausts a stack the importer still books the blind as a
    zero row, which PokerKit never posts. The stream drops the row."""
    from fpdb_3_legacy.pokerkit_diff import fpdb_action_stream

    text = TRIMMED_SHORT_ANTE + "winnings = [15, 0, 14]\n"
    hand = pokerkit_diff._fpdb_hand(text)
    stream = fpdb_action_stream(hand)

    assert all(amount is None or amount > 0 for _street, _player, _verb, amount in stream)
    assert diff_hand(text)["outcome"] == "match"


def test_a_trimmed_ante_return_is_netted_before_the_streams_compare() -> None:
    """PokerKit records p2's raw ante of 20 and returns the unmatched 10 at
    the ante collection; fpdb records the trimmed 10 directly. Netting the
    posting down to the collected amount makes the streams agree."""
    from fpdb_3_legacy.pokerkit_diff import pokerkit_action_stream

    text = UNEVEN_TRIMMED_ANTES + "winnings = [15, 0, 14]\n"
    posts = [entry for entry in pokerkit_action_stream(text) if entry[0] == "BLINDSANTES"]

    assert ("BLINDSANTES", "p2", "post", Decimal(10)) in posts
    assert diff_hand(text)["outcome"] == "match"


def test_an_ante_trimmed_to_nothing_leaves_no_post_on_either_side() -> None:
    """A lone ante is over the second largest (0) and goes back whole:
    PokerKit's raw posting nets to a zero collected amount, fpdb books no
    ante row at all. Both streams drop the post."""
    from fpdb_3_legacy.pokerkit_diff import fpdb_action_stream, pokerkit_action_stream

    hand = pokerkit_diff._fpdb_hand(LONE_TRIMMED_ANTE)
    fpdb_posts = [entry for entry in fpdb_action_stream(hand) if entry[0] == "BLINDSANTES"]
    pokerkit_posts = [entry for entry in pokerkit_action_stream(LONE_TRIMMED_ANTE) if entry[0] == "BLINDSANTES"]

    assert fpdb_posts == pokerkit_posts
    assert all(entry[1] != "p2" or entry[3] != 10 for entry in pokerkit_posts)
    assert diff_hand(LONE_TRIMMED_ANTE)["outcome"] == "match"


# -- stud/draw forced-post canonicalization -------------------------------------------------

# The stud/draw walk shares the hold'em canonicalization (#1302): it collected
# AntePosting at the raw amounts and sorted the posts without the zero-row
# filter. These documents adapt UNEVEN_TRIMMED_ANTES and the lone trimmed ante
# to stud and to draw. The TRIMMED_SHORT_ANTE analog -- an ante exhausting a
# stack -- is refused by the fpdb importer itself in stud (the all-in low-card
# player cannot post the bring-in), so it never reaches the stream comparison.

STUD_UNEVEN_TRIMMED_ANTES = """
variant = "F7S"
antes = [10, 20, 10]
bring_in = 2
small_bet = 5
big_bet = 10
starting_stacks = [100, 100, 100]
ante_trimming_status = true
actions = [
  "d dh p1 ????2c",
  "d dh p2 ????Ah",
  "d dh p3 ????Kd",
  "p1 pb",
  "p2 cbr 5",
  "p3 f",
  "p1 f",
]
finishing_stacks = [88, 122, 90]
"""

STUD_LONE_TRIMMED_ANTE = """
variant = "F7S"
antes = [0, 10, 0]
bring_in = 2
small_bet = 5
big_bet = 10
starting_stacks = [100, 100, 100]
ante_trimming_status = true
actions = [
  "d dh p1 ????2c",
  "d dh p2 ????Ah",
  "d dh p3 ????Kd",
  "p1 pb",
  "p2 cbr 5",
  "p3 f",
  "p1 f",
]
finishing_stacks = [98, 102, 100]
"""

DRAW_UNEVEN_TRIMMED_ANTES = """
variant = "N2L1D"
antes = [10, 20, 10]
blinds_or_straddles = [5, 10, 0]
min_bet = 10
starting_stacks = [500, 500, 500]
ante_trimming_status = true
actions = [
  "d dh p1 ??????????",
  "d dh p2 ??????????",
  "d dh p3 ??????????",
  "p3 cbr 30",
  "p1 f",
  "p2 f",
]
finishing_stacks = [485, 480, 535]
"""


def test_a_stud_trimmed_ante_return_is_netted_before_the_streams_compare() -> None:
    """PokerKit records p2's raw stud ante of 20 and returns the unmatched 10
    at the ante collection; fpdb records the trimmed 10 directly. Netting the
    posting down to the collected amount makes the streams agree."""
    from fpdb_3_legacy.pokerkit_diff import pokerkit_action_stream

    posts = [entry for entry in pokerkit_action_stream(STUD_UNEVEN_TRIMMED_ANTES) if entry[0] == "BLINDSANTES"]
    assert ("BLINDSANTES", "p2", "post", Decimal(10)) in posts
    assert ("BLINDSANTES", "p2", "post", Decimal(20)) not in posts
    assert diff_hand(STUD_UNEVEN_TRIMMED_ANTES)["outcome"] == "match"


def test_a_stud_ante_trimmed_to_nothing_leaves_no_post_on_either_side() -> None:
    """A lone stud ante is over the second largest (0) and goes back whole:
    PokerKit's raw posting nets to a zero collected amount, fpdb books no ante
    row at all. Both streams drop the post."""
    from fpdb_3_legacy.pokerkit_diff import fpdb_action_stream, pokerkit_action_stream

    hand = pokerkit_diff._fpdb_hand(STUD_LONE_TRIMMED_ANTE)
    fpdb_posts = [entry for entry in fpdb_action_stream(hand) if entry[0] == "BLINDSANTES"]
    pokerkit_posts = [entry for entry in pokerkit_action_stream(STUD_LONE_TRIMMED_ANTE) if entry[0] == "BLINDSANTES"]
    assert fpdb_posts == []
    assert pokerkit_posts == []
    assert diff_hand(STUD_LONE_TRIMMED_ANTE)["outcome"] == "match"


def test_a_draw_trimmed_ante_return_is_netted_before_the_streams_compare() -> None:
    """The same netting on the draw walk: p2's raw ante of 20 nets to the
    collected 10, beside the blind posts both engines record raw."""
    from fpdb_3_legacy.pokerkit_diff import pokerkit_action_stream

    posts = [entry for entry in pokerkit_action_stream(DRAW_UNEVEN_TRIMMED_ANTES) if entry[0] == "BLINDSANTES"]
    assert ("BLINDSANTES", "p2", "post", Decimal(10)) in posts
    assert ("BLINDSANTES", "p2", "post", Decimal(20)) not in posts
    assert diff_hand(DRAW_UNEVEN_TRIMMED_ANTES)["outcome"] == "match"
