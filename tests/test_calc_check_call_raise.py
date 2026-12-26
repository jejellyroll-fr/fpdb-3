#!/usr/bin/env python3
"""Test suite for calcCheckCallRaise function in DerivedStats module.

This module tests the calcCheckCallRaise functionality which calculates
check-call and check-raise statistics for players based on hand actions.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fpdb_3_legacy import derived_stats_postflop as derived_stats_postflop_module
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.DerivedStats import MIN_ACTIONS_FOR_CHECK_CALL_RAISE, DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


class TestCalcCheckCallRaise:
    """Test suite for calcCheckCallRaise function."""

    def setup_method(self):
        """Set up test fixtures."""
        self.derived_stats = DerivedStats()
        self.derived_stats.handsplayers = {}

    @staticmethod
    def parse_native_fixture(name: str):
        fixture = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "holdem" / name
        hands = PokerStars(config=Config(), in_path=str(fixture), autostart=True).getProcessedHands()
        assert len(hands) == 1, f"expected one hand in synthetic native fixture {name}"
        return hands[0]

    def create_mock_hand(self, action_streets=None, actions=None):
        """Create a mock hand object with specified actions."""
        hand = Mock()
        hand.actionStreets = action_streets or ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"]
        hand.actions = actions or {}
        return hand

    def test_no_handsplayers_attribute(self):
        """Test that function returns early if handsplayers attribute doesn't exist."""
        derived_stats = DerivedStats()
        # Don't set handsplayers attribute
        hand = self.create_mock_hand()

        # Should return without error
        derived_stats.calcCheckCallRaise(hand)

    @pytest.mark.parametrize(
        ("fixture", "expected_chance", "expected_done"),
        [
            ("check_raise_short_all_in_after_check.txt", 0, 0),
            ("check_raise_multiway_all_in_with_responder.txt", 1, 0),
            ("check_raise_normal_bet_after_check.txt", 1, 0),
            ("check_raise_through_after_check.txt", 0, 0),
            ("check_raise_after_check.txt", 1, 1),
        ],
    )
    def test_native_decision_timeline_check_raise_v2(self, fixture, expected_chance, expected_done) -> None:
        """Synthetic PokerStars histories exercise parser → legal timeline → stat."""
        hand = self.parse_native_fixture(fixture)
        self.derived_stats.handsplayers = {player[1]: {} for player in hand.players}

        self.derived_stats.calcCheckCallRaise(hand)

        hero = self.derived_stats.handsplayers["Hero"]
        assert hero["street1CheckRaiseChanceV2"] == expected_chance
        assert hero["street1CheckRaiseDoneV2"] == expected_done
        # HandsPlayers declares these BOOLEAN; PostgreSQL refuses an integer.
        stored = [
            value
            for player_stats in self.derived_stats.handsplayers.values()
            for name, value in player_stats.items()
            if name.endswith("V2")
        ]
        assert stored
        assert all(value is None or isinstance(value, bool) for value in stored)
        if fixture == "check_raise_short_all_in_after_check.txt":
            # Keep the legacy combined counters unchanged for old consumers.
            assert hero["street1CheckCallRaiseChance"] is True
            assert hero["street1CheckCallDone"] is True
            assert hero["street1CheckRaiseDone"] is False

    def test_native_call_with_unknown_raise_rights_is_not_recorded_as_false(self) -> None:
        hand = self.parse_native_fixture("check_raise_normal_bet_after_check.txt")
        # Remove both seat sources to make the producer timeline unavailable
        # while preserving the parsed actions.
        hand.players = []
        hand._source_seats = ()
        hand._verified_source_seats = {}
        self.derived_stats.handsplayers = {"Hero": {}, "Short": {}}

        self.derived_stats.calcCheckCallRaise(hand)

        hero = self.derived_stats.handsplayers["Hero"]
        assert hero["street1CheckRaiseChanceV2"] is None
        assert hero["street1CheckRaiseDoneV2"] is None
        assert hero["street1CheckCallDone"] is True

    @pytest.mark.parametrize("response", ["calls", "folds", "raises"])
    def test_unknown_fixed_limit_draw_rights_are_outcome_independent(self, response) -> None:
        """Unknown check-raise rights cannot be inferred from the response.

        This reproduces the Wave 5 selection bias: the existing NL Hold'em-only
        timeline cannot classify this Triple Draw Fixed Limit decision. All
        three identical pre-action prefixes must remain unknown until a rule
        profile supplies legal rights, regardless of the eventual action.
        """
        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "DRAWONE"],
            actions={
                "PREFLOP": [],
                "DRAWONE": [
                    ("checker", "discards", None, None, False),
                    ("checker", "checks", None, None, False),
                    ("opponent", "bets", 2, None, False),
                    ("checker", response, 4 if response == "raises" else 2, None, False),
                ],
            },
        )
        hand.gametype = {"base": "draw", "category": "27_3draw", "limitType": "fl"}
        self.derived_stats.handsplayers = {"checker": {}, "opponent": {}}

        self.derived_stats.calcCheckCallRaise(hand)

        checker = self.derived_stats.handsplayers["checker"]
        assert checker["street1CheckRaiseChanceV2"] is None
        assert checker["street1CheckRaiseDoneV2"] is None

    def test_known_fixed_limit_draw_outcomes_aggregate_to_one_of_three(self, monkeypatch) -> None:
        """Synthetic canonical decision snapshots produce the 1/3 frequency.

        The legal TRUE snapshot is supplied as a stub here; the separate
        fixed-limit eligibility tests own rule replay and provenance.
        """
        monkeypatch.setattr(
            derived_stats_postflop_module,
            "hand_decision_timeline",
            lambda hand: SimpleNamespace(
                decisions={("DRAWONE", 3): SimpleNamespace(can_raise=True)},
                unsupported_reason=None,
            ),
        )
        totals = {"opportunities": 0, "raises": 0}
        for response in ("calls", "folds", "raises"):
            hand = self.create_mock_hand(
                action_streets=["BLINDSANTES", "PREFLOP", "DRAWONE"],
                actions={
                    "PREFLOP": [],
                    "DRAWONE": [
                        ("checker", "discards", None, None, False),
                        ("checker", "checks", None, None, False),
                        ("opponent", "bets", 2, None, False),
                        ("checker", response, 4 if response == "raises" else 2, None, False),
                    ],
                },
            )
            self.derived_stats.handsplayers = {"checker": {}, "opponent": {}}

            self.derived_stats.calcCheckCallRaise(hand)

            checker = self.derived_stats.handsplayers["checker"]
            totals["opportunities"] += checker["street1CheckRaiseChanceV2"]
            totals["raises"] += checker["street1CheckRaiseDoneV2"]

        assert totals == {"opportunities": 3, "raises": 1}
        assert totals["raises"] / totals["opportunities"] == pytest.approx(1 / 3)

    def test_no_actions_for_player(self):
        """Test that no stats are set if player has no actions on street."""
        self.derived_stats.handsplayers = {"player1": {}}

        flop_actions = []  # No actions for any player

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # No check-call-raise stats should be added
        assert "street1CheckCallRaiseChance" not in self.derived_stats.handsplayers["player1"]

    def test_insufficient_actions(self):
        """Test that no stats are set if player has less than MIN_ACTIONS_FOR_CHECK_CALL_RAISE actions."""
        self.derived_stats.handsplayers = {"player1": {}}

        # Only one action (less than MIN_ACTIONS_FOR_CHECK_CALL_RAISE)
        flop_actions = [("player1", "checks", None, None, False)]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # No check-call-raise stats should be added
        assert "street1CheckCallRaiseChance" not in self.derived_stats.handsplayers["player1"]

    def test_first_action_not_check(self):
        """Test that no stats are set if player's first action is not a check."""
        self.derived_stats.handsplayers = {"player1": {}}

        # First action is not a check
        flop_actions = [
            ("player1", "bets", 100, None, False),
            ("player1", "calls", 200, None, False),
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # No check-call-raise stats should be added
        assert "street1CheckCallRaiseChance" not in self.derived_stats.handsplayers["player1"]

    def test_check_call_opportunity_initialization(self):
        """Test that check-call-raise opportunity is properly initialized."""
        self.derived_stats.handsplayers = {"player1": {}}

        # Check followed by fold (no call or raise)
        flop_actions = [
            ("player1", "checks", None, None, False),
            ("player1", "folds", None, None, False),
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # Should initialize all three stats
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallRaiseChance"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallDone"] is False
        assert self.derived_stats.handsplayers["player1"]["street1CheckRaiseDone"] is False

    def test_check_call_done(self):
        """Test that check-call done is set when player checks then calls."""
        self.derived_stats.handsplayers = {"player1": {}}

        flop_actions = [
            ("player1", "checks", None, None, False),
            ("player1", "calls", 100, None, False),
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        assert self.derived_stats.handsplayers["player1"]["street1CheckCallRaiseChance"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallDone"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckRaiseDone"] is False

    def test_check_raise_done(self):
        """Test that check-raise done is set when player checks then raises."""
        self.derived_stats.handsplayers = {"player1": {}}

        flop_actions = [
            ("player1", "checks", None, None, False),
            ("player1", "raises", 200, None, False),
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        assert self.derived_stats.handsplayers["player1"]["street1CheckCallRaiseChance"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallDone"] is False
        assert self.derived_stats.handsplayers["player1"]["street1CheckRaiseDone"] is True

    @pytest.mark.parametrize("street,street_index", [("DRAWONE", 1), ("DRAWTWO", 2), ("DRAWTHREE", 3)])
    @pytest.mark.parametrize("draw_action", ["stands pat", "discards"])
    @pytest.mark.parametrize("response,expected_suffix", [("calls", "CheckCallDone"), ("raises", "CheckRaiseDone")])
    def test_draw_action_before_first_betting_check(self, street, street_index, draw_action, response, expected_suffix):
        """Draw choices must not hide the first betting check."""
        self.derived_stats.handsplayers = {"player1": {}}
        flop_actions = [
            ("player1", draw_action, None, None, False),
            ("player1", "checks", None, None, False),
            ("opponent", "bets", 100, None, False),
            ("player1", response, 200 if response == "raises" else 100, None, False),
        ]
        draw_streets = ["DRAWONE", "DRAWTWO", "DRAWTHREE"][:street_index]
        action_streets = ["BLINDSANTES", "PREFLOP", *draw_streets]
        hand = self.create_mock_hand(action_streets=action_streets, actions={"PREFLOP": [], street: flop_actions})

        self.derived_stats.calcCheckCallRaise(hand)

        player_stats = self.derived_stats.handsplayers["player1"]
        assert player_stats[f"street{street_index}CheckCallRaiseChance"] is True
        assert player_stats[f"street{street_index}{expected_suffix}"] is True

    def test_draw_action_then_check_through_has_no_response_done(self):
        self.derived_stats.handsplayers = {"player1": {}}
        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "DRAW1"],
            actions={
                "PREFLOP": [],
                "DRAW1": [("player1", "stands pat", None, None, False), ("player1", "checks", None, None, False)],
            },
        )

        self.derived_stats.calcCheckCallRaise(hand)

        player_stats = self.derived_stats.handsplayers["player1"]
        assert "street1CheckCallRaiseChance" not in player_stats
        assert "street1CheckCallDone" not in player_stats
        assert "street1CheckRaiseDone" not in player_stats

    def test_missing_draw_street_actions_do_not_create_opportunities(self):
        self.derived_stats.handsplayers = {"player1": {}}
        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "DRAWONE", "DRAWTWO", "DRAWTHREE"],
            actions={"PREFLOP": [], "DRAWONE": [], "DRAWTHREE": [("player1", "stands pat", None, None, False)]},
        )

        self.derived_stats.calcCheckCallRaise(hand)

        assert all(not key.endswith("CheckCallRaiseChance") for key in self.derived_stats.handsplayers["player1"])

    def test_check_then_multiple_actions(self):
        """Test that only the first subsequent action after check is considered."""
        self.derived_stats.handsplayers = {"player1": {}}

        # Check, call, then raise - should only register the call
        flop_actions = [
            ("player1", "checks", None, None, False),
            ("player1", "calls", 100, None, False),
            ("player1", "raises", 200, None, False),  # This should be ignored
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        assert self.derived_stats.handsplayers["player1"]["street1CheckCallDone"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckRaiseDone"] is False

    def test_multiple_streets(self):
        """Test check-call-raise calculation across multiple streets."""
        self.derived_stats.handsplayers = {"player1": {}}

        flop_actions = [
            ("player1", "checks", None, None, False),
            ("player1", "calls", 100, None, False),
        ]
        turn_actions = [
            ("player1", "checks", None, None, False),
            ("player1", "raises", 200, None, False),
        ]
        river_actions = [
            ("player1", "checks", None, None, False),
            ("player1", "folds", None, None, False),
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"],
            actions={
                "PREFLOP": [],
                "FLOP": flop_actions,
                "TURN": turn_actions,
                "RIVER": river_actions,
            },
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # Flop: check-call
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallRaiseChance"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallDone"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckRaiseDone"] is False

        # Turn: check-raise
        assert self.derived_stats.handsplayers["player1"]["street2CheckCallRaiseChance"] is True
        assert self.derived_stats.handsplayers["player1"]["street2CheckCallDone"] is False
        assert self.derived_stats.handsplayers["player1"]["street2CheckRaiseDone"] is True

        # River: check-fold (no call or raise)
        assert self.derived_stats.handsplayers["player1"]["street3CheckCallRaiseChance"] is True
        assert self.derived_stats.handsplayers["player1"]["street3CheckCallDone"] is False
        assert self.derived_stats.handsplayers["player1"]["street3CheckRaiseDone"] is False

    def test_multiple_players(self):
        """Test check-call-raise calculation for multiple players."""
        self.derived_stats.handsplayers = {"player1": {}, "player2": {}, "player3": {}}

        flop_actions = [
            ("player1", "checks", None, None, False),
            ("player2", "bets", 100, None, False),
            ("player3", "checks", None, None, False),
            ("player1", "calls", 100, None, False),  # check-call
            ("player3", "raises", 300, None, False),  # check-raise
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # player1: check-call
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallRaiseChance"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallDone"] is True
        assert self.derived_stats.handsplayers["player1"]["street1CheckRaiseDone"] is False

        # player2: no check-call-raise opportunity (didn't check first)
        assert "street1CheckCallRaiseChance" not in self.derived_stats.handsplayers["player2"]

        # player3: check-raise
        assert self.derived_stats.handsplayers["player3"]["street1CheckCallRaiseChance"] is True
        assert self.derived_stats.handsplayers["player3"]["street1CheckCallDone"] is False
        assert self.derived_stats.handsplayers["player3"]["street1CheckRaiseDone"] is True

    def test_existing_stats_preservation(self):
        """Test that existing stats are preserved when initializing new ones."""
        self.derived_stats.handsplayers = {
            "player1": {
                "street1CheckCallRaiseChance": True,  # Already exists
                "existingstat": "value",
            }
        }

        flop_actions = [
            ("player1", "checks", None, None, False),
            ("player1", "calls", 100, None, False),
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # Existing stats should be preserved
        assert self.derived_stats.handsplayers["player1"]["existingstat"] == "value"
        # New stats should be set
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallDone"] is True

    def test_limited_streets_processing(self):
        """Test that only up to 4 streets are processed (flop, turn, river, 7th)."""
        self.derived_stats.handsplayers = {"player1": {}}

        # Create hand with many streets
        action_streets = ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER", "7TH", "8TH", "9TH"]
        actions = {
            "PREFLOP": [],
            "FLOP": [("player1", "checks", None, None, False), ("player1", "calls", 100, None, False)],
            "TURN": [("player1", "checks", None, None, False), ("player1", "calls", 200, None, False)],
            "RIVER": [("player1", "checks", None, None, False), ("player1", "calls", 400, None, False)],
            "7TH": [("player1", "checks", None, None, False), ("player1", "calls", 800, None, False)],
            "8TH": [
                ("player1", "checks", None, None, False),
                ("player1", "calls", 1600, None, False),
            ],  # Should be ignored
            "9TH": [
                ("player1", "checks", None, None, False),
                ("player1", "calls", 3200, None, False),
            ],  # Should be ignored
        }

        hand = self.create_mock_hand(action_streets=action_streets, actions=actions)

        self.derived_stats.calcCheckCallRaise(hand)

        # Should have stats for streets 1-4 only
        assert "street1CheckCallRaiseChance" in self.derived_stats.handsplayers["player1"]
        assert "street2CheckCallRaiseChance" in self.derived_stats.handsplayers["player1"]
        assert "street3CheckCallRaiseChance" in self.derived_stats.handsplayers["player1"]
        assert "street4CheckCallRaiseChance" in self.derived_stats.handsplayers["player1"]
        # Should not have stats for street5 and beyond
        assert "street5CheckCallRaiseChance" not in self.derived_stats.handsplayers["player1"]

    def test_mixed_action_sequences(self):
        """Test various action sequences after initial check."""
        self.derived_stats.handsplayers = {
            "checker_folder": {},
            "checker_caller": {},
            "checker_raiser": {},
            "checker_better": {},  # Check then bet (not call/raise)
        }

        flop_actions = [
            ("checker_folder", "checks", None, None, False),
            ("checker_caller", "checks", None, None, False),
            ("checker_raiser", "checks", None, None, False),
            ("checker_better", "checks", None, None, False),
            ("checker_folder", "folds", None, None, False),
            ("checker_caller", "calls", 100, None, False),
            ("checker_raiser", "raises", 300, None, False),
            ("checker_better", "bets", 150, None, False),  # Should not count as call or raise
        ]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # All should have the opportunity
        for player in ["checker_folder", "checker_caller", "checker_raiser", "checker_better"]:
            assert self.derived_stats.handsplayers[player]["street1CheckCallRaiseChance"] is True

        # Only caller should have CheckCallDone
        assert self.derived_stats.handsplayers["checker_folder"]["street1CheckCallDone"] is False
        assert self.derived_stats.handsplayers["checker_caller"]["street1CheckCallDone"] is True
        assert self.derived_stats.handsplayers["checker_raiser"]["street1CheckCallDone"] is False
        assert self.derived_stats.handsplayers["checker_better"]["street1CheckCallDone"] is False

        # Only raiser should have CheckRaiseDone
        assert self.derived_stats.handsplayers["checker_folder"]["street1CheckRaiseDone"] is False
        assert self.derived_stats.handsplayers["checker_caller"]["street1CheckRaiseDone"] is False
        assert self.derived_stats.handsplayers["checker_raiser"]["street1CheckRaiseDone"] is True
        assert self.derived_stats.handsplayers["checker_better"]["street1CheckRaiseDone"] is False

    def test_min_actions_constant(self):
        """Test that the MIN_ACTIONS_FOR_CHECK_CALL_RAISE constant is used correctly."""
        self.derived_stats.handsplayers = {"player1": {}}

        # Create exactly MIN_ACTIONS_FOR_CHECK_CALL_RAISE actions
        flop_actions = []
        for i in range(MIN_ACTIONS_FOR_CHECK_CALL_RAISE):
            if i == 0:
                flop_actions.append(("player1", "checks", None, None, False))
            else:
                flop_actions.append(("player1", "calls", 100, None, False))

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"], actions={"PREFLOP": [], "FLOP": flop_actions}
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # Should have stats (exactly at minimum threshold)
        assert self.derived_stats.handsplayers["player1"]["street1CheckCallRaiseChance"] is True

        # Test with one less action
        self.derived_stats.handsplayers = {"player1": {}}
        flop_actions_insufficient = flop_actions[:-1]  # Remove one action

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"],
            actions={"PREFLOP": [], "FLOP": flop_actions_insufficient},
        )

        self.derived_stats.calcCheckCallRaise(hand)

        # Should not have stats (below minimum threshold)
        assert "street1CheckCallRaiseChance" not in self.derived_stats.handsplayers["player1"]


if __name__ == "__main__":
    # Run tests with pytest
    pytest.main([__file__, "-v"])
