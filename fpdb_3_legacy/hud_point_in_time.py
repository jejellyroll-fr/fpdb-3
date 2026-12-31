"""Point-in-time statistics for the dynamic replay HUD (#985).

The Replayer shows a frame of a hand from the past and, next to every seat, the
tendencies that player had **at that moment** (#983). This module answers that
question -- what a player's statistics were over the hands they had played
*before* the replayed hand was dealt -- and it is the façade of four parts:

* :mod:`fpdb_3_legacy.replay_population` -- what a population is: the cut, the
  comparable game, the window, the table-size band;
* :mod:`fpdb_3_legacy.replay_population_sql` -- how it is read, in bounded
  statements grouped by player;
* :mod:`fpdb_3_legacy.replay_stat_inventory` -- which stats can be stated, from
  which facts, and how a missing one is reported instead of zeroed;
* this module -- the cache, the provider, and the contract they implement.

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
hand in the database (:func:`fpdb_3_legacy.replay_population.window_interval`).
They end where the cutoff is, so a session window is the session *up to that
frame* -- never the session's later hands, which is what "the session" would
mean if it were read from totals.

What the numbers are not
------------------------

A reconstruction is computed **now**, from the whole stored history, with the
profile and the rules in force today -- including hands imported long after the
replayed one. It is not a record of what a HUD showed at that instant, and
:data:`RECONSTRUCTED_LABEL` says so on every result, with
:attr:`Coverage.late_hand_players` counting the population rows that were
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
from datetime import datetime
from typing import Any, Final

from . import analytics_lifecycle
from .analytics_definitions import DefinitionRegistry, StatDefinition, get_registry, resolve_query
from .analytics_query import Cutoff, run_query
from .hud_day import SQL_TIME_FORMAT
from .loggingFpdb import get_logger
from .replay_population import (
    REPLAY_POPULATION_VERSION,
    SCOPE_RING,
    SCOPE_TOUR,
    SCOPES,
    SESSION_LENGTH,
    WINDOW_ALL,
    WINDOW_SESSION,
    WINDOW_TODAY,
    WINDOWS,
    GameProfile,
    PopulationWindow,
    ReplayHand,
    ReplayPopulationSpec,
    SeatProfile,
    poker_day_start,
    seat_bounds,
    spec_for_hand,
    window_interval,
)
from .replay_population_sql import (
    _DRILLDOWN_PAGE,
    _decision_statement,
    _span_statement,
    comparable_blind_band,
    drilldown_query,
    manual_population_query,
)
from .replay_stat_inventory import (
    AVAILABLE,
    FACTS_CONTEXT,
    FACTS_MANUAL,
    MANUAL_ENTRIES,
    MANUAL_STATS,
    MISSING,
    STALE,
    UNIT_BP,
    UNIT_CENTS,
    UNIT_COUNT,
    UNSUPPORTED,
    ManualStatSpec,
    StatEntry,
    StatReading,
    context_entry,
    context_value,
    inventory,
    manual_value,
    rate_in_bp,
    unsupported_reading,
    unsupported_reason,
)

log = get_logger("hud_point_in_time")

#: What every result says about itself: a reconstruction, not a memory.
RECONSTRUCTED_LABEL: Final = (
    "Reconstructed now from the stored history, with today's profile and rules; "
    "not what a HUD showed at that instant."
)

#: Why a manual stat cannot answer under the profile's contextual filters: they
#: narrow a *decision* population (a position, a street, a facing bet), and
#: ``HandsPlayers`` -- one row per hand and player -- holds no such dimension.
#: Returning the unfiltered aggregate instead would print a whole population
#: under a restricted label, which is the one thing worse than no number.
_CONTEXT_NARROWED_MANUAL: Final = (
    "the profile's contextual filters narrow a decision population; the HandsPlayers aggregate cannot express them"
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
    values: Mapping[str, StatReading]
    population: PopulationMetadata
    drilldown: str = ""

    @property
    def cutoff(self) -> datetime:
        """The instant this result stops at."""
        return self.spec.hand.cutoff

    def value(self, name: str) -> StatReading:
        """One stat, or an explicit ``unsupported`` entry for an unknown name."""
        found = self.values.get(name)
        if found is not None:
            return found
        return unsupported_reading(
            StatEntry(name, name, FACTS_CONTEXT, UNIT_BP),
            "this result was not read for that stat, or no definition computes it "
            "over a point-in-time population",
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
    (profile and context included), the player, the stats that were asked for and
    the version of these rules. The revision is what makes an import -- of a hand
    played yesterday, imported today -- invalidate the entries that must not
    include it: the newest ``Hands.id`` and the hand count both move, so the next
    read misses and recomputes. The requested names are in there for the same
    reason: a result built for ``('hands',)`` holds no ``vpip``, and serving it
    for a read that asked for ``vpip`` would answer "unsupported" for a stat
    nobody computed. Nothing is written anywhere, and nothing is keyed on "now".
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

    def key(
        self,
        spec: ReplayPopulationSpec,
        identity: str,
        revision: str,
        names: Sequence[str] | None = None,
    ) -> str:
        """The cache key of one seat's result for one set of requested stats.

        ``names`` is the stat set the result holds; ``None`` is the whole
        inventory, so a caller that asks for everything shares one entry.
        """
        requested = "*" if names is None else tuple(sorted(set(names)))
        return repr((identity, revision, REPLAY_POPULATION_VERSION, requested, spec.key()))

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
# The provider.
# ---------------------------------------------------------------------------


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

    def stats_for(
        self, db: Any, spec: ReplayPopulationSpec, *, names: Sequence[str] | None = None
    ) -> PointInTimeStats:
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
        # The requested names are part of what a result is: a read of ``hands``
        # must never be served for a read of ``vpip``, whose values it does not
        # hold. They travel with the profile through the cache key.
        key_names = tuple(entry.name for entry in requested)
        identity = self._database_identity(db)
        revision = self._database_revision(db)
        results: dict[str, PointInTimeStats] = {}
        pending: list[ReplayPopulationSpec] = []
        for spec in specs:
            cached = self._cache.get(self._cache.key(spec, identity, revision, key_names))
            if cached is None:
                pending.append(spec)
            else:
                results[spec.player] = cached
        for group in self._profile_groups(pending):
            results.update(self._read_group(db, group, requested, identity, revision, key_names))
        return {spec.player: results[spec.player] for spec in specs}

    def drilldown_hand_ids(
        self, db: Any, spec: ReplayPopulationSpec, limit: int | None = None
    ) -> tuple[int, ...]:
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
        key_names: tuple[str, ...],
    ) -> dict[str, PointInTimeStats]:
        """Read one population for all of its seats, then cache each result."""
        manual_names = [entry.name for entry in entries if entry.family == FACTS_MANUAL]
        context_entries = [entry for entry in entries if entry.family == FACTS_CONTEXT]
        # Every seat of this population carries contextual filters: the manual
        # aggregate cannot express them, so it is not read at all rather than
        # read and discarded.
        if all(spec.context for spec in specs):
            manual_names = []
        manual_rows = self._manual_rows(db, specs, manual_names) if manual_names else {}
        stale = tuple(analytics_lifecycle.stale_subsystems(db))
        coverage_rows = self._coverage_rows(db, specs)
        context_values = self._context_values(db, specs, context_entries, stale, coverage_rows)
        reads: dict[str, PointInTimeStats] = {}
        for spec in specs:
            coverage = _coverage_for(spec, coverage_rows)
            populated = PopulationMetadata(spec=spec, coverage=coverage, stale_subsystems=stale)
            values: dict[str, StatReading] = {}
            for entry in entries:
                values[entry.name] = self._value_of(entry, spec, manual_rows, context_values)
            statement, _params = drilldown_query(spec, _placeholder(db), _DRILLDOWN_PAGE)
            stats = PointInTimeStats(
                spec=spec,
                values=values,
                population=populated,
                drilldown=statement,
            )
            self._cache.put(self._cache.key(spec, identity, revision, key_names), stats)
            reads[spec.player] = stats
        return reads

    @staticmethod
    def _value_of(
        entry: StatEntry,
        spec: ReplayPopulationSpec,
        manual_rows: Mapping[Any, dict[str, Any]],
        context_values: Mapping[tuple[str, str], StatReading],
    ) -> StatReading:
        """One inventory line's value for one seat, whatever family it reads."""
        if entry.family == FACTS_MANUAL:
            if spec.context:
                return unsupported_reading(entry, _CONTEXT_NARROWED_MANUAL)
            return manual_value(MANUAL_STATS[entry.name], manual_rows.get(spec.player_id) or {})
        found = context_values.get((spec.player, entry.name))
        if found is not None:
            return found
        reason = unsupported_reason(entry.definition) if entry.definition is not None else ""
        return unsupported_reading(
            entry, reason or "the definition cannot be read for this population"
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
    ) -> dict[tuple[str, str], StatReading]:
        """Every contextual definition for every seat, one query per definition."""
        values: dict[tuple[str, str], StatReading] = {}
        for entry in entries:
            if entry.definition is None:
                continue
            reason = unsupported_reason(entry.definition)
            if reason:
                for spec in specs:
                    values[(spec.player, entry.name)] = unsupported_reading(entry, reason)
                continue
            rows = self._context_rows(db, specs, entry.definition) if not stale else {}
            for spec in specs:
                seat_coverage = _coverage_for(spec, coverage)
                values[(spec.player, entry.name)] = context_value(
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
        query = resolve_query(definition, filters, self.registry().fragments, cutoff=Cutoff(base.hand.cutoff))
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

        The window's start *is* among them (``date_from``), because a range that
        only the manual aggregate honoured would make a session or day window
        mean two different populations in one result: the contextual value would
        keep counting the whole history while claiming the window.
        """
        game, seat = base.game, base.seat
        filters: dict[str, Any] = {
            "identity": [spec.identity() for spec in specs],
            "tournament": game.scope == SCOPE_TOUR,
        }
        for name, value in (("game", game.category), ("limit", game.limit_type), ("currency", game.currency)):
            if value:
                filters[name] = value
        band = comparable_blind_band(base)
        if band is not None:
            filters["big_blind"] = [band[0], band[1]]
        filters["seats"] = [seat.seats_low, seat.seats_high]
        window = base.interval
        if window.start is not None:
            filters["date_from"] = window.start.strftime(SQL_TIME_FORMAT)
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


def context_filters(specs: Sequence[ReplayPopulationSpec]) -> dict[str, Any]:
    """The engine filters a point-in-time read asks for these seats (#987).

    The provider's own builder, offered to callers that hand the same population
    to another screen -- the Research handoff of the Replayer -- so the population
    they carry is the one the read counted, and not a second spelling of it. The
    cutoff is not among the filters: it travels on ``Query.cutoff``.
    """
    if not specs:
        raise ValueError("A population needs at least one seat")
    return ReplayStatsProvider._context_filters(specs, specs[0])  # pylint: disable=protected-access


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


__all__ = [
    "AVAILABLE",
    "FACTS_CONTEXT",
    "FACTS_MANUAL",
    "MANUAL_ENTRIES",
    "MANUAL_STATS",
    "MISSING",
    "RECONSTRUCTED_LABEL",
    "REPLAY_POPULATION_VERSION",
    "SCOPES",
    "SCOPE_RING",
    "SCOPE_TOUR",
    "SESSION_LENGTH",
    "STALE",
    "UNIT_BP",
    "UNIT_CENTS",
    "UNIT_COUNT",
    "UNSUPPORTED",
    "WINDOWS",
    "WINDOW_ALL",
    "WINDOW_SESSION",
    "WINDOW_TODAY",
    "Coverage",
    "GameProfile",
    "ManualStatSpec",
    "PointInTimeCache",
    "PointInTimeStats",
    "PopulationMetadata",
    "PopulationWindow",
    "ReplayHand",
    "ReplayPopulationSpec",
    "ReplayStatsProvider",
    "SeatProfile",
    "StatEntry",
    "StatReading",
    "comparable_blind_band",
    "context_entry",
    "context_filters",
    "context_value",
    "drilldown_query",
    "inventory",
    "manual_population_query",
    "manual_value",
    "poker_day_start",
    "rate_in_bp",
    "seat_bounds",
    "spec_for_hand",
    "unsupported_reading",
    "unsupported_reason",
    "window_interval",
]
