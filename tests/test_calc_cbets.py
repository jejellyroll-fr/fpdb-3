#!/usr/bin/env python3
"""Test suite for calcCBets function in DerivedStats module.

This module tests the calcCBets functionality which calculates continuation bet
statistics for players based on hand actions.
"""

from unittest.mock import Mock

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats


class TestCalcCBets:
    """Test suite for calcCBets function."""

    def setup_method(self):
        """Set up test fixtures."""
        self.derived_stats = DerivedStats()
        self.derived_stats.handsplayers = {}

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
        derived_stats.calcCBets(hand)

    def test_no_preflop_aggressor(self):
        """Test that function returns early if no preflop aggressor found."""
        self.derived_stats.handsplayers = {"player1": {}}

        # No preflop actions
        hand = self.create_mock_hand(actions={"PREFLOP": []})

        self.derived_stats.calcCBets(hand)

        # No cbet stats should be added
        assert "street1CBChance" not in self.derived_stats.handsplayers["player1"]

    def test_preflop_aggressor_identification(self):
        """Test that preflop aggressor is correctly identified."""
        self.derived_stats.handsplayers = {"player1": {}, "player2": {}}

        # player2 is last aggressor preflop
        preflop_actions = [
            ("player1", "calls", 100, None, False),
            ("player2", "raises", 200, None, False),
            ("player1", "calls", 200, None, False),
        ]

        flop_actions = [("player1", "checks", 0, None, False), ("player2", "checks", 0, None, False)]
        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"],
            actions={"PREFLOP": preflop_actions, "FLOP": flop_actions},
        )

        self.derived_stats.calcCBets(hand)

        # player2 should have cbet chance on flop
        assert self.derived_stats.handsplayers["player2"]["street1CBChance"] is True
        # player1 should not have cbet chance
        assert "street1CBChance" not in self.derived_stats.handsplayers["player1"]

    def test_cbet_chance_initialization(self):
        """Test that cbet chance and done stats are properly initialized."""
        self.derived_stats.handsplayers = {"aggressor": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [("aggressor", "checks", 0, None, False)]

        hand = self.create_mock_hand(
            action_streets=["BLINDSANTES", "PREFLOP", "FLOP"],
            actions={"PREFLOP": preflop_actions, "FLOP": flop_actions},
        )

        self.derived_stats.calcCBets(hand)

        # Should initialize both chance and done stats
        assert self.derived_stats.handsplayers["aggressor"]["street1CBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is False

    def test_no_cbet_chance_on_a_street_the_aggressor_did_not_play(self):
        """A street with no action from the aggressor is no c-bet opportunity (#791).

        It covers a hand won preflop (no flop dealt) and an aggressor all-in
        before the street, who cannot bet it.
        """
        self.derived_stats.handsplayers = {"aggressor": {}, "caller": {}}
        preflop_actions = [("aggressor", "raises", 200, None, False), ("caller", "folds")]
        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": [], "TURN": [], "RIVER": []})

        self.derived_stats.calcCBets(hand)

        for street in (1, 2, 3):
            assert self.derived_stats.handsplayers["aggressor"][f"street{street}CBChance"] is False

    def test_cbet_chance_stops_at_the_last_street_played(self):
        """A hand that ends on the flop gives a flop chance only (#791)."""
        self.derived_stats.handsplayers = {"aggressor": {}, "caller": {}}
        preflop_actions = [("aggressor", "raises", 200, None, False), ("caller", "calls", 200, None, False)]
        flop_actions = [
            ("caller", "checks", 0, None, False),
            ("aggressor", "bets", 300, None, False),
            ("caller", "folds"),
        ]
        hand = self.create_mock_hand(
            actions={"PREFLOP": preflop_actions, "FLOP": flop_actions, "TURN": [], "RIVER": []}
        )

        self.derived_stats.calcCBets(hand)

        stats = self.derived_stats.handsplayers["aggressor"]
        assert stats["street1CBChance"] is True
        assert stats["street1CBDone"] is True
        assert stats["street2CBChance"] is False
        assert stats["street3CBChance"] is False

    def test_cbet_done_when_betting(self):
        """Test that cbet done is set when aggressor bets on flop."""
        self.derived_stats.handsplayers = {"aggressor": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [("aggressor", "bets", 150, None, False)]

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)

        assert self.derived_stats.handsplayers["aggressor"]["street1CBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is True

    def test_cbet_done_when_raising(self):
        """Test that cbet done is set when aggressor raises on flop."""
        self.derived_stats.handsplayers = {"aggressor": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [("aggressor", "raises", 300, None, False)]

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)

        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is True

    def test_no_cbet_when_not_betting(self):
        """Test that cbet done is False when aggressor doesn't bet."""
        self.derived_stats.handsplayers = {"aggressor": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [("aggressor", "checks", None, None, False)]

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)

        assert self.derived_stats.handsplayers["aggressor"]["street1CBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is False

    def test_multiple_streets(self):
        """Test cbet calculation across multiple streets."""
        self.derived_stats.handsplayers = {"aggressor": {}, "caller": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [("aggressor", "bets", 150, None, False)]
        turn_actions = [("aggressor", "bets", 300, None, False)]
        river_actions = [("aggressor", "bets", 300, None, False)]

        hand = self.create_mock_hand(
            actions={
                "PREFLOP": preflop_actions,
                "FLOP": flop_actions,
                "TURN": turn_actions,
                "RIVER": river_actions,
            }
        )

        self.derived_stats.calcCBets(hand)

        # Flop: chance and done
        assert self.derived_stats.handsplayers["aggressor"]["street1CBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is True

        # Turn: the flop aggressor's called c-bet carries to the turn.
        assert self.derived_stats.handsplayers["aggressor"]["street2CBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street2CBDone"] is True

        # River: chance and done
        assert self.derived_stats.handsplayers["aggressor"]["street3CBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street3CBDone"] is True

    def test_checked_through_flop_turn_lead_is_delayed_cbet(self):
        """A turn lead after a checked-through flop is delayed, not a barrel."""
        self.derived_stats.handsplayers = {"aggressor": {}, "caller": {}}
        hand = self.create_mock_hand(
            actions={
                "PREFLOP": [("aggressor", "raises", 200, None, False)],
                "FLOP": [("caller", "checks", None, None, False), ("aggressor", "checks", None, None, False)],
                "TURN": [("aggressor", "bets", 300, None, False)],
            },
        )

        self.derived_stats.calcCBets(hand)

        assert self.derived_stats.handsplayers["aggressor"]["street1CBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is False
        assert self.derived_stats.handsplayers["aggressor"]["street2CBChance"] is False
        assert self.derived_stats.handsplayers["aggressor"]["street2CBDone"] is False
        assert self.derived_stats.handsplayers["aggressor"]["street2DelayedCBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street2DelayedCBDone"] is True

    def test_turn_cbet_uses_last_flop_aggressor(self):
        """The last flop raiser carries initiative into the turn."""
        self.derived_stats.handsplayers = {"pfr": {}, "caller": {}}
        hand = self.create_mock_hand(
            actions={
                "PREFLOP": [("pfr", "raises", 200, None, False)],
                "FLOP": [
                    ("pfr", "bets", 150, None, False),
                    ("caller", "raises", 450, None, False),
                    ("pfr", "calls", 450, None, False),
                ],
                "TURN": [("caller", "bets", 600, None, False)],
            },
        )

        self.derived_stats.calcCBets(hand)

        assert self.derived_stats.handsplayers["caller"]["street2CBChance"] is True
        assert self.derived_stats.handsplayers["caller"]["street2CBDone"] is True
        assert self.derived_stats.handsplayers["pfr"]["street2CBChance"] is False

    def test_fold_to_cbet_chance(self):
        """Test that fold to cbet chance is set for players facing cbets."""
        self.derived_stats.handsplayers = {"aggressor": {}, "opponent1": {}, "opponent2": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [
            ("aggressor", "bets", 150, None, False),
            ("opponent1", "folds", None, None, False),
            ("opponent2", "calls", 150, None, False),
        ]

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)

        # opponent1 should have fold to cbet chance and done
        assert self.derived_stats.handsplayers["opponent1"]["foldToStreet1CBChance"] is True
        assert self.derived_stats.handsplayers["opponent1"]["foldToStreet1CBDone"] is True

        # opponent2 should have fold to cbet chance but not done
        assert self.derived_stats.handsplayers["opponent2"]["foldToStreet1CBChance"] is True
        assert "foldToStreet1CBDone" not in self.derived_stats.handsplayers["opponent2"]

    def test_no_fold_to_cbet_when_no_action(self):
        """Test that fold to cbet is not set if player doesn't act after cbet."""
        self.derived_stats.handsplayers = {"aggressor": {}, "opponent": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [("aggressor", "bets", 150, None, False)]  # opponent doesn't act

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)

        # opponent should not have fold to cbet stats
        assert "foldToStreet1CBChance" not in self.derived_stats.handsplayers["opponent"]

    def test_existing_stats_preservation(self):
        """Test that existing stats are preserved when initializing new ones."""
        self.derived_stats.handsplayers = {
            "aggressor": {
                "street1CBChance": True,  # Already exists
                "existingstat": "value",
            }
        }

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [("aggressor", "bets", 150, None, False)]

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)

        # Existing stats should be preserved
        assert self.derived_stats.handsplayers["aggressor"]["existingstat"] == "value"
        # New stats should be set
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is True

    def test_bet_vs_raise_identification(self):
        """Test that both bets and raises count as cbets."""
        self.derived_stats.handsplayers = {"aggressor": {}}

        # Test with 'bets' action
        preflop_actions = [("aggressor", "bets", 200, None, False)]
        flop_actions = [("aggressor", "bets", 150, None, False)]

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is True

        # Reset and test with 'raises' action
        self.derived_stats.handsplayers = {"aggressor": {}}
        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [("aggressor", "raises", 150, None, False)]

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is True

    def test_limited_streets_processing(self):
        """Test that only up to 4 streets are processed (flop, turn, river, 7th)."""
        self.derived_stats.handsplayers = {"aggressor": {}}

        # Create hand with many streets
        action_streets = ["PREFLOP", "FLOP", "TURN", "RIVER", "7TH", "8TH", "9TH"]
        actions = {
            "PREFLOP": [("aggressor", "raises", 200, None, False)],
            "FLOP": [("aggressor", "bets", 150, None, False)],
            "TURN": [("aggressor", "bets", 300, None, False)],
            "RIVER": [("aggressor", "bets", 600, None, False)],
            "7TH": [("aggressor", "bets", 1200, None, False)],
            "8TH": [("aggressor", "bets", 2400, None, False)],  # Should be ignored
            "9TH": [("aggressor", "bets", 4800, None, False)],  # Should be ignored
        }

        hand = self.create_mock_hand(action_streets=action_streets, actions=actions)

        self.derived_stats.calcCBets(hand)

        # Should have stats for streets 1-4 only
        assert "street1CBChance" in self.derived_stats.handsplayers["aggressor"]
        assert "street2CBChance" in self.derived_stats.handsplayers["aggressor"]
        assert "street3CBChance" in self.derived_stats.handsplayers["aggressor"]
        assert "street4CBChance" in self.derived_stats.handsplayers["aggressor"]
        # Should not have stats for street5 and beyond
        assert "street5CBChance" not in self.derived_stats.handsplayers["aggressor"]

    def test_complex_multiway_action(self):
        """Test complex scenario with multiple players and actions."""
        self.derived_stats.handsplayers = {"aggressor": {}, "caller": {}, "folder": {}, "raiser": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [
            ("aggressor", "bets", 150, None, False),  # Cbet
            ("caller", "calls", 150, None, False),  # Doesn't fold
            ("folder", "folds", None, None, False),  # Folds to cbet
            ("raiser", "raises", 450, None, False),  # Doesn't fold
        ]

        hand = self.create_mock_hand(actions={"PREFLOP": preflop_actions, "FLOP": flop_actions})

        self.derived_stats.calcCBets(hand)

        # Aggressor should have cbet done
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is True

        # All opponents should have fold to cbet chance
        assert self.derived_stats.handsplayers["caller"]["foldToStreet1CBChance"] is True
        assert self.derived_stats.handsplayers["folder"]["foldToStreet1CBChance"] is True
        assert self.derived_stats.handsplayers["raiser"]["foldToStreet1CBChance"] is True

        # Only folder should have fold to cbet done
        assert "foldToStreet1CBDone" not in self.derived_stats.handsplayers["caller"]
        assert self.derived_stats.handsplayers["folder"]["foldToStreet1CBDone"] is True
        assert "foldToStreet1CBDone" not in self.derived_stats.handsplayers["raiser"]

    def test_aggressor_folds_no_cbet_chance_on_later_streets(self):
        """Test that aggressor who folds doesn't get CBet chance on later streets."""
        self.derived_stats.handsplayers = {"aggressor": {}, "opponent1": {}, "opponent2": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [
            ("opponent1", "bets", 150, None, False),  # Donk bet
            ("aggressor", "folds", None, None, False),  # Aggressor folds on flop
            ("opponent2", "calls", 150, None, False),
        ]
        turn_actions = [
            ("opponent1", "bets", 300, None, False),
            ("opponent2", "calls", 300, None, False),
        ]

        hand = self.create_mock_hand(
            actions={
                "PREFLOP": preflop_actions,
                "FLOP": flop_actions,
                "TURN": turn_actions,
            }
        )

        self.derived_stats.calcCBets(hand)

        # A donk lead before the PFR removes the c-bet opportunity.
        assert self.derived_stats.handsplayers["aggressor"]["street1CBChance"] is False
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is False

        # Aggressor should NOT have CBet chance on turn (street2) because they folded
        assert self.derived_stats.handsplayers["aggressor"]["street2CBChance"] is False
        assert self.derived_stats.handsplayers["aggressor"]["street2CBDone"] is False

    def test_aggressor_folds_late_in_hand(self):
        """Test aggressor folding after making CBet on earlier street."""
        self.derived_stats.handsplayers = {"aggressor": {}, "opponent": {}}

        preflop_actions = [("aggressor", "raises", 200, None, False)]
        flop_actions = [
            ("aggressor", "bets", 150, None, False),  # CBet on flop
            ("opponent", "calls", 150, None, False),
        ]
        turn_actions = [
            ("opponent", "bets", 300, None, False),  # Opponent leads turn
            ("aggressor", "folds", None, None, False),  # Aggressor folds
        ]
        river_actions = []

        hand = self.create_mock_hand(
            actions={
                "PREFLOP": preflop_actions,
                "FLOP": flop_actions,
                "TURN": turn_actions,
                "RIVER": river_actions,
            }
        )

        self.derived_stats.calcCBets(hand)

        # Flop: CBet made
        assert self.derived_stats.handsplayers["aggressor"]["street1CBChance"] is True
        assert self.derived_stats.handsplayers["aggressor"]["street1CBDone"] is True

        # The opponent led the turn before the PFR acted, so no barrel chance.
        assert self.derived_stats.handsplayers["aggressor"]["street2CBChance"] is False
        assert self.derived_stats.handsplayers["aggressor"]["street2CBDone"] is False

        # River: No chance because folded on turn
        assert self.derived_stats.handsplayers["aggressor"]["street3CBChance"] is False
        assert self.derived_stats.handsplayers["aggressor"]["street3CBDone"] is False


if __name__ == "__main__":
    # Run tests with pytest
    pytest.main([__file__, "-v"])
