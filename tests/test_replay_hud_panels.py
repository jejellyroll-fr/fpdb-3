"""Which dynamic panels a seat shows on a replay frame (#986)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from fpdb_3_legacy.hud_situation import HudSituationContext, HudSituationResolver, PanelRule, load_default_resolver
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION, SEAT_FOLDED
from fpdb_3_legacy.replay_hud_panels import is_table_rule, panel_resolver, panel_selection, street_context


class Frame:
    """The parts of a ReplayContext a panel is chosen from: alice acts, bob waits, carol folded."""

    def __init__(self, **spot: Any) -> None:
        self.hud = HudSituationContext(**spot)
        self.actor, self.phase = "alice", PHASE_PRE_ACTION

    def hud_for(self, name: str) -> HudSituationContext | None:
        return self.hud if name == self.actor else None

    def seat(self, name: str) -> Any:
        return SimpleNamespace(status=SEAT_FOLDED if name == "carol" else "waiting")


def rule(panel: str, priority: int = 10, **when: Any) -> PanelRule:
    return PanelRule(panel=panel, rule_id=panel, when=when, priority=priority)


@pytest.mark.parametrize(
    ("pot_type", "panel", "absent"),
    [
        ("single_raised", "preflop_facing_open", "preflop_facing_three_bet"),
        ("three_bet", "preflop_facing_three_bet", "preflop_facing_open"),
    ],
)
def test_the_shipped_rules_read_a_raise_as_the_tables_do(pot_type: str, panel: str, absent: str) -> None:
    frame = Frame(street="preflop", pot_type=pot_type, facing_action="raises", to_call=300, position="CO")

    chosen = panel_selection(load_default_resolver(), frame, "alice", {"n": 100}).panels

    assert panel in chosen
    assert absent not in chosen


def test_after_the_flop_the_pot_keeps_its_name() -> None:
    frame = Frame(street="flop", pot_type="three_bet")
    assert street_context(frame).pot_type == "three_bet"


def test_only_the_player_to_act_gets_the_panels_of_the_decision() -> None:
    resolver = HudSituationResolver(
        [rule("street", street="flop"), rule("decision", 40, street="flop", is_preflop_aggressor=False)], enabled=True
    )
    frame = Frame(street="flop", pot_type="single_raised", is_preflop_aggressor=False)

    assert "decision" in panel_selection(resolver, frame, "alice").panels
    assert panel_selection(resolver, frame, "bob").panels == ("street",)
    assert panel_selection(resolver, frame, "carol") is None, "a folded seat has no situation left"


def test_a_rule_about_one_seat_is_no_table_rule() -> None:
    assert is_table_rule(rule("a", street="turn", pot_type="three_bet"))
    assert not is_table_rule(rule("b", street="turn", in_position=True))


def test_the_rules_are_the_profiles_own_and_a_broken_set_costs_nothing() -> None:
    rules = [PanelRule(panel="core", rule_id="always", profile="mine")]
    config = SimpleNamespace(get_replay_panel_rules=lambda: (rules, "core"))
    assert [found.panel for found in panel_resolver(config, "mine").rules] == ["core"]
    assert panel_resolver(config, "another") is None

    def broken() -> Any:
        raise ValueError("malformed rule")

    assert panel_resolver(SimpleNamespace(get_replay_panel_rules=broken), "mine") is None
