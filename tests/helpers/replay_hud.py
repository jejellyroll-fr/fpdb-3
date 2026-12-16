"""Stand-in point-in-time readouts for the dynamic replay HUD's tests (#986).

The panel renders what :mod:`fpdb_3_legacy.hud_point_in_time` returns; a test
that rendered a real read would be testing the provider again. These helpers
build the same records by hand -- one population per seat, its values, and the
coverage behind them -- so a panel test says exactly what a seat was read on.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fpdb_3_legacy.hud_point_in_time import Coverage, PointInTimeStats, PopulationMetadata
from fpdb_3_legacy.replay_hud_model import HudProfile, resolve_profile
from fpdb_3_legacy.replay_population import GameProfile, ReplayHand, ReplayPopulationSpec, SeatProfile
from fpdb_3_legacy.replay_stat_inventory import (
    AVAILABLE,
    FACTS_CONTEXT,
    MANUAL_ENTRIES,
    StatEntry,
    StatReading,
)

CUTOFF = datetime(2026, 5, 1, 12, 0, 0)


def spec_for(player: str, *, context: tuple[tuple[str, Any], ...] = ()) -> ReplayPopulationSpec:
    """The population a test says a seat was read on."""
    return ReplayPopulationSpec(
        hand=ReplayHand(site="PokerStars", hand_no="1", db_hand_id=1, cutoff=CUTOFF),
        game=GameProfile(category="holdem", limit_type="nl", currency="USD", big_blind=100),
        seat=SeatProfile(table_size=6),
        player=player,
        player_id=abs(hash(player)) % 1000,
        context=context,
    )


def reading(
    name: str,
    value: float | None,
    sample: float | None = 10.0,
    *,
    availability: str = AVAILABLE,
) -> StatReading:
    """One value as the provider hands it over."""
    entry = MANUAL_ENTRIES.get(name) or StatEntry(name, name, FACTS_CONTEXT, "bp")
    return StatReading(entry, value, sample, availability=availability, reason="" if value is not None else "none")


def stats_for(
    player: str,
    values: dict[str, StatReading],
    *,
    hands: int = 120,
    decisions: int = 300,
    context: tuple[tuple[str, Any], ...] = (),
) -> PointInTimeStats:
    """A readout as the provider returns one: values, and the population behind them."""
    spec = spec_for(player, context=context)
    return PointInTimeStats(
        spec=spec,
        values=values,
        population=PopulationMetadata(
            spec=spec,
            coverage=Coverage(
                hands=hands,
                decisions=decisions,
                decision_hands=hands,
                earliest=CUTOFF - timedelta(days=30),
                latest=CUTOFF - timedelta(minutes=5),
            ),
        ),
    )


def profile(name: str = "holdem_cg_expert", names: tuple[str, ...] | None = None) -> HudProfile:
    """One HUD profile, from the stat names a stat set lists."""
    return resolve_profile(name, names if names is not None else ("vpip", "pfr", "n", "ffreq1"))
