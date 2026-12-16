"""Point-in-time statistics for the dynamic replay HUD (#985).

The Replayer shows a frame of a hand from the past and, next to every seat, the
tendencies that player had **at that moment** (#983). This module answers that
question: what a player's statistics were over the hands they had played
*before* the replayed hand was dealt.

Why the condition HUD cannot answer it
--------------------------------------

``database_hud_stats.get_stats_from_hand`` reads ``HudCache`` -- one row per
player, game type and *day* -- and bounds it with ``styleKey > <floor>``. A
floor only ever excludes whole days *before* a bound: everything from the
replayed hand's own day is in, including the hands played after it, so reading
it for a frame leaks the future (and ``init_hud_stat_vars`` computes that floor
from ``now``, not from the hand on screen). ``HudCache`` is also a day-granular
rollup: no bound inside a day can be expressed with it at all.

So a point-in-time population is built from the **historical facts**:
``HandsPlayers`` for the per-hand-player flags, ``HandsActions`` and
``HandsSituations`` for the decisions. ``HudCache`` is never read here -- not
even for the days strictly before the cutoff, because the two would then
disagree about the same day.

The cutoff contract
-------------------

A :class:`~fpdb_3_legacy.analytics_query.Cutoff` is an instant, and the
population is the hands whose ``H.startTime`` is **strictly before** it:

* the replayed hand itself is excluded by identity as well (``h.id <> ?``), so a
  hand whose own start time is unknown or tied can never count itself;
* every hand sharing the cutoff's timestamp is excluded -- a tie cannot be
  ordered without a second chronology nobody stores, so the conservative side is
  the only side that can be defended;
* a hand with no start time is excluded, because ``NULL < x`` is not true;
* ``Hands.id`` is **never** a cut. It follows the order of import: a hand played
  yesterday but imported today has a higher id than this morning's. The query
  layer refuses to compile a cutoff population bounded by ``hand_id_to`` for
  exactly that reason (:func:`analytics_query.cutoff_condition`).

Relative windows are anchored on the cutoff, not on "now" and not on the newest
hand in the database (:func:`window_interval`). They end where the cutoff is, so
a session window is the session *up to that frame* -- never the session's later
hands, which is what "the session" would mean if it were read from totals.

Two fact families, and what that costs
-------------------------------------

**Manual** stats are :data:`MANUAL_STATS`: rates and totals computed from
``HandsPlayers`` alone. They are the same numerator/denominator column pairs
``HudCache`` is a daily rollup of, and the aggregated HUD query sums
(``sum(hc.street0VPI) / sum(hc.street0VPIChance)``, ...) -- the formula is reused,
not re-derived. They answer for a player whose hands were imported without an
action stream, which is the normal case for a database that predates the
analytics tables.

**Contextual** stats are the declarative definitions of the installed registry
(#306, the ``FACTS_CONTEXT`` lines of :func:`inventory`) that resolve to a single
number. They run through the query engine (#297), so a HUD value and the same
definition in a report are the same number by construction. They need
``HandsActions``/``HandsSituations`` rows to exist *and* to be current: a
subsystem the lifecycle (#305) reports stale is not shown as a number.

Anything the inventory does not define is reported
:data:`UNSUPPORTED` -- never as a zero, which would read as "this player never
did it". :data:`MISSING` is "the population has no such opportunity" and
:data:`STALE` is "the stored rows were derived by other rules". All three are
returned with a reason a caller can show.

What the numbers are not
------------------------

A reconstruction is computed **now**, from the whole stored history, with the
profile and the rules in force today -- including hands imported long after the
replayed one. It is not a record of what a HUD showed at that instant, and
:data:`RECONSTRUCTED_LABEL` says so on every result, with
``Coverage.late_hand_players`` counting the population rows that were
imported after the replayed hand (the part a contemporaneous reader could not
have known).

Connections, batching and caching
---------------------------------

The provider never opens a connection: the caller passes the read connection it
owns, and the provider only reads from it (no commit, no rollback). A whole
table is two round trips plus one per contextual definition -- the manual
aggregate and the coverage count are grouped by ``hp.playerId`` -- and none of
them runs per frame: the Qt side reads a finished result
(:meth:`PointInTimeStats.as_dict`) and nothing here is called from
``paintEvent``.

Results are cached in memory, keyed by the database's identity and revision
(newest ``Hands.id`` and hand count), the cutoff, the whole population spec and
the version of these rules. The revision is part of the key, so an import (and
therefore a late import) invalidates by construction; a profile change or a
rebuild calls :meth:`ReplayStatsProvider.invalidate`. Nothing is persisted: a
stored instant-anchored result would slowly stop describing the moment it was
asked about.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Final

from . import analytics_lifecycle
from .analytics_definitions import DefinitionRegistry, StatDefinition, get_registry, resolve_query
from .analytics_query import Cutoff, escape_literal_percent, run_query
from .database_hud_stats import DatabaseHudStatsMixin
from .hud_day import SQL_TIME_FORMAT, as_utc, local_offset, parse_time
from .loggingFpdb import get_logger

log = get_logger("hud_point_in_time")

#: The version of the rules that decide *what* a point-in-time population is.
#: Bumping it invalidates every cached result: the numbers under it were taken
#: under other rules and must be recomputed, not relabelled.
REPLAY_POPULATION_VERSION: Final = 1

#: What every result says about itself: a reconstruction, not a memory.
RECONSTRUCTED_LABEL: Final = (
    "Reconstructed now from the stored history, with today's profile and rules; "
    "not what a HUD showed at that instant."
)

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

# -- availability (#305) ----------------------------------------------------

#: A real value, over the population it was taken on.
AVAILABLE: Final = "available"
#: The population holds no such opportunity: no value, not a zero.
MISSING: Final = "missing"
#: The rows behind the stat were derived by other rules and must be rebuilt.
STALE: Final = "stale"
#: Nothing computes this stat over this population: it is not shown as a zero.
UNSUPPORTED: Final = "unsupported"

# -- fact families ----------------------------------------------------------

#: ``HandsPlayers``: available even when the action stream was never saved.
FACTS_MANUAL: Final = "HandsPlayers"
#: ``HandsActions``/``HandsSituations``: needs the analytics rows to be current.
FACTS_CONTEXT: Final = "HandsActions"

# -- units ------------------------------------------------------------------

UNIT_BP: Final = "bp"
UNIT_COUNT: Final = "count"
UNIT_CENTS: Final = "cents"

#: Basis points in a whole, for the rates this module keeps in ``bp``.
_BP_PER_UNIT: Final = 10_000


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
# The stat inventory.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ManualStatSpec:
    """One stat computed from ``HandsPlayers`` alone.

    ``numerator``/``sample`` are SQL aggregates over the ``hp`` alias, and they
    are the column pairs ``HudCache`` rolls up per day and the aggregated HUD
    query sums -- the vocabulary is the cache's own, so the same rate is
    computed the same way on both paths. ``sample`` is not optional: a rate
    without the number of chances behind it is the one thing this module refuses
    to print.
    """

    name: str
    label: str
    numerator: str
    sample: str
    unit: str = UNIT_BP


#: The HUD stats a point-in-time population can state from ``HandsPlayers``.
MANUAL_STATS: Final[dict[str, ManualStatSpec]] = {
    spec.name: spec
    for spec in (
        ManualStatSpec("hands", "Hands", "COUNT(DISTINCT hp.handId)", "COUNT(DISTINCT hp.handId)", UNIT_COUNT),
        ManualStatSpec("vpip", "VPIP", "SUM(hp.street0VPI)", "SUM(hp.street0VPIChance)"),
        ManualStatSpec("pfr", "PFR", "SUM(hp.street0Aggr)", "SUM(hp.street0AggrChance)"),
        ManualStatSpec("three_bet", "3-bet", "SUM(hp.street0_3BDone)", "SUM(hp.street0_3BChance)"),
        ManualStatSpec(
            "fold_to_three_bet",
            "Fold to 3-bet",
            "SUM(hp.street0_FoldTo3BDone)",
            "SUM(hp.street0_FoldTo3BChance)",
        ),
        ManualStatSpec("cbet_flop", "Flop c-bet", "SUM(hp.street1CBDone)", "SUM(hp.street1CBChance)"),
        ManualStatSpec(
            "fold_to_cbet_flop",
            "Fold to flop c-bet",
            "SUM(hp.foldToStreet1CBDone)",
            "SUM(hp.foldToStreet1CBChance)",
        ),
        ManualStatSpec("saw_flop", "Saw flop", "SUM(hp.street1Seen)", "COUNT(DISTINCT hp.handId)"),
        ManualStatSpec("wtsd", "Went to showdown", "SUM(hp.sawShowdown)", "SUM(hp.street1Seen)"),
        ManualStatSpec("won_at_showdown", "Won at showdown", "SUM(hp.wonAtSD)", "SUM(hp.sawShowdown)"),
        ManualStatSpec(
            "profit",
            "Profit",
            "SUM(hp.totalProfit)",
            "COUNT(DISTINCT hp.handId)",
            UNIT_CENTS,
        ),
        ManualStatSpec(
            "all_in_ev",
            "All-in EV",
            "SUM(hp.allInEV)",
            "COUNT(DISTINCT hp.handId)",
            UNIT_CENTS,
        ),
    )
}


@dataclass(frozen=True)
class StatEntry:
    """One line of the inventory: what it is, where it reads, how to show it."""

    name: str
    label: str
    family: str
    unit: str
    definition: StatDefinition | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "family": self.family,
            "unit": self.unit,
        }


def inventory(registry: DefinitionRegistry | None = None) -> tuple[StatEntry, ...]:
    """Every stat this module knows how to compute, from both fact families.

    The manual half is fixed; the contextual half is whatever the installed
    definition registry holds (#306), including the user's stat packs (#403), so
    a definition added later becomes a point-in-time stat without touching this
    module. A grouped definition is listed as well -- a HUD cell asks for one
    number, and saying so is better than hiding it from the inventory.
    """
    entries = [
        StatEntry(spec.name, spec.label, FACTS_MANUAL, spec.unit) for spec in MANUAL_STATS.values()
    ]
    definitions = registry if registry is not None else get_registry()
    # A definition that computes a stat the manual family already answers --
    # ``fold_to_cbet_flop`` is one -- is not listed twice: a HUD cell shows one
    # number, and the manual family is the one that still answers when the action
    # rows were never written. The definition stays reachable through the engine
    # (``resolve_query``), which is what the cross-check in the tests reads.
    entries.extend(
        StatEntry(definition.name, definition.name, FACTS_CONTEXT, UNIT_BP, definition)
        for definition in definitions.all()
        if definition.name not in MANUAL_STATS
    )
    return tuple(entries)


def _unsupported_reason(definition: StatDefinition) -> str:
    """Why a definition cannot be a single point-in-time value, if it cannot."""
    if definition.group_by:
        return f"the definition groups by {', '.join(definition.group_by)}; a HUD cell needs one number"
    return ""


# ---------------------------------------------------------------------------
# The population specification.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayPopulationSpec:
    """Which hands, of which games, for which player, up to which instant.

    Nothing here is derived from "now": every window is anchored on ``cutoff``,
    which is the replayed hand's own start time. ``profile_key`` covers everything
    but the player, so the seats of one table share a query while each keeps its
    own identity, and it is the part of the cache key that a profile change
    moves.
    """

    site: str
    hand_no: str
    db_hand_id: int
    cutoff: datetime
    player: str
    player_id: int | None = None
    category: str = ""
    limit_type: str = ""
    currency: str = ""
    big_blind: int = 0
    bb_mult: int = 1000
    scope: str = SCOPE_RING
    window: str = WINDOW_ALL
    day_start: float = 0.0
    seats_low: int = 1
    seats_high: int = 10
    table_size: int = 6
    blind_level: tuple[int, int] | None = None
    context: tuple[tuple[str, Any], ...] = ()
    target_imported_at: datetime | None = None

    def __post_init__(self) -> None:
        """Refuse a spec the compiler could only answer by guessing."""
        if self.scope not in SCOPES:
            raise ValueError(f"Unknown population scope {self.scope!r}; known: {sorted(SCOPES)}")
        if self.window not in WINDOWS:
            raise ValueError(f"Unknown population window {self.window!r}; known: {sorted(WINDOWS)}")

    # -- derived views -----------------------------------------------------

    @property
    def interval(self) -> PopulationWindow:
        """The window this spec covers, anchored on its cutoff."""
        return window_interval(self.window, self.cutoff, self.day_start)

    def identity(self) -> tuple[str, str]:
        """The player as the engine models one: a (site, alias) pair."""
        return (self.site, self.player)

    def context_filters(self) -> dict[str, Any]:
        """The contextual filters, as a dict the engine can compile."""
        return {name: value for name, value in self.context}

    def profile_key(self) -> tuple[Any, ...]:
        """Everything that scopes the population except the player itself."""
        return (
            self.site,
            self.db_hand_id,
            self.cutoff.strftime(SQL_TIME_FORMAT),
            self.category,
            self.limit_type,
            self.currency,
            self.big_blind,
            self.bb_mult,
            self.scope,
            self.window,
            self.day_start,
            self.seats_low,
            self.seats_high,
            self.table_size,
            self.blind_level,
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
        return {
            "site": self.site,
            "hand_no": self.hand_no,
            "db_hand_id": self.db_hand_id,
            "player": self.player,
            "player_id": self.player_id,
            "category": self.category,
            "limit_type": self.limit_type,
            "currency": self.currency,
            "big_blind": self.big_blind,
            "bb_mult": self.bb_mult,
            "scope": self.scope,
            "seats": [self.seats_low, self.seats_high],
            "table_size": self.table_size,
            "blind_level": list(self.blind_level) if self.blind_level else None,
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
    resolved_scope = scope if scope is not None else str(gametype.get("type") or SCOPE_RING)
    return ReplayPopulationSpec(
        site=str(getattr(hand, "sitename", "") or gametype.get("sitename", "")),
        hand_no=str(getattr(hand, "handid", "")),
        db_hand_id=int(getattr(hand, "handid_selected", 0) or 0),
        cutoff=as_utc(start_time),
        player=player,
        player_id=player_id,
        category=str(gametype.get("category", "")),
        limit_type=str(gametype.get("limitType", "")),
        currency=str(gametype.get("currency", "")),
        big_blind=int(gametype.get("bb", 0) or 0),
        bb_mult=int(params.get("agg_bb_mult", 1000)),
        scope=resolved_scope,
        window=window,
        day_start=day_start,
        seats_low=seats_low,
        seats_high=seats_high,
        table_size=table_size,
        target_imported_at=getattr(hand, "importTime", None),
        context=tuple(sorted((context or {}).items())),
    )


# ---------------------------------------------------------------------------
# Results.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Coverage:
    """How much of the population the decision rows actually cover.

    ``hands`` and ``snapshot_hands`` are the manual family's answer; ``decisions``
    and ``decision_hands`` come from ``HandsActions``. A population with hands but
    no decisions is a database whose analytics tables were never built, which is
    why a contextual stat is then reported missing rather than zero.
    """

    hands: int
    decisions: int
    decision_hands: int
    earliest: datetime | None
    latest: datetime | None
    late_hand_players: int | None = None

    @property
    def decisions_per_hand(self) -> float | None:
        """Decisions per hand, or ``None`` when the population holds no hand."""
        return self.decisions / self.hands if self.hands else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "hands": self.hands,
            "decisions": self.decisions,
            "decision_hands": self.decision_hands,
            "decisions_per_hand": self.decisions_per_hand,
            "earliest": self.earliest.strftime(SQL_TIME_FORMAT) if self.earliest else None,
            "latest": self.latest.strftime(SQL_TIME_FORMAT) if self.latest else None,
            "late_hand_players": self.late_hand_players,
        }


@dataclass(frozen=True)
class StatValue:
    """One stat of one seat: its value, its sample, and why it may be absent.

    ``value`` is in ``unit`` -- basis points for a rate, cents for money, a count
    for a count -- and is ``None`` whenever ``availability`` is not
    :data:`AVAILABLE`. A caller that prints ``value or 0`` reintroduces exactly
    the bug this field exists to prevent.
    """

    name: str
    label: str
    value: float | None
    sample: float | None
    unit: str
    availability: str = AVAILABLE
    reason: str = ""
    family: str = FACTS_MANUAL

    @property
    def available(self) -> bool:
        """Whether ``value`` is a real number over a non-empty sample."""
        return self.availability == AVAILABLE and self.value is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "value": self.value,
            "sample": self.sample,
            "unit": self.unit,
            "availability": self.availability,
            "reason": self.reason,
            "family": self.family,
        }


@dataclass(frozen=True)
class PopulationMetadata:
    """What population a set of values was taken on, in the terms it was asked.

    ``profile`` is the spec itself, rendered: a reader has to be able to check
    that the sample is the one the HUD profile promises (same site, same game,
    same limit, same currency, same table-size band, same window) before
    trusting a number that looks small.
    """

    spec: ReplayPopulationSpec
    coverage: Coverage
    stale_subsystems: tuple[str, ...] = ()
    label: str = RECONSTRUCTED_LABEL

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile": self.spec.as_dict(),
            "coverage": self.coverage.as_dict(),
            "stale_subsystems": list(self.stale_subsystems),
            "provenance": "reconstructed",
            "version": REPLAY_POPULATION_VERSION,
            "label": self.label,
        }


@dataclass(frozen=True)
class PointInTimeStats:
    """The statistics of one player at one frame, and how to reproduce them."""

    spec: ReplayPopulationSpec
    values: Mapping[str, StatValue]
    population: PopulationMetadata
    drilldown: str = ""

    @property
    def cutoff(self) -> datetime:
        """The instant this result stops at."""
        return self.spec.cutoff

    def value(self, name: str) -> StatValue:
        """One stat, or an explicit ``unsupported`` entry for an unknown name."""
        found = self.values.get(name)
        if found is not None:
            return found
        return StatValue(
            name=name,
            label=name,
            value=None,
            sample=None,
            unit=UNIT_BP,
            availability=UNSUPPORTED,
            reason="no definition computes this stat over a point-in-time population",
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "player": self.spec.player,
            "player_id": self.spec.player_id,
            "cutoff": self.cutoff.strftime(SQL_TIME_FORMAT),
            "values": [stat.as_dict() for stat in self.values.values()],
            "population": self.population.as_dict(),
            "drilldown": self.drilldown,
        }


# ---------------------------------------------------------------------------
# The cache.
# ---------------------------------------------------------------------------


class PointInTimeCache:
    """In-memory results, keyed by what makes them true.

    The key is the database's identity and revision, the cutoff, the whole spec
    (profile and context included), the player and the version of these rules.
    The revision is what makes an import -- of a hand played yesterday, imported
    today -- invalidate the entries that must not include it: the newest
    ``Hands.id`` and the hand count both move, so the next read misses and
    recomputes. Nothing is written anywhere, and nothing is keyed on "now".
    """

    #: How many results to keep. A replayer walks one table at a time; the cache
    #: exists so that walking back and forth over the same frames does not requery.
    DEFAULT_MAX_ENTRIES: Final = 512

    def __init__(self, max_entries: int | None = None) -> None:
        self._entries: OrderedDict[str, PointInTimeStats] = OrderedDict()
        self._max_entries = max_entries or self.DEFAULT_MAX_ENTRIES
        self._generation = 0

    @property
    def generation(self) -> int:
        """Bumped on every invalidation, so a caller can tell it happened."""
        return self._generation

    def __len__(self) -> int:
        return len(self._entries)

    def key(self, spec: ReplayPopulationSpec, identity: str, revision: str) -> str:
        """The cache key of one seat's result."""
        return repr((identity, revision, REPLAY_POPULATION_VERSION, spec.key()))

    def get(self, key: str) -> PointInTimeStats | None:
        found = self._entries.get(key)
        if found is not None:
            self._entries.move_to_end(key)
        return found

    def put(self, key: str, stats: PointInTimeStats) -> None:
        self._entries[key] = stats
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def invalidate(self, reason: str = "") -> int:
        """Drop everything: an import, a profile change or a rebuild happened."""
        dropped = len(self._entries)
        self._entries.clear()
        self._generation += 1
        if dropped:
            log.info("point-in-time cache cleared (%s): %d result(s)", reason or "no reason given", dropped)
        return dropped


# ---------------------------------------------------------------------------
# The population as SQL.
# ---------------------------------------------------------------------------

#: The manual family's FROM clause: one row per (hand, player).
_MANUAL_FROM: Final = (
    "FROM HandsPlayers hp"
    " JOIN Hands h ON h.id = hp.handId"
    " JOIN Players p ON p.id = hp.playerId"
    " JOIN Sites s ON s.id = p.siteId"
    " JOIN Gametypes g ON g.id = h.gametypeId"
)

#: The coverage query's FROM clause: one row per decision.
_DECISION_FROM: Final = (
    "FROM HandsActions a"
    " JOIN Hands h ON h.id = a.handId"
    " JOIN Players p ON p.id = a.playerId"
    " JOIN Sites s ON s.id = p.siteId"
    " JOIN Gametypes g ON g.id = h.gametypeId"
)

#: How many hands a drill-down statement names at most: a page, not a corpus.
_DRILLDOWN_PAGE: Final = 100


def comparable_blind_band(spec: ReplayPopulationSpec) -> tuple[float, float] | None:
    """The comparable-big-blind band of the profile, or ``None`` for any stake.

    The live aggregate compares game types whose big blind is within
    ``agg_bb_mult`` of the table's; with the shipped multiplier that means every
    stake, and with a small one it means "this stake only". A tournament's blind
    is the game type's -- fpdb does not store the level per hand -- so an MTT
    population narrows by ``blind_level`` when the caller states one.
    """
    low: float | None = None
    high: float | None = None
    if spec.big_blind > 0:
        multiplier = max(int(spec.bb_mult), 1)
        low, high = spec.big_blind / multiplier, spec.big_blind * multiplier
    if spec.blind_level is not None:
        level_low, level_high = float(spec.blind_level[0]), float(spec.blind_level[1])
        low = level_low if low is None else max(low, level_low)
        high = level_high if high is None else min(high, level_high)
    if low is None or high is None:
        return None
    return low, high


def _identity_condition(
    specs: Sequence[ReplayPopulationSpec],
    placeholder: str,
    alias: str,
) -> tuple[str, list[Any]]:
    """One condition naming every seat of the population.

    By ``playerId`` when the caller knows it, which is what the replayer always
    does -- two players of the same name on two rooms are two people, and the id
    is the only thing that cannot confuse them. The (site, alias) fallback is the
    engine's own identity vocabulary, for a caller that only has the names.
    """
    ids = [int(spec.player_id) for spec in specs if spec.player_id is not None]
    if len(ids) == len(specs) and ids:
        marks = ", ".join(placeholder for _ in ids)
        return f"{alias}.playerId IN ({marks})", list(ids)
    pairs = [
        f"(s.name = {placeholder} AND p.name = {placeholder})" for _spec in specs
    ]
    params: list[Any] = []
    for spec in specs:
        params.extend([spec.site, spec.player])
    return "(" + " OR ".join(pairs) + ")", params


def _population_conditions(
    specs: Sequence[ReplayPopulationSpec],
    placeholder: str,
    *,
    alias: str,
    identity: bool = True,
) -> tuple[list[str], list[Any]]:
    """The conditions every family reads the same population through.

    ``alias`` is the per-player table of the caller's FROM clause (``hp`` for the
    manual facts, ``a`` for the decisions), because the two families join through
    different rows of the same population -- and a population defined twice is a
    population that can disagree with itself.

    The bound is strict and the replayed hand is excluded by identity, so neither
    a timestamp tie nor an unknown start time can let a frame count a hand it
    could not have seen.
    """
    base = specs[0]
    conditions: list[str] = []
    params: list[Any] = []
    if identity:
        condition, identity_params = _identity_condition(specs, placeholder, alias)
        conditions.append(condition)
        params.extend(identity_params)
    conditions.append(f"h.startTime < {placeholder}")
    params.append(base.cutoff.strftime(SQL_TIME_FORMAT))
    conditions.append(f"h.id <> {placeholder}")
    params.append(int(base.db_hand_id))
    window = base.interval
    if window.start is not None:
        conditions.append(f"h.startTime >= {placeholder}")
        params.append(window.start.strftime(SQL_TIME_FORMAT))
    # Comparable games: the live HUD's own rule (same site, type, category, limit
    # type and a big-blind band), plus the currency it shows money in -- a total
    # over two currencies is not a total.
    conditions.append(f"g.type = {placeholder}")
    params.append(base.scope)
    for column, value in (
        ("category", base.category),
        ("limitType", base.limit_type),
        ("currency", base.currency),
    ):
        if value:
            conditions.append(f"g.{column} = {placeholder}")
            params.append(value)
    band = comparable_blind_band(base)
    if band is not None:
        conditions.append(f"g.bigBlind BETWEEN {placeholder} AND {placeholder}")
        params.extend([band[0], band[1]])
    conditions.append(f"h.seats BETWEEN {placeholder} AND {placeholder}")
    params.extend([int(base.seats_low), int(base.seats_high)])
    return conditions, params


def _manual_select(stat_names: Sequence[str]) -> str:
    """The aggregate columns of the manual family, one numerator per stat."""
    columns = ["hp.playerId AS player_id", "p.name AS player_name"]
    for name in stat_names:
        spec = MANUAL_STATS[name]
        columns.append(f"{spec.numerator} AS numerator_{name}")
        columns.append(f"{spec.sample} AS sample_{name}")
    return ",\n  ".join(columns)


def _where(conditions: Sequence[str]) -> str:
    """A WHERE clause, every condition parenthesized so none can leak an OR."""
    return "WHERE " + " AND ".join(f"({condition})" for condition in conditions)


def manual_population_query(
    specs: Sequence[ReplayPopulationSpec],
    stat_names: Sequence[str],
    placeholder: str = "%s",
) -> tuple[str, list[Any]]:
    """One bounded statement covering every seat of a table that shares a spec.

    The seats differ only by identity, so the population conditions are the
    first seat's and the identity names them all: one round trip for the table
    instead of one per seat, and the same single statement the tests can bound
    against directly.
    """
    if not specs:
        raise ValueError("A manual population query needs at least one spec")
    unknown = [name for name in stat_names if name not in MANUAL_STATS]
    if unknown:
        raise ValueError(f"Unknown manual stat(s) {unknown!r}; known: {sorted(MANUAL_STATS)}")
    conditions, params = _population_conditions(specs, placeholder, alias="hp")
    sql = (
        f"SELECT\n  {_manual_select(stat_names)}\n{_MANUAL_FROM}\n"
        f"{_where(conditions)}\nGROUP BY hp.playerId, p.name"
    )
    return escape_literal_percent(sql, placeholder), params


def _span_statement(
    specs: Sequence[ReplayPopulationSpec],
    placeholder: str = "%s",
) -> tuple[str, list[Any]]:
    """How many hands of the population each seat has, and how far they span.

    Also counts the population rows imported *after* the replayed hand: those are
    the part of a reconstruction a contemporaneous reader could not have known,
    and saying how many there are is the honest counterpart of labelling the
    result as reconstructed.
    """
    # The parameters are bound in the order the statement names them, and this
    # column sits in the SELECT list -- so its bound value comes first.
    params: list[Any] = []
    imported_at = specs[0].target_imported_at
    if imported_at is None:
        late_column = "  0 AS late_hand_players"
    else:
        late_column = f"  SUM(CASE WHEN h.importTime > {placeholder} THEN 1 ELSE 0 END) AS late_hand_players"
        params.append(imported_at.strftime(SQL_TIME_FORMAT))
    conditions, condition_params = _population_conditions(specs, placeholder, alias="hp")
    params.extend(condition_params)
    sql = (
        "SELECT hp.playerId AS player_id, p.name AS player_name,\n"
        "  COUNT(*) AS population_hands,\n"
        "  MIN(h.startTime) AS earliest,\n"
        "  MAX(h.startTime) AS latest,\n"
        f"{late_column}\n"
        f"{_MANUAL_FROM}\n{_where(conditions)}\nGROUP BY hp.playerId, p.name"
    )
    return escape_literal_percent(sql, placeholder), params


def _decision_statement(
    specs: Sequence[ReplayPopulationSpec],
    placeholder: str = "%s",
) -> tuple[str, list[Any]]:
    """How many decisions of the population each seat has."""
    conditions, params = _population_conditions(specs, placeholder, alias="a")
    sql = (
        "SELECT a.playerId AS player_id, p.name AS player_name,\n"
        "  COUNT(*) AS decisions,\n"
        "  COUNT(DISTINCT a.handId) AS decision_hands\n"
        f"{_DECISION_FROM}\n{_where(conditions)}\nGROUP BY a.playerId, p.name"
    )
    return escape_literal_percent(sql, placeholder), params


def drilldown_query(
    spec: ReplayPopulationSpec,
    placeholder: str = "%s",
    limit: int | None = None,
) -> tuple[str, list[Any]]:
    """The hands of the population, newest first -- the drill-down statement.

    Ordered by ``startTime`` and only then by id: the id breaks ties for a stable
    list, and is never read as a chronology. Every row is inside the cutoff by
    construction, because it is the same condition the values were counted with,
    and the limit is bound rather than formatted into the statement.
    """
    conditions, params = _population_conditions([spec], placeholder, alias="hp")
    page = ""
    if limit is not None:
        page = f" LIMIT {placeholder}"
        params.append(int(limit))
    sql = (
        "SELECT DISTINCT h.id AS hand_id, h.startTime AS start_time\n"
        f"{_MANUAL_FROM}\n{_where(conditions)}\n"
        f"ORDER BY h.startTime DESC, h.id DESC{page}"
    )
    return escape_literal_percent(sql, placeholder), params


# ---------------------------------------------------------------------------
# The provider.
# ---------------------------------------------------------------------------


def _rate(value: float | None, sample: float | None) -> float | None:
    """A rate in basis points, or ``None`` when there is nothing to divide.

    Floored, not rounded: ``analytics_query.run_query`` computes a frequency as
    ``actions * 10000 // opportunities``, so the manual family has to use the
    same convention or the two would differ by a basis point for the same stat
    -- one number to the reader, two formulas underneath.
    """
    if not sample or value is None:
        return None
    return float(int(float(value) * _BP_PER_UNIT) // int(float(sample)))


def _manual_value(spec: ManualStatSpec, row: Mapping[str, Any]) -> StatValue:
    """One manual stat of one population row: the value, or why there is none."""
    numerator = row.get(f"numerator_{spec.name}")
    sample = row.get(f"sample_{spec.name}")
    population_hands = row.get("population_hands") or 0
    if not population_hands:
        return StatValue(
            spec.name,
            spec.label,
            None,
            None,
            spec.unit,
            availability=MISSING,
            reason="no hand of this population started before the cutoff",
        )
    if spec.unit == UNIT_BP:
        value = _rate(numerator, sample)
        if value is None:
            return StatValue(
                spec.name,
                spec.label,
                None,
                float(sample or 0),
                spec.unit,
                availability=MISSING,
                reason="no opportunity for this stat in the population",
            )
        return StatValue(spec.name, spec.label, value, float(sample or 0), spec.unit)
    return StatValue(spec.name, spec.label, float(numerator or 0), float(sample or 0), spec.unit)


def _context_value(
    definition: StatDefinition,
    row: Any,
    *,
    stale: tuple[str, ...],
    decisions: int,
) -> StatValue:
    """One definition's value for one seat, or the reason it has none."""
    unit = UNIT_BP if definition.display.fmt == "percentage" else UNIT_COUNT
    if stale:
        return StatValue(
            definition.name,
            definition.name,
            None,
            None,
            unit,
            availability=STALE,
            reason=f"stale derived rows: {', '.join(stale)}; rebuild before reading them",
            family=FACTS_CONTEXT,
        )
    if not decisions:
        return StatValue(
            definition.name,
            definition.name,
            None,
            None,
            unit,
            availability=MISSING,
            reason="no decision row of this population before the cutoff",
            family=FACTS_CONTEXT,
        )
    if row is None or not row.opportunities:
        return StatValue(
            definition.name,
            definition.name,
            None,
            None,
            unit,
            availability=MISSING,
            reason="no opportunity for this definition in the population",
            family=FACTS_CONTEXT,
        )
    value = row.frequency_bp if row.frequency_bp is not None else row.value
    return StatValue(
        definition.name,
        definition.name,
        None if value is None else float(value),
        float(row.opportunities),
        unit,
        family=FACTS_CONTEXT,
    )


class ReplayStatsProvider:
    """Reads point-in-time statistics for the replayed table.

    The caller owns the connection and passes it in; nothing here opens, commits
    or rolls back. One call answers for a whole table, and the result is plain
    data so the Qt side can render it without touching the database.
    """

    def __init__(
        self,
        registry: DefinitionRegistry | None = None,
        cache: PointInTimeCache | None = None,
    ) -> None:
        self._registry = registry
        self._cache = cache if cache is not None else PointInTimeCache()

    # -- public API --------------------------------------------------------

    @property
    def cache(self) -> PointInTimeCache:
        """The cache in use, so a caller can invalidate it."""
        return self._cache

    def registry(self) -> DefinitionRegistry:
        """The definition registry the contextual family reads."""
        if self._registry is None:
            self._registry = get_registry()
        return self._registry

    def invalidate(self, reason: str = "") -> int:
        """Drop cached results after an import, a profile change or a rebuild."""
        return self._cache.invalidate(reason)

    def stats_for(self, db: Any, spec: ReplayPopulationSpec, *, names: Sequence[str] | None = None) -> PointInTimeStats:
        """One seat's statistics at one frame."""
        return self.stats_for_seats(db, [spec], names=names)[spec.player]

    def stats_for_seats(
        self,
        db: Any,
        specs: Sequence[ReplayPopulationSpec],
        *,
        names: Sequence[str] | None = None,
    ) -> dict[str, PointInTimeStats]:
        """Every seat of one replayed hand, in two round trips plus one per definition.

        The seats are grouped by ``profile_key`` -- the part of the spec that
        scopes the population -- so a table whose players share the replayed
        hand's game is one aggregate statement, and a caller that mixes profiles
        (a comparison view) gets one statement per profile instead of one per
        seat. Results already cached for this database revision and this cutoff
        are not re-read.
        """
        if not specs:
            return {}
        requested = self._requested_entries(names)
        identity = self._database_identity(db)
        revision = self._database_revision(db)
        results: dict[str, PointInTimeStats] = {}
        pending: list[ReplayPopulationSpec] = []
        for spec in specs:
            cached = self._cache.get(self._cache.key(spec, identity, revision))
            if cached is None:
                pending.append(spec)
            else:
                results[spec.player] = cached
        for group in self._profile_groups(pending):
            results.update(self._read_group(db, group, requested, identity, revision))
        return {spec.player: results[spec.player] for spec in specs}

    def drilldown_hand_ids(self, db: Any, spec: ReplayPopulationSpec, limit: int | None = None) -> tuple[int, ...]:
        """The ids of the hands the values were counted over, bounded by the cutoff."""
        sql, params = drilldown_query(spec, _placeholder(db), limit)
        cursor = db.get_cursor()
        cursor.execute(sql, params)  # nosec B608  # nosemgrep
        return tuple(int(row[0]) for row in cursor.fetchall())

    # -- inventory ---------------------------------------------------------

    def _requested_entries(self, names: Sequence[str] | None) -> tuple[StatEntry, ...]:
        """The inventory lines this call asks for, in inventory order."""
        entries = inventory(self.registry())
        if names is None:
            return entries
        wanted = set(names)
        selected = [entry for entry in entries if entry.name in wanted]
        known = {entry.name for entry in entries}
        missing = sorted(wanted - known)
        if missing:
            log.warning("point-in-time: no definition for %s", ", ".join(missing))
        return tuple(selected)

    # -- reading -----------------------------------------------------------

    @staticmethod
    def _profile_groups(specs: Iterable[ReplayPopulationSpec]) -> list[list[ReplayPopulationSpec]]:
        """Seats that share a population, in call order."""
        groups: dict[tuple[Any, ...], list[ReplayPopulationSpec]] = {}
        for spec in specs:
            groups.setdefault(spec.profile_key(), []).append(spec)
        return list(groups.values())

    def _read_group(
        self,
        db: Any,
        specs: list[ReplayPopulationSpec],
        entries: tuple[StatEntry, ...],
        identity: str,
        revision: str,
    ) -> dict[str, PointInTimeStats]:
        """Read one population for all of its seats, then cache each result."""
        manual_names = [entry.name for entry in entries if entry.family == FACTS_MANUAL]
        context_entries = [entry for entry in entries if entry.family == FACTS_CONTEXT]
        manual_rows = self._manual_rows(db, specs, manual_names) if manual_names else {}
        stale = tuple(analytics_lifecycle.stale_subsystems(db))
        coverage_rows = self._coverage_rows(db, specs)
        context_values = self._context_values(db, specs, context_entries, stale, coverage_rows)
        reads: dict[str, PointInTimeStats] = {}
        for spec in specs:
            coverage = _coverage_for(spec, coverage_rows)
            populated = PopulationMetadata(spec=spec, coverage=coverage, stale_subsystems=stale)
            values: dict[str, StatValue] = {}
            for entry in entries:
                values[entry.name] = self._value_of(entry, spec, manual_rows, context_values, coverage)
            statement, _params = drilldown_query(spec, _placeholder(db), _DRILLDOWN_PAGE)
            stats = PointInTimeStats(
                spec=spec,
                values=values,
                population=populated,
                drilldown=statement,
            )
            self._cache.put(self._cache.key(spec, identity, revision), stats)
            reads[spec.player] = stats
        return reads

    @staticmethod
    def _value_of(
        entry: StatEntry,
        spec: ReplayPopulationSpec,
        manual_rows: Mapping[Any, Mapping[str, Any]],
        context_values: Mapping[tuple[str, str], StatValue],
        coverage: Coverage,
    ) -> StatValue:
        """One inventory line's value for one seat, whatever family it reads."""
        if entry.family == FACTS_MANUAL:
            return _manual_value(MANUAL_STATS[entry.name], manual_rows.get(spec.player_id) or {})
        found = context_values.get((spec.player, entry.name))
        if found is not None:
            return found
        reason = _unsupported_reason(entry.definition) if entry.definition is not None else ""
        return StatValue(
            entry.name,
            entry.label,
            None,
            None,
            entry.unit,
            availability=UNSUPPORTED,
            reason=reason or "the definition cannot be read for this population",
            family=FACTS_CONTEXT,
        )

    def _manual_rows(
        self,
        db: Any,
        specs: Sequence[ReplayPopulationSpec],
        stat_names: Sequence[str],
    ) -> dict[Any, dict[str, Any]]:
        """The manual aggregates of a population, keyed by ``HandsPlayers.playerId``.

        The hand count is always asked for, even when the caller did not request
        the ``hands`` stat: it is what tells "never did it" from "never had the
        chance", and a rate over no opportunity is reported missing rather than
        as a zero.
        """
        placeholder = _placeholder(db)
        wanted = sorted({*stat_names, "hands"})
        sql, params = manual_population_query(specs, wanted, placeholder)
        cursor = db.get_cursor()
        cursor.execute(sql, params)  # nosec B608  # nosemgrep
        columns = [description[0] for description in cursor.description]
        rows: dict[Any, dict[str, Any]] = {}
        for raw in cursor.fetchall():
            row = dict(zip(columns, raw, strict=False))
            key = _player_key(row.get("player_id"), row.get("player_name"))
            if key is None:
                continue
            row["population_hands"] = row.get("numerator_hands") or 0
            rows[key] = row
        return rows

    def _coverage_rows(self, db: Any, specs: Sequence[ReplayPopulationSpec]) -> dict[Any, Coverage]:
        """Hands, span and decision coverage of a population, in two statements.

        Grouped by player, like the manual aggregate: a table of nine seats costs
        two statements here, not eighteen, and both are bounded by the same
        cutoff the values were.
        """
        placeholder = _placeholder(db)
        span_sql, span_params = _span_statement(specs, placeholder)
        cursor = db.get_cursor()
        cursor.execute(span_sql, span_params)  # nosec B608  # nosemgrep
        spans: dict[Any, tuple[int, Any, Any, int]] = {}
        for raw in cursor.fetchall():
            key = _player_key(raw[0], raw[1])
            if key is not None:
                spans[key] = (int(raw[2] or 0), raw[3], raw[4], int(raw[5] or 0))
        decision_sql, decision_params = _decision_statement(specs, placeholder)
        cursor.execute(decision_sql, decision_params)  # nosec B608  # nosemgrep
        decisions: dict[Any, tuple[int, int]] = {}
        for raw in cursor.fetchall():
            key = _player_key(raw[0], raw[1])
            if key is not None:
                decisions[key] = (int(raw[2] or 0), int(raw[3] or 0))
        coverage: dict[Any, Coverage] = {}
        for key, (hands, earliest, latest, late) in spans.items():
            counted = decisions.get(key, (0, 0))
            coverage[key] = Coverage(
                hands=hands,
                decisions=counted[0],
                decision_hands=counted[1],
                earliest=_as_datetime(earliest),
                latest=_as_datetime(latest),
                late_hand_players=late,
            )
        for key, counted in decisions.items():
            coverage.setdefault(
                key,
                Coverage(hands=0, decisions=counted[0], decision_hands=counted[1], earliest=None, latest=None),
            )
        return coverage

    def _context_values(
        self,
        db: Any,
        specs: Sequence[ReplayPopulationSpec],
        entries: Sequence[StatEntry],
        stale: tuple[str, ...],
        coverage: Mapping[Any, Coverage],
    ) -> dict[tuple[str, str], StatValue]:
        """Every contextual definition for every seat, one query per definition."""
        values: dict[tuple[str, str], StatValue] = {}
        for entry in entries:
            if entry.definition is None:
                continue
            reason = _unsupported_reason(entry.definition)
            if reason:
                for spec in specs:
                    values[(spec.player, entry.name)] = _unsupported_context(entry, reason)
                continue
            rows = self._context_rows(db, specs, entry.definition) if not stale else {}
            for spec in specs:
                seat_coverage = _coverage_for(spec, coverage)
                values[(spec.player, entry.name)] = _context_value(
                    entry.definition,
                    rows.get(spec.player),
                    stale=stale,
                    decisions=seat_coverage.decisions,
                )
        return values

    def _context_rows(
        self,
        db: Any,
        specs: Sequence[ReplayPopulationSpec],
        definition: StatDefinition,
    ) -> dict[str, Any]:
        """One definition over every seat of a population, grouped by player."""
        base = specs[0]
        filters = self._context_filters(specs, base)
        query = resolve_query(definition, filters, self.registry().fragments, cutoff=Cutoff(base.cutoff))
        result = run_query(db, replace(query, group_by=("player",)))
        return {str(row.group["player"]): row for row in result.rows}

    @staticmethod
    def _context_filters(specs: Sequence[ReplayPopulationSpec], base: ReplayPopulationSpec) -> dict[str, Any]:
        """The engine filters of the same population the manual family counts.

        Written as the engine's own filter names -- ``identity`` is the (site,
        alias) pair it already models -- so a point-in-time value and the same
        definition in a report answer from one vocabulary. The cutoff is *not*
        among them: it travels on the query (``Query.cutoff``), where no
        composition step can drop it.
        """
        filters: dict[str, Any] = {
            "identity": [spec.identity() for spec in specs],
            "tournament": base.scope == SCOPE_TOUR,
        }
        for name, value in (("game", base.category), ("limit", base.limit_type), ("currency", base.currency)):
            if value:
                filters[name] = value
        band = comparable_blind_band(base)
        if band is not None:
            filters["big_blind"] = [band[0], band[1]]
        filters["seats"] = [base.seats_low, base.seats_high]
        filters.update(base.context_filters())
        return filters

    # -- database facts ----------------------------------------------------

    @staticmethod
    def _database_identity(db: Any) -> str:
        """Which database a result belongs to, so two never share a cache entry."""
        name = getattr(db, "db_name", "") or getattr(db, "database", "")
        return f"{getattr(db, 'db_server', '')}:{getattr(db, 'backend', '')}:{name}"

    @staticmethod
    def _database_revision(db: Any) -> str:
        """The database's revision: the newest hand id and how many there are.

        Reading it costs one indexed aggregate per call and is what makes an
        import -- a late import above all -- invalidate the cache without an
        importer hook that a cancelled or concurrent import could miss.
        """
        cursor = db.get_cursor()
        cursor.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM Hands")  # nosec B608  # nosemgrep
        row = cursor.fetchone() or (0, 0)
        return f"{int(row[0])}:{int(row[1])}"


def _empty_coverage() -> Coverage:
    """The coverage of a population that could not be read."""
    return Coverage(hands=0, decisions=0, decision_hands=0, earliest=None, latest=None)


def _player_key(player_id: Any, player_name: Any) -> Any:
    """How a population row names one seat: its id, or its alias without one."""
    if player_id is not None:
        return int(player_id)
    return None if player_name is None else str(player_name)


def _coverage_for(spec: ReplayPopulationSpec, rows: Mapping[Any, Coverage]) -> Coverage:
    """One seat's coverage out of the batched read."""
    found = rows.get(spec.player_id) if spec.player_id is not None else None
    if found is None:
        found = rows.get(spec.player)
    return found if found is not None else _empty_coverage()


def _unsupported_context(entry: StatEntry, reason: str) -> StatValue:
    """A contextual stat the inventory lists but cannot answer."""
    return StatValue(
        entry.name,
        entry.label,
        None,
        None,
        entry.unit,
        availability=UNSUPPORTED,
        reason=reason,
        family=FACTS_CONTEXT,
    )


def _as_datetime(value: Any) -> datetime | None:
    """A stored timestamp, whether the driver hands back text or a datetime."""
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value)[:19])
    except ValueError:
        return None


