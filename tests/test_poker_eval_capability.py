"""What the equity engine of this checkout is, and what it can answer (#1059).

The native backend is a git pin, not a floor: `pyproject.toml` names one tag, and
the wheels the CI installs are built from that tag. Two things can therefore rot
without a single test failing -- the pin could be moved back to a tag that has no
hand-feature API while the adapter keeps importing it, or a future tag could
change that API's shape while the adapter keeps reading the old keys.

This module pins both ends: the declared tag is at least the one that exposes the
typed Omaha hand features, and the installed engine answers with the interface the
adapter is written against. It runs without the engine by skipping, so a checkout
without the native backend stays green -- but a checkout *with* an older engine
fails here rather than three layers down.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from fpdb_3_legacy.equity import load_poker_eval

REPO = Path(__file__).resolve().parent.parent

#: The tag that first exposed the typed Omaha hand features to Python
#: (poker-eval #618/#619), which is what the Omaha analytics of #1059 read.
MINIMUM_HAND_FEATURES_TAG = (1, 3, 5)

#: `pe_hand_features.h`'s own API version, carried into Python as
#: `hand_features_version()`. A change here is a change of shape, not of build.
HAND_FEATURES_VERSION = 1

#: The keys the adapter reads, named once so a rename upstream is one failure here
#: rather than an AttributeError inside a report.
HAND_FEATURE_KEYS = frozenset(
    {
        "evaluated",
        "made",
        "made_name",
        "made_value",
        "detail",
        "detail_name",
        "is_nuts",
        "nut_flush",
        "blockers",
        "blocker_names",
        "flush_draw",
        "straight_draw",
        "straight_draw_name",
        "combo_draw",
        "double_flush_draw",
        "straight_outs",
        "redraw",
        "connectivity",
        "connectivity_name",
        "suit_shape",
        "distinct_ranks",
        "paired_ranks",
        "trips_ranks",
        "rank_components",
        "broadway_count",
        "hole_count",
    },
)

#: Board facts the adapter reads to describe a texture once rather than per hand.
BOARD_FEATURE_KEYS = frozenset(
    {
        "card_count",
        "distinct_ranks",
        "paired",
        "monotone",
        "flush_possible",
        "nut_flush_card",
        "nut_straight_top",
        "straight_windows",
        "rank_count",
        "suit_count",
    },
)

#: A rainbow board, so the hand-feature fixture is not about draws.
BOARD = ("Ah", "Kd", "7c", "2s", "9h")
#: Four hole cards, the only size PLO4 uses.
HAND = ("As", "Ks", "Qd", "Jc")


def declared_tag() -> tuple[int, ...]:
    """The version of the declared and locked poker-eval source."""
    document = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    pins = [requirement for requirement in document["project"]["dependencies"]
            if requirement.startswith("pypoker-eval")]
    assert len(pins) == 1, "expected one pypoker-eval dependency"
    ref = pins[0].rsplit("@", 1)[-1]
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", ref)
    if match:
        version = match.group(1)
    else:
        assert re.fullmatch(r"[0-9a-f]{40}", ref), f"invalid pypoker-eval pin: {ref!r}"
        lock = tomllib.loads((REPO / "uv.lock").read_text(encoding="utf-8"))
        packages = [package for package in lock["package"] if package["name"] == "pypoker-eval"]
        assert len(packages) == 1
        assert packages[0]["source"]["git"].endswith(f"?rev={ref}#{ref}")
        version = packages[0]["version"]
    return tuple(int(part) for part in version.split("."))


def test_the_declared_pin_can_answer_the_omaha_features() -> None:
    """A pin below the hand-feature tag would ship an adapter with nothing behind it."""
    assert declared_tag() >= MINIMUM_HAND_FEATURES_TAG


def test_the_test_extra_pins_the_same_tag() -> None:
    """Two extras naming two tags is how a CI job and a developer disagree."""
    document = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    pins = {
        requirement
        for group in document["project"].get("optional-dependencies", {}).values()
        for requirement in group
        if requirement.startswith("pypoker-eval")
    }
    assert len(pins) <= 1, f"the extras disagree about the engine: {sorted(pins)}"


class TestTheInstalledEngine:
    """The engine this checkout actually loads, skipped when it has none."""

    @pytest.fixture
    def engine(self):
        backend = load_poker_eval()
        if backend is None:
            pytest.skip("the native equity backend is not installed")
        return backend

    def test_it_answers_a_hand_features_version(self, engine) -> None:
        assert engine.hand_features_version() == HAND_FEATURES_VERSION

    def test_it_describes_a_board(self, engine) -> None:
        board = engine.hand_features_board(list(BOARD))

        assert isinstance(board, dict)
        assert BOARD_FEATURE_KEYS <= set(board)
        assert board["card_count"] == len(BOARD)
        # The binding carries the C fields as they are: a flag is 0 or 1, not a bool.
        assert board["paired"] == 0

    def test_it_classifies_an_omaha_hand(self, engine) -> None:
        """Exactly two hole and three board cards, which is the rule the panels state."""
        features = engine.hand_features(list(BOARD), list(HAND))

        assert isinstance(features, dict)
        assert HAND_FEATURE_KEYS <= set(features)
        assert features["hole_count"] == len(HAND)
        # Likewise: `evaluated` is the C flag, 1 once the board has three cards.
        assert features["evaluated"] == 1
        assert features["made_name"], "a made hand on a full board must be named"
        assert features["made_value"] > 0

    def test_it_batches_the_same_answer(self, engine) -> None:
        """The batch path is what a report uses; it must agree with the single path."""
        single = engine.hand_features(list(BOARD), list(HAND))
        batch = engine.hand_features_batch(list(BOARD), [list(HAND)])

        assert batch[0] == single

    def test_it_refuses_a_hole_card_on_the_board(self, engine) -> None:
        """A duplicate card is a bug in the caller, not a hand to classify."""
        with pytest.raises(ValueError):
            engine.hand_features(list(BOARD), ["Ah", "Ks", "Qd", "Jc"])

    def test_it_reads_the_side_of_the_pot_and_not_a_game_name(self, engine) -> None:
        """Since 1.3.6 the `side` argument is validated, so a game name is refused.

        `hand_state.py` passed its game there ("holdem") and 1.3.3 answered anyway
        because it ignored the argument; every call site names the pot's side now.
        """
        seven = [*HAND[:2], *BOARD]  # how hand_state reads a made hand: no board apart
        assert engine.best_hand("hi", seven)[0]
        with pytest.raises(ValueError, match="side must be 'hi' or 'low'"):
            engine.best_hand("holdem", seven)
