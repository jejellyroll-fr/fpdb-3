"""Which dynamic panels (#298) each seat shows on one replay frame.

The rules are the ones the profile has in HUD Preferences, resolved by the HUD's
own :class:`~fpdb_3_legacy.hud_situation.HudSituationResolver`; what differs from
a table is where the situation comes from. A table has a live feed, or the last
imported hand. A replay knows the exact decision in front of the player to act
(#984), and knows that the other seats have none.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields, replace
from typing import Any, Final

from fpdb_3_legacy.hud_situation import HudSituationContext, HudSituationResolver, PanelSelection
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_context import SEAT_FOLDED, ReplayContext

log = get_logger("replay_hud")

#: What the whole table knows of a spot: the fields that are nobody's in particular.
_TABLE_FIELDS: Final = (
    "site",
    "game",
    "limit",
    "seats",
    "players",
    "tournament",
    "street",
    "street_index",
    "pot_type",
    "players_in_hand",
    "multiway",
)


#: The pot before the raise a player faces, by the pot that raise made.
_POT_BEFORE_THE_RAISE: Final = {"single_raised": "unopened", "three_bet": "single_raised"}


def panel_resolver(config: Any, profile: str) -> HudSituationResolver | None:
    """The panel rules one profile has, or ``None`` when it has none.

    The live switch, the consent (#647) and the room policy (#756) are about
    tables being played: the replayer is a post-session screen with a switch of
    its own (#986), and nothing it shows reaches a table, so they are not asked.
    """
    try:
        rules, fallback = config.get_replay_panel_rules()
    except Exception:  # noqa: BLE001 - a broken rule set must not cost the HUD
        log.warning("Could not read the HUD panel rules for the replayer", exc_info=True)
        return None
    resolver = HudSituationResolver(rules, fallback=str(fallback or ""), enabled=True).for_profile(profile)
    return resolver if resolver.rules else None


def rule_context(spot: HudSituationContext) -> HudSituationContext:
    """A decision in the words the panel rules are written in.

    Before the flop the rules name the pot as it was before the raise being
    faced: an unopened pot facing a raise is an open, a single raised one a
    3-bet. The situation model names the pot that raise made. The live feed
    translates the same two (``_on_winamax_table_update``), so one set of rules
    reads both.
    """
    if spot.street != "preflop":
        return spot
    return replace(spot, pot_type=_POT_BEFORE_THE_RAISE.get(spot.pot_type, spot.pot_type))


def street_context(context: ReplayContext | None) -> HudSituationContext | None:
    """The frame's spot as the whole table sees it, for the seats that are not acting."""
    if context is None or context.hud is None:
        return None
    spot = rule_context(context.hud)
    known = {field.name for field in fields(HudSituationContext)}
    return HudSituationContext(**{name: getattr(spot, name) for name in _TABLE_FIELDS if name in known})


def is_table_rule(rule: Any) -> bool:
    """Whether a rule states only what the whole table knows.

    :func:`street_context` leaves the fields of the acting seat at their default
    -- not an aggressor, nothing to call -- and a default is not a fact about a
    waiting seat: a rule that tests one of them must not match there.
    """
    when = getattr(rule, "when", None) or {}
    return all(name in _TABLE_FIELDS for name in when)


def panel_selection(
    resolver: HudSituationResolver | None,
    context: ReplayContext | None,
    player: str,
    samples: Mapping[str, Any] | None = None,
) -> PanelSelection | None:
    """The panels of one seat, or ``None`` to leave it the profile's static blocks.

    The player to act gets the panels of the decision in front of them. A seat
    still in the hand gets those of the street, from the rules that name nothing
    else. A seat that folded has no situation left, and never borrows the actor's.
    """
    if resolver is None or context is None:
        return None
    spot = context.hud_for(player)
    if spot is not None:
        return resolver.resolve(rule_context(spot), samples=samples)
    seat = context.seat(player)
    table = street_context(context)
    if table is None or seat is None or seat.status == SEAT_FOLDED:
        return None
    rules = [rule for rule in resolver.rules if is_table_rule(rule)]
    if not rules:
        return None
    return HudSituationResolver(rules, fallback=resolver.fallback, enabled=True).resolve(table, samples=samples)


__all__ = ["is_table_rule", "panel_resolver", "panel_selection", "rule_context", "street_context"]