def _placeholder(db: Any) -> str:
    """The backend's bind marker."""
    try:
        return str(db.sql.query["placeholder"])
    except (AttributeError, KeyError):
        return "%s"


def _backend_name(db: Any) -> str:
    """The Database backend constant as the engine's name."""
    names: dict[int, str] = {2: "mysql", 3: "postgresql", 4: "sqlite"}
    backend = getattr(db, "backend", None)
    return names[backend] if isinstance(backend, int) and backend in names else "mysql"


__all__ = [
    "AVAILABLE",
    "FACTS_CONTEXT",
    "FACTS_MANUAL",
    "MANUAL_STATS",
    "MISSING",
    "RECONSTRUCTED_LABEL",
    "REPLAY_POPULATION_VERSION",
    "SCOPES",
    "SCOPE_RING",
    "SCOPE_TOUR",
    "STALE",
    "SESSION_LENGTH",
    "UNIT_BP",
    "UNIT_CENTS",
    "UNIT_COUNT",
    "UNSUPPORTED",
    "WINDOW_ALL",
    "WINDOW_SESSION",
    "WINDOW_TODAY",
    "WINDOWS",
    "Coverage",
    "ManualStatSpec",
    "PointInTimeCache",
    "PointInTimeStats",
    "PopulationMetadata",
    "PopulationWindow",
    "ReplayPopulationSpec",
    "ReplayStatsProvider",
    "StatEntry",
    "StatValue",
    "drilldown_query",
    "inventory",
    "manual_population_query",
    "poker_day_start",
    "seat_bounds",
    "spec_for_hand",
    "window_interval",
]
