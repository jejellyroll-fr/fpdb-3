"""The population a point-in-time HUD statistic is taken on (#985).

A :class:`ReplayPopulationSpec` says which hands a number is counted over: the
hands of one game, at one table-size band, played by one player, before the
instant the replayed hand was dealt. Nothing here reads a database; this module
is the vocabulary the query layer (:mod:`fpdb_3_legacy.replay_population_sql`)
and the provider (:mod:`fpdb_3_legacy.hud_point_in_time`) both speak.

The spec is composed rather than flat, because its four concerns are read,
changed and tested separately:

* :class:`ReplayHand` -- the replayed hand and the cut;
* :class:`GameProfile` -- the game whose hands are comparable;
* :class:`SeatProfile` -- the relative window and the table-size band;
* the player, its id, and the contextual filters of the profile.

The cut is an instant, and the population is the hands whose ``H.startTime`` is
**strictly before** it. A hand id is never a chronology: it follows the order of
import, so a hand played yesterday but imported today has a higher id than this
morning's. Every window is anchored on the cut, never on "now" and never on the
newest hand in the database.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Final

from .action_events import chips_to_cents
from .database_hud_stats import DatabaseHudStatsMixin
from .hud_day import SQL_TIME_FORMAT, as_utc, local_offset, parse_time

#: The version of the rules that decide *what* a point-in-time population is.
#: Bumping it invalidates every cached result: the numbers under it were taken
#: under other rules and must be recomputed, not relabelled.
REPLAY_POPULATION_VERSION: Final = 1

# -- scope ------------------------------------------------------------------

#: A cash-game population (``Gametypes.type``).
SCOPE_RING: Final = "ring"
#: A tournament population, blind levels included in the stakes band.
SCOPE_TOUR: Final = "tour"
SCOPES: Final[frozenset[str]] = frozenset({SCOPE_RING, SCOPE_TOUR})

# -- relative windows -------------------------------------------------------

#: All of the player's history, up to the cutoff.
WINDOW_ALL: Final = "A"
#: The poker day the cutoff falls in, up to the cutoff.
WINDOW_TODAY: Final = "T"
#: The 24 hours before the cutoff: the live HUD's session range, bounded.
WINDOW_SESSION: Final = "S"
WINDOWS: Final[frozenset[str]] = frozenset({WINDOW_ALL, WINDOW_TODAY, WINDOW_SESSION})

#: How long a session is, as the live HUD defines it (``get_hand_1day_ago``:
#: "the latest hand played more than a day ago" starts the current session).
SESSION_LENGTH: Final = timedelta(hours=24)


# ---------------------------------------------------------------------------
# The profile's windows.
# ---------------------------------------------------------------------------


def seat_bounds(style: str, low: int, high: int, table_size: int) -> tuple[int, int]:
    """The seat range a profile aggregates over, from its configured style.

    Delegated to the HUD's own ``seats_style`` rule rather than re-derived: the
    point-in-time population has to cover exactly the tables the live aggregate
    covers, or the marker would show a different sample from the one the HUD
    shows for the same players.
    """
    return DatabaseHudStatsMixin._seat_bounds(style, low, high, table_size)


def poker_day_start(cutoff: datetime, day_start: float) -> datetime:
    """The first instant of the poker day ``cutoff`` falls in, in UTC.

    The inverse of :func:`hud_day.style_key`: the instant is moved to the
    machine's local time, back by the configured ``day_start`` hours (so a
    session that runs past midnight stays one day), truncated to midnight and
    moved back again.
    """
    offset = local_offset(cutoff)
    shifted = cutoff + offset - timedelta(hours=day_start)
    midnight = shifted.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + timedelta(hours=day_start) - offset


@dataclass(frozen=True)
class PopulationWindow:
    """The interval a profile range covers, and the words for it.

    ``start`` is inclusive and ``end`` is the cutoff itself, so the interval is
    ``[start, cutoff)`` -- and ``None`` means "since the beginning of the stored
    history". It is spelled out here because "this session" is the one range a
    reader is most likely to assume extends forwards: it does not, it stops at
    the frame.
    """

    kind: str
    start: datetime | None
    end: datetime
    label: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "window": self.kind,
            "label": self.label,
            "start": self.start.strftime(SQL_TIME_FORMAT) if self.start is not None else None,
            "end": self.end.strftime(SQL_TIME_FORMAT),
        }


def window_interval(kind: str, cutoff: datetime, day_start: float = 0.0) -> PopulationWindow:
    """The interval of a relative range, anchored on the cutoff.

    * ``A``: everything stored before the cutoff.
    * ``T``: the poker day of the cutoff (``day_start`` convention), truncated at
      the cutoff -- "today so far", from the frame's point of view.
    * ``S``: the 24 hours before the cutoff, which is the live HUD's session
      range with its forward half removed: the session's later hands do not
      exist yet as far as the frame is concerned.

    An unknown range is refused rather than read as all of history: a HUD window
    silently widened to a player's whole life is a wrong number nobody can see.
    """
    if kind not in WINDOWS:
        raise ValueError(f"Unknown population window {kind!r}; known: {sorted(WINDOWS)}")
    if kind == WINDOW_ALL:
        return PopulationWindow(kind, None, cutoff, "all stored hands strictly before the cutoff")
    if kind == WINDOW_TODAY:
        start = poker_day_start(cutoff, day_start)
        return PopulationWindow(kind, start, cutoff, "the poker day of the cutoff, up to the cutoff")
    start = cutoff - SESSION_LENGTH
    return PopulationWindow(kind, start, cutoff, "the 24 hours before the cutoff")


# ---------------------------------------------------------------------------
# The parts of a spec.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayHand:
    """The hand being replayed: what is excluded, and where the population ends."""

    site: str
    hand_no: str
    db_hand_id: int
    cutoff: datetime
    #: When the replayed hand was imported, so the population can count the rows
    #: a contemporaneous reader could not have known about.
    imported_at: datetime | None = None


@dataclass(frozen=True)
class GameProfile:
    """The game whose hands are comparable to the replayed hand's.

    Cash and tournaments never mix (``scope``), and a total over two currencies
    is not a total, so both are part of what makes a hand comparable.
    ``big_blind`` is in **cents**, the unit ``Gametypes.bigBlind`` is stored in:
    a band built from the money amount a parser reports would compare cents with
    dollars. ``blind_level`` is the tournament level, which fpdb stores per game
    type and not per hand.
    """

    category: str = ""
    limit_type: str = ""
    currency: str = ""
    big_blind: int = 0
    bb_mult: int = 1000
    scope: str = SCOPE_RING
    blind_level: tuple[int, int] | None = None


@dataclass(frozen=True)
class SeatProfile:
    """The relative window and the table-size band the profile aggregates over."""

    window: str = WINDOW_ALL
    day_start: float = 0.0
    seats_low: int = 1
    seats_high: int = 10
    table_size: int = 6


# ---------------------------------------------------------------------------
# The specification.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayPopulationSpec:
    """Which hands, of which game, for which player, up to which instant.

    Nothing here is derived from "now": every window is anchored on
    ``hand.cutoff``, which is the replayed hand's own start time.
    :meth:`profile_key` covers everything but the player, so the seats of one
    table share a query while each keeps its own identity, and it is the part of
    the cache key that a profile change moves.
    """

    hand: ReplayHand
    game: GameProfile = GameProfile()
    seat: SeatProfile = SeatProfile()
    player: str = ""
    player_id: int | None = None
    context: tuple[tuple[str, Any], ...] = ()

    def __post_init__(self) -> None:
        """Refuse a spec the compiler could only answer by guessing."""
        if self.game.scope not in SCOPES:
            raise ValueError(f"Unknown population scope {self.game.scope!r}; known: {sorted(SCOPES)}")
        if self.seat.window not in WINDOWS:
            raise ValueError(f"Unknown population window {self.seat.window!r}; known: {sorted(WINDOWS)}")

    # -- derived views -----------------------------------------------------

    @property
    def interval(self) -> PopulationWindow:
        """The window this spec covers, anchored on its cutoff."""
        return window_interval(self.seat.window, self.hand.cutoff, self.seat.day_start)

    def identity(self) -> tuple[str, str]:
        """The player as the engine models one: a (site, alias) pair."""
        return (self.hand.site, self.player)

    def context_filters(self) -> dict[str, Any]:
        """The contextual filters, as a dict the engine can compile."""
        return dict(self.context)

    def profile_key(self) -> tuple[Any, ...]:
        """Everything that scopes the population except the player itself."""
        game, seat = self.game, self.seat
        return (
            self.hand.site,
            self.hand.db_hand_id,
            self.hand.cutoff.strftime(SQL_TIME_FORMAT),
            game.category,
            game.limit_type,
            game.currency,
            game.big_blind,
            game.bb_mult,
            game.scope,
            seat.window,
            seat.day_start,
            seat.seats_low,
            seat.seats_high,
            seat.table_size,
            game.blind_level,
            self.context,
            REPLAY_POPULATION_VERSION,
        )

    def key(self) -> str:
        """A stable key for this spec, player included."""
        return repr((self.profile_key(), self.player, self.player_id))

    def with_context(self, **filters: Any) -> ReplayPopulationSpec:
        """The same population, narrowed by contextual filters (frozen)."""
        merged = dict(self.context)
        merged.update(filters)
        return replace(self, context=tuple(sorted(merged.items())))

    def as_dict(self) -> dict[str, Any]:
        game, seat = self.game, self.seat
        return {
            "site": self.hand.site,
            "hand_no": self.hand.hand_no,
            "db_hand_id": self.hand.db_hand_id,
            "player": self.player,
            "player_id": self.player_id,
            "category": game.category,
            "limit_type": game.limit_type,
            "currency": game.currency,
            "big_blind": game.big_blind,
            "bb_mult": game.bb_mult,
            "scope": game.scope,
            "seats": [seat.seats_low, seat.seats_high],
            "table_size": seat.table_size,
            "blind_level": list(game.blind_level) if game.blind_level else None,
            "context": dict(self.context),
            **self.interval.as_dict(),
        }


def spec_for_hand(
    hand: Any,
    *,
    player: str,
    player_id: int | None = None,
    hud_params: Mapping[str, Any] | None = None,
    cutoff: datetime | None = None,
    day_start: float = 0.0,
    scope: str | None = None,
    window: str = WINDOW_ALL,
    context: Mapping[str, Any] | None = None,
) -> ReplayPopulationSpec:
    """The population of one seat of a replayed hand.

    Everything is read from the hand being replayed -- its site, its game, its
    big blind, its start time -- because the point of the spec is that the
    population is comparable to *that* hand. ``cutoff`` defaults to the hand's
    own ``startTime``; a hand without one is refused rather than anchored on
    "now", which would be a future-leaking guess.

    ``gametype["bb"]`` is money ("1.00", or 1.0 when it comes back from
    ``get_gameinfo_from_hid``), while ``Gametypes.bigBlind`` -- the column the
    comparable band filters on -- is cents, exactly as
    :meth:`Hand.gametypeRow` writes it. It is converted with the repository's one
    conversion rule, which also keeps a fractional blind like "0.50" a blind.
    """
    gametype = getattr(hand, "gametype", None) or {}
    raw_start = cutoff if cutoff is not None else getattr(hand, "startTime", None)
    # A hand rebuilt from the database may carry the stored timestamp as text,
    # depending on the driver's type detection; the Replayer's own hand carries
    # a datetime. Both are the same instant, and neither is "now".
    start_time = parse_time(raw_start) if isinstance(raw_start, (str, datetime)) else None
    if start_time is None:
        raise ValueError("A replay population needs the replayed hand's start time as its cutoff")
    params = dict(hud_params or {})
    table_size = int(getattr(hand, "maxseats", 0) or gametype.get("maxSeats", 0) or 0)
    seats_low, seats_high = seat_bounds(
        str(params.get("seats_style", "A")),
        int(params.get("seats_cust_nums_low", 1)),
        int(params.get("seats_cust_nums_high", 10)),
        table_size,
    )
    return ReplayPopulationSpec(
        hand=ReplayHand(
            site=str(getattr(hand, "sitename", "") or gametype.get("sitename", "")),
            hand_no=str(getattr(hand, "handid", "")),
            db_hand_id=int(getattr(hand, "handid_selected", 0) or 0),
            cutoff=as_utc(start_time),
            imported_at=getattr(hand, "importTime", None),
        ),
        game=GameProfile(
            category=str(gametype.get("category", "")),
            limit_type=str(gametype.get("limitType", "")),
            currency=str(gametype.get("currency", "")),
            big_blind=chips_to_cents(gametype.get("bb")),
            bb_mult=int(params.get("agg_bb_mult", 1000)),
            scope=scope if scope is not None else str(gametype.get("type") or SCOPE_RING),
        ),
        seat=SeatProfile(
            window=window,
            day_start=day_start,
            seats_low=seats_low,
            seats_high=seats_high,
            table_size=table_size,
        ),
        player=player,
        player_id=player_id,
        context=tuple(sorted((context or {}).items())),
    )


__all__ = [
    "REPLAY_POPULATION_VERSION",
    "SCOPES",
    "SCOPE_RING",
    "SCOPE_TOUR",
    "SESSION_LENGTH",
    "WINDOWS",
    "WINDOW_ALL",
    "WINDOW_SESSION",
    "WINDOW_TODAY",
    "GameProfile",
    "PopulationWindow",
    "ReplayHand",
    "ReplayPopulationSpec",
    "SeatProfile",
    "poker_day_start",
    "seat_bounds",
    "spec_for_hand",
    "window_interval",
]
