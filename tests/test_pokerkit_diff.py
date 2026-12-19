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


def test_stud_hands_skip_the_action_comparison() -> None:
    """Stud and draw keep the money comparison only, until their own
    canonicalization exists."""
    from fpdb_3_legacy.pokerkit_diff import _action_difference

    text = (FIXTURES / "stud_hi.phh").read_text(encoding="utf-8")
    hand = pokerkit_diff._fpdb_hand(text)

    assert _action_difference(text, hand) is None
