"""The point-in-time population, expressed as bounded SQL (#985).

One population is read through a handful of statements: an aggregate over
``HandsPlayers`` for the manual stats, a span count and a decision count for the
coverage, a drill-down listing, and one compiled definition per contextual stat.
All of them are grouped by ``hp.playerId``, so a table of nine seats costs the
same number of round trips as a single seat, and all of them are bounded by the
same :func:`fpdb_3_legacy.analytics_query.cutoff_condition` the query engine
uses for its own cutoff (``h.startTime < ?``, the replayed hand excluded by
identity).

The bound is strict and never expressed through ``Hands.id``: an id follows the
order of import, so a hand played yesterday but imported today would fall on the
wrong side of a cut taken from it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

from .analytics_query import escape_literal_percent
from .hud_day import SQL_TIME_FORMAT
from .replay_population import ReplayPopulationSpec
from .replay_stat_inventory import MANUAL_STATS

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
    stake, and with a small one it means "this stake only". Both sides are cents
    (``Gametypes.bigBlind``), so the band is a comparison of like with like. A
    tournament's blind is the game type's -- fpdb does not store the level per
    hand -- so an MTT population narrows by ``blind_level`` when the caller
    states one.
    """
    game = spec.game
    low: float | None = None
    high: float | None = None
    if game.big_blind > 0:
        multiplier = max(int(game.bb_mult), 1)
        low, high = game.big_blind / multiplier, game.big_blind * multiplier
    if game.blind_level is not None:
        level_low, level_high = float(game.blind_level[0]), float(game.blind_level[1])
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
    pairs = [f"(s.name = {placeholder} AND p.name = {placeholder})" for spec in specs]
    params: list[Any] = []
    for spec in specs:
        params.extend([spec.hand.site, spec.player])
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
    game, seat = base.game, base.seat
    conditions: list[str] = []
    params: list[Any] = []
    if identity:
        condition, identity_params = _identity_condition(specs, placeholder, alias)
        conditions.append(condition)
        params.extend(identity_params)
    conditions.append(f"h.startTime < {placeholder}")
    params.append(base.hand.cutoff.strftime(SQL_TIME_FORMAT))
    conditions.append(f"h.id <> {placeholder}")
    params.append(int(base.hand.db_hand_id))
    window = base.interval
    if window.start is not None:
        conditions.append(f"h.startTime >= {placeholder}")
        params.append(window.start.strftime(SQL_TIME_FORMAT))
    # Comparable games: the live HUD's own rule (same site, type, category, limit
    # type and a big-blind band), plus the currency it shows money in -- a total
    # over two currencies is not a total.
    conditions.append(f"g.type = {placeholder}")
    params.append(game.scope)
    for column, value in (
        ("category", game.category),
        ("limitType", game.limit_type),
        ("currency", game.currency),
    ):
        if value:
            conditions.append(f"g.{column} = {placeholder}")
            params.append(value)
    band = comparable_blind_band(base)
    if band is not None:
        conditions.append(f"g.bigBlind BETWEEN {placeholder} AND {placeholder}")
        params.extend([band[0], band[1]])
    conditions.append(f"h.seats BETWEEN {placeholder} AND {placeholder}")
    params.extend([int(seat.seats_low), int(seat.seats_high)])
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
    imported_at = specs[0].hand.imported_at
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


__all__ = [
    "comparable_blind_band",
    "drilldown_query",
    "manual_population_query",
]
