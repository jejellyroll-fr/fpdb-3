"""Descriptive longitudinal performance windows (#1062, first tranche).

#1061 made it possible to take a population's aggregates out of the application
safely; #1062 asks what those aggregates mean *over time*: did the player's
realized results change between two fixed windows, at which stakes was the
volume played, and how sure can anyone be of a bb/100 figure. This module is
the descriptive half of that question. It deliberately does not answer the
causal one -- nothing here reads observed profit or rising stakes as skill,
coaching or a recommendation to move up.

The module is a reporting layer over contracts that already exist, not a second
analytics engine:

* **Windows** are fixed bounds -- calendar bounds or a hand count, always
  ending at a strict cutoff -- expressed with the engine's own ``date_from``
  filter and :class:`analytics_query.Cutoff`. Cohort membership is the caller's
  engine filters and nothing else: no definition may use information from
  after the window, and the strict cutoff makes that enforceable rather than
  promised (#985).
* **The per-hand series** is compiled by the engine's own pieces
  (``compile_filters``, ``_from_clause``, ``_expand_sources``, ``_apply_cutoff``
  -- the same imports :mod:`analytics_profit` uses), so a window sees exactly
  the population its filters name, on SQLite, PostgreSQL and MySQL alike. The
  rows feed :func:`session_analytics.build_sessions`, reusing the Session
  Viewer's segmentation (30-minute gap, currency change) instead of
  re-inventing one.
* **The money figures** are the Session Viewer's own: realized net bb/100,
  peak/low and drawdown come from :mod:`session_analytics`. The all-in
  adjusted EV is reported **only over the hands the equity engine actually
  priced** (``HandsPlayers.allInEVCalculated``), with the coverage stated next
  to it -- the stored ``allInEV`` defaults to the realized profit on unpriced
  hands, so summing it everywhere would fill missing EV from observed profit,
  which this module refuses to do. Rake is reported separately, and
  rewards/rakeback carry an explicit ``not_recorded`` status: the schema holds
  no such column, and nothing is filled in from profit.
* **Uncertainty** is a deterministic cluster bootstrap over the sessions (the
  independent unit, documented), because decisions inside a session are not
  independent draws; when the unit cannot be established the report says
  ``unsupported`` with the reason instead of quoting an interval.
* **Export compatibility**: :func:`export_window` hands the window's population
  query to #1061's :func:`research_export.build_export`, so a longitudinal
  window leaves the machine under the same privacy contract as any other
  research export. Hand-count windows are refused there: "the last N hands" is
  not an engine-expressible criterion, and naming the hand ids would leak them.

The dated derivatives of the series -- stake-transition events, per-session
bankroll quotes, incremental watermarks -- live in the sibling module
:mod:`research_longitudinal_series`, the versioned export of a study in
:mod:`research_longitudinal_export`, and the consented paired comparison in
:mod:`research_longitudinal_paired`. Out of scope (#1062 follow-ups): any UI.
"""

from __future__ import annotations

import calendar
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from . import research_browser as rb
from .analytics_query import (
    Cutoff,
    Query,
    _apply_cutoff,
    _backend_name,
    _expand_sources,
    _from_clause,
    _placeholder,
    compile_filters,
    escape_literal_percent,
    run_hand_ids,
)
from .hud_day import parse_time
from .research_export import ExportConfig, ResearchExport, build_export
from .session_analytics import SessionMetrics, build_sessions, summarize_sessions

#: The bootstrap replicates and the seed that makes them reproducible: the same
#: rows always produce the same interval, on any machine.
BOOTSTRAP_REPLICATES: Final = 2000
BOOTSTRAP_SEED: Final = 20260301
BOOTSTRAP_LEVEL: Final = 0.95

#: The uncertainty statuses a report can carry.
STATUS_BOOTSTRAP: Final = "cluster_bootstrap"
STATUS_UNSUPPORTED: Final = "unsupported"

#: The EV coverage statuses: the adjusted figures exist over priced hands, or
#: they do not exist at all.
STATUS_PRICED: Final = "priced"

#: The rewards/rakeback status: the schema holds no such column, so the report
#: says so instead of deriving anything from profit.
STATUS_NOT_RECORDED: Final = "not_recorded"

#: The independent unit the bootstrap resamples, named in every interval.
CLUSTER_UNIT: Final = "session"


# ---------------------------------------------------------------------------
# Windows.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    """A fixed window: calendar bounds, a hand count, or both.

    ``start`` is an inclusive lower bound (the engine's ``date_from``
    semantics); ``end`` is a **strict** upper bound -- a hand starting exactly
    at ``end``, and every tie with it, is outside the window, because a tie
    cannot be ordered without a second chronology nobody stores. ``hand_count``
    keeps only the last N distinct hands inside the bounds, in chronological
    order. A window with no bounds at all is the whole history, and the report
    says so.
    """

    start: datetime | None = None
    end: datetime | None = None
    hand_count: int | None = None

    def __post_init__(self) -> None:
        if self.hand_count is not None and (
            not isinstance(self.hand_count, int) or isinstance(self.hand_count, bool) or self.hand_count <= 0
        ):
            raise ValueError(f"hand_count must be a positive integer, not {self.hand_count!r}")
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError(f"a window needs start < end, not {self.start!r} .. {self.end!r}")

    def describe(self) -> str:
        """The window as a reader sees it, bounds included."""
        parts: list[str] = []
        if self.start is not None:
            parts.append(f"from {self.start}")
        if self.end is not None:
            parts.append(f"strictly before {self.end}")
        if self.hand_count is not None:
            parts.append(f"last {self.hand_count} hands")
        return " ".join(parts) if parts else "the whole history"


def _window_query(filters: Mapping[str, Any], window: Window) -> Query:
    """The engine query whose population is the window.

    The upper bound is the engine's strict :class:`Cutoff`, not the inclusive
    ``date_to`` filter: a hand sharing the bound's timestamp cannot be ordered
    against it, and a longitudinal study must never see a hand it cannot have
    seen. Membership is the caller's filters and nothing else.
    """
    merged = dict(filters)
    if window.start is not None:
        if "date_from" in merged or "date_to" in merged:
            raise ValueError("a window carries its own date bounds; remove date_from/date_to from the filters")
        merged["date_from"] = window.start
    cutoff = Cutoff(window.end) if window.end is not None else None
    return Query(metric="opportunities", filters=merged, cutoff=cutoff)


# ---------------------------------------------------------------------------
# The per-hand series, compiled by the engine.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HandRow:  # pylint: disable=too-many-instance-attributes  # one recorded field per series column, read together per hand
    """One hand-player row of the series: the money of a hand, once."""

    hand_id: int
    player_id: int
    start_time: datetime
    profit_minor: float
    all_in_ev_minor: float
    all_in_ev_calculated: bool
    rake_minor: float
    big_blind_minor: float
    currency: str
    game: str
    tournament: bool
    site_id: int | None = None
    limit_type: str | None = None
    max_seats: int | None = None
    stored_currency: str | None = None

    def session_row(self) -> tuple[Any, ...]:
        """The ``session_analytics.build_sessions`` row shape for this hand."""
        epoch = calendar.timegm(self.start_time.utctimetuple())
        return (
            self.hand_id,
            epoch,
            self.profit_minor,
            self.all_in_ev_minor,
            self.big_blind_minor,
            self.currency,
        )


def _number(value: Any) -> float:
    """A database number as a float (psycopg hands back Decimal)."""
    return float(value) if value is not None else 0.0


def _compile_series(query: Query, placeholder: str, backend: str) -> tuple[str, tuple[Any, ...]]:
    """The per-hand-player series, compiled from the engine's own pieces.

    The pattern is :mod:`analytics_profit`'s: the filters, the joins and the
    cutoff are the engine's, and the money columns are read once per distinct
    (hand, player) pair -- a hand where the player made three decisions
    contributes its result once. The ``HandsPlayers`` join is inner: a hand
    with no stored hand-player row has no money to report.
    """
    _spec, filters, _numerator = query.resolved()
    where, where_params, aliases = compile_filters(filters, placeholder, backend)
    _apply_cutoff(query, where, where_params, aliases, placeholder)
    # The series always reads the hand, the game type and the hand-player row:
    # the stake, the currency and the money live there, not on the decision.
    needed = _expand_sources(aliases | {"A", "H", "G"})
    from_clause = _from_clause(needed)
    conditions = " AND ".join(f"({condition})" for condition in where) if where else "1=1"
    # Every selected column is functionally dependent on the (hand, player)
    # pair, so DISTINCT collapses a hand's several decisions into one row; the
    # ORDER BY columns are all in the select list, as PostgreSQL requires.
    # The aliases are lowercase on purpose: PostgreSQL folds an unquoted alias
    # to lower case, so a camelCase alias would come back spelled differently
    # on the two backends (the engine's own aliases are lowercase for the same
    # reason).
    sql = (
        "SELECT DISTINCT A.handId AS handid, A.playerId AS playerid, H.startTime AS starttime,\n"
        "  HP.totalProfit AS totalprofit, HP.allInEV AS allinev,\n"
        "  HP.allInEVCalculated AS allinevcalculated, HP.rake AS rake,\n"
        "  G.bigBlind AS bigblind, G.currency AS currency, G.category AS category,\n"
        "  H.tourneyId AS tourneyid, G.siteId AS siteid, G.limitType AS limittype, G.maxSeats AS maxseats\n"
        f"{from_clause}\n"
        "JOIN HandsPlayers HP ON HP.handId = A.handId AND HP.playerId = A.playerId\n"
        f"WHERE {conditions}\n"
        "ORDER BY H.startTime, A.handId, A.playerId"
    )
    return escape_literal_percent(sql, placeholder), tuple(where_params)


def read_series(db: Any, filters: Mapping[str, Any], window: Window) -> list[HandRow]:
    """The window's per-hand-player rows, chronological, hand count applied.

    A longitudinal window is per player -- the Session Viewer's segmentation
    (a 30-minute gap ends a session) is meaningless across players -- so rows
    spanning several players are refused with the way to narrow them, rather
    than silently pooled into sessions nobody played.
    """
    query = _window_query(filters, window)
    sql, params = _compile_series(query, _placeholder(db), _backend_name(db))
    cursor = db.get_cursor()
    cursor.execute(sql, params)  # nosec B608  # nosemgrep - compiled from the engine's registries
    columns = [description[0] for description in cursor.description]
    rows: list[HandRow] = []
    for raw in cursor.fetchall():
        row = dict(zip(columns, raw))
        start = parse_time(row["starttime"])
        if start is None:
            continue  # a hand with no start time cannot be placed in a window
        rows.append(
            HandRow(
                hand_id=int(row["handid"]),
                player_id=int(row["playerid"]),
                start_time=start,
                profit_minor=_number(row["totalprofit"]),
                all_in_ev_minor=_number(row["allinev"]),
                all_in_ev_calculated=bool(row["allinevcalculated"]),
                rake_minor=_number(row["rake"]),
                big_blind_minor=_number(row["bigblind"]),
                currency=str(row["currency"] or "UNKNOWN").upper(),
                game=str(row["category"] or "unknown"),
                tournament=row["tourneyid"] is not None,
                site_id=int(row["siteid"]) if row["siteid"] is not None else None,
                limit_type=str(row["limittype"]) if row["limittype"] else None,
                max_seats=int(row["maxseats"]) if row["maxseats"] is not None else None,
                stored_currency=str(row["currency"]) if row["currency"] else None,
            )
        )
    players = {row.player_id for row in rows}
    if len(players) > 1:
        raise ValueError(
            f"a longitudinal window is per player and these filters select {len(players)}: "
            "narrow them to one identity (player, identity or hero)"
        )
    if window.hand_count is not None:
        rows = _last_hands(rows, window.hand_count)
    return rows


def _last_hands(rows: Sequence[HandRow], count: int) -> list[HandRow]:
    """The last ``count`` distinct hands of a chronological series."""
    seen: set[int] = set()
    hand_ids: list[int] = []
    for row in rows:
        if row.hand_id not in seen:
            seen.add(row.hand_id)
            hand_ids.append(row.hand_id)
    keep = set(hand_ids[-count:])
    return [row for row in rows if row.hand_id in keep]


# ---------------------------------------------------------------------------
# The report.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StakeExposure:
    """One stake's share of a window: volume and realized result in bb."""

    big_blind_minor: float
    hands: int
    profit_bb: float | None
    bb_per_100: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "big_blind_minor": self.big_blind_minor,
            "hands": self.hands,
            "profit_bb": self.profit_bb,
            "bb_per_100": self.bb_per_100,
        }


@dataclass(frozen=True)
class EvCoverage:
    """The all-in adjusted EV and how much of the window it covers.

    The stored ``allInEV`` equals the realized profit on hands the equity
    engine never priced, so the adjusted figures are computed over the priced
    hands only and the coverage says how much of the window that is. Zero
    coverage is an explicit ``unsupported`` status, never a figure filled in
    from profit.
    """

    calculated_hands: int
    hands: int
    ev_bb_per_100: float | None
    status: str  # STATUS_PRICED when priced hands carry the figure, else STATUS_UNSUPPORTED
    bb_calculated_hands: int = 0

    @property
    def coverage(self) -> float | None:
        return self.calculated_hands / self.hands if self.hands else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "calculated_hands": self.calculated_hands,
            "hands": self.hands,
            "coverage": self.coverage,
            "ev_bb_per_100": self.ev_bb_per_100,
            "bb_calculated_hands": self.bb_calculated_hands,
            "status": self.status,
        }


@dataclass(frozen=True)
class Uncertainty:
    """The interval of a window's bb/100, or why there is none.

    The unit is the session -- the Session Viewer's segmentation -- because
    hands inside a session share a table, a stake and a sitting, and are not
    independent draws. The interval is a percentile bootstrap over sessions
    with a fixed seed, so the same rows always produce the same numbers.
    """

    status: str
    unit: str
    low: float | None = None
    high: float | None = None
    level: float = BOOTSTRAP_LEVEL
    replicates: int = 0
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "unit": self.unit,
            "low": self.low,
            "high": self.high,
            "level": self.level,
            "replicates": self.replicates,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class WindowReport:  # pylint: disable=too-many-instance-attributes  # one window, read as a record
    """Everything a fixed window descripts, with its limits stated."""

    window: str
    hands: int
    sessions: int
    distinct_days: int
    players: int
    profit_minor: float | None
    currency: str | None
    profit_bb: float | None
    bb_per_100: float | None
    bb_hands: int
    ev: EvCoverage
    rake_minor: float | None
    rake_per_100_hands: float | None
    rewards_status: str
    max_drawdown_minor: float | None
    max_drawdown_bb: float | None
    stake_exposure: tuple[StakeExposure, ...]
    games: tuple[str, ...]
    formats: tuple[str, ...]
    currencies: tuple[str, ...]
    mixed_stakes: bool
    uncertainty: Uncertainty
    actual_start: datetime | None
    actual_end: datetime | None
    hand_ids: tuple[int, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        """The report as JSON-shaped data, for a report or an export."""
        return {
            "window": self.window,
            "hands": self.hands,
            "sessions": self.sessions,
            "distinct_days": self.distinct_days,
            "players": self.players,
            "profit_minor": self.profit_minor,
            "currency": self.currency,
            "profit_bb": self.profit_bb,
            "bb_per_100": self.bb_per_100,
            "bb_hands": self.bb_hands,
            "ev": self.ev.as_dict(),
            "rake_minor": self.rake_minor,
            "rake_per_100_hands": self.rake_per_100_hands,
            "rewards_status": self.rewards_status,
            "max_drawdown_minor": self.max_drawdown_minor,
            "max_drawdown_bb": self.max_drawdown_bb,
            "stake_exposure": [stake.as_dict() for stake in self.stake_exposure],
            "games": list(self.games),
            "formats": list(self.formats),
            "currencies": list(self.currencies),
            "mixed_stakes": self.mixed_stakes,
            "uncertainty": self.uncertainty.as_dict(),
            "actual_start": str(self.actual_start) if self.actual_start else None,
            "actual_end": str(self.actual_end) if self.actual_end else None,
            "hand_ids": list(self.hand_ids),
            "notes": list(self.notes),
        }


def _drawdown(rows: Sequence[HandRow]) -> tuple[float | None, float | None]:
    """The window's worst peak-to-trough drop, in money and in bb.

    Computed on the cumulative series across the whole window (not per
    session): a longitudinal drawdown is about the window, and a session-local
    figure would hide a decline that spans two sittings. Hands without a
    usable big blind stay in the money series and out of the bb one.
    """
    if not rows:
        return None, None
    cumulative_minor = 0.0
    peak_minor = 0.0
    max_drawdown_minor = 0.0
    cumulative_bb = 0.0
    peak_bb = 0.0
    max_drawdown_bb = 0.0
    bb_usable = False
    for row in rows:
        cumulative_minor += row.profit_minor
        peak_minor = max(peak_minor, cumulative_minor)
        max_drawdown_minor = max(max_drawdown_minor, peak_minor - cumulative_minor)
        if row.big_blind_minor > 0:
            bb_usable = True
            cumulative_bb += row.profit_minor / row.big_blind_minor
            peak_bb = max(peak_bb, cumulative_bb)
            max_drawdown_bb = max(max_drawdown_bb, peak_bb - cumulative_bb)
    return max_drawdown_minor, (max_drawdown_bb if bb_usable else None)


def _stake_exposure(rows: Sequence[HandRow]) -> tuple[StakeExposure, ...]:
    """The window's volume and realized result at each stake, in bb."""
    by_stake: dict[float, list[HandRow]] = {}
    for row in rows:
        by_stake.setdefault(row.big_blind_minor, []).append(row)
    exposure: list[StakeExposure] = []
    for big_blind, stake_rows in sorted(by_stake.items()):
        usable = [row for row in stake_rows if row.big_blind_minor > 0]
        profit_bb = sum(row.profit_minor / row.big_blind_minor for row in usable) if usable else None
        exposure.append(
            StakeExposure(
                big_blind_minor=big_blind,
                hands=len(stake_rows),
                profit_bb=profit_bb,
                bb_per_100=(profit_bb / len(usable) * 100) if profit_bb is not None and usable else None,
            )
        )
    return tuple(exposure)


def _bootstrap(sessions: Sequence[SessionMetrics], replicates: int = BOOTSTRAP_REPLICATES) -> Uncertainty:
    """The percentile bootstrap of bb/100 over sessions, deterministically.

    Sessions with no usable big blind carry no bb figure and stay out of the
    resample; fewer than two usable sessions cannot establish the unit, and
    the report says ``unsupported`` with the reason rather than quoting an
    interval that would make a rumour look measured.
    """
    usable = [session for session in sessions if session.profit_bb is not None and session.bb_hands > 0]
    if len(usable) < 2:
        return Uncertainty(
            status=STATUS_UNSUPPORTED,
            unit=CLUSTER_UNIT,
            reason=(
                f"fewer than two sessions with a usable big blind ({len(usable)}): "
                "the session unit cannot be established"
            ),
        )
    rng = random.Random(BOOTSTRAP_SEED)  # nosec B311  # seeded statistical resampling for reproducibility, not a security use
    estimates: list[float] = []
    for _ in range(replicates):
        sampled = [usable[rng.randrange(len(usable))] for _ in range(len(usable))]
        profit_bb = sum(session.profit_bb or 0.0 for session in sampled)
        bb_hands = sum(session.bb_hands for session in sampled)
        if bb_hands:
            estimates.append(profit_bb / bb_hands * 100)
    if not estimates:
        return Uncertainty(
            status=STATUS_UNSUPPORTED,
            unit=CLUSTER_UNIT,
            reason="no replicate produced a usable big-blind denominator",
        )
    estimates.sort()
    alpha = (1.0 - BOOTSTRAP_LEVEL) / 2.0
    low = estimates[int(alpha * len(estimates))]
    high = estimates[min(int((1.0 - alpha) * len(estimates)), len(estimates) - 1)]
    return Uncertainty(
        status=STATUS_BOOTSTRAP,
        unit=CLUSTER_UNIT,
        low=round(low, 4),
        high=round(high, 4),
        level=BOOTSTRAP_LEVEL,
        replicates=replicates,
    )


def window_report(db: Any, filters: Mapping[str, Any], window: Window) -> WindowReport:
    """The descriptive report of one fixed window.

    Every figure comes from the engine-compiled series and the Session
    Viewer's own arithmetic; the notes state what the window cannot support.
    """
    return _report_from_rows(read_series(db, filters, window), window)


def _report_from_rows(rows: Sequence[HandRow], window: Window) -> WindowReport:
    """The report of an already-read series.

    Split out so a caller that needs the rows themselves -- the longitudinal
    export, which also derives transitions and quotes from them -- reads the
    series once instead of twice. The figures are window_report's own.
    """
    notes: list[str] = []

    if not rows:
        return WindowReport(
            window=window.describe(),
            hands=0,
            sessions=0,
            distinct_days=0,
            players=0,
            profit_minor=None,
            currency=None,
            profit_bb=None,
            bb_per_100=None,
            bb_hands=0,
            ev=EvCoverage(0, 0, None, STATUS_UNSUPPORTED),
            rake_minor=None,
            rake_per_100_hands=None,
            rewards_status=STATUS_NOT_RECORDED,
            max_drawdown_minor=None,
            max_drawdown_bb=None,
            stake_exposure=(),
            games=(),
            formats=(),
            currencies=(),
            mixed_stakes=False,
            uncertainty=Uncertainty(status=STATUS_UNSUPPORTED, unit=CLUSTER_UNIT, reason="the window is empty"),
            actual_start=None,
            actual_end=None,
            hand_ids=(),
            notes=(
                "The window is empty: no hand of the population falls inside its bounds.",
                "Rewards/rakeback are not recorded in the schema and are never derived from profit.",
            ),
        )

    sessions = build_sessions([row.session_row() for row in rows])
    summary = summarize_sessions(sessions)
    hand_ids = tuple(dict.fromkeys(row.hand_id for row in rows))
    distinct_days = len({row.start_time.date() for row in rows})
    currencies = tuple(sorted({row.currency for row in rows}))
    games = tuple(sorted({row.game for row in rows}))
    formats = tuple(sorted({"tournament" if row.tournament else "cash" for row in rows}))

    # The adjusted EV is computed over the priced hands only, as its own
    # series: the stored allInEV defaults to the realized profit elsewhere,
    # and summing it over every hand would fill missing EV from profit. The
    # aggregate is the sessions' own all-in-EV columns (summarize_sessions
    # aggregates realized money only), normalized by the priced hands' blinds.
    priced = [row for row in rows if row.all_in_ev_calculated]
    ev_bb_hands = len({row.hand_id for row in priced if row.big_blind_minor > 0})
    if priced:
        ev_sessions = build_sessions([row.session_row() for row in priced])
        ev_bb = sum(session.all_in_ev_bb or 0.0 for session in ev_sessions)
        ev_bb_hands = sum(session.bb_hands for session in ev_sessions)
        ev_bb_per_100 = (ev_bb / ev_bb_hands * 100) if ev_bb_hands else None
        ev_status = STATUS_PRICED if ev_bb_per_100 is not None else STATUS_UNSUPPORTED
    else:
        ev_bb_per_100 = None
        ev_status = STATUS_UNSUPPORTED
    ev = EvCoverage(
        calculated_hands=len({row.hand_id for row in priced}),
        hands=len(hand_ids),
        ev_bb_per_100=ev_bb_per_100,
        status=ev_status,
        bb_calculated_hands=ev_bb_hands,
    )

    drawdown_minor, drawdown_bb = _drawdown(rows)
    exposure = _stake_exposure(rows)
    stakes = {stake.big_blind_minor for stake in exposure}
    mixed_stakes = len(stakes) > 1
    rake_minor = sum(row.rake_minor for row in rows)

    if window.hand_count is not None and len(hand_ids) < window.hand_count:
        notes.append(
            f"Incomplete window: only {len(hand_ids)} of the requested {window.hand_count} hands exist "
            "inside the bounds."
        )
    if mixed_stakes:
        notes.append(
            "Mixed stakes: bb figures are normalized hand by hand against each hand's own big blind; "
            "read the per-stake exposure rather than the pooled bb/100 alone."
        )
    if any(row.big_blind_minor <= 0 for row in rows):
        notes.append("Some hands have no usable big blind (fixed-limit sentinel): they stay out of bb figures.")
    if len(currencies) > 1:
        notes.append(
            "Multiple currencies: money figures are withheld (bb figures are unitless and stay); "
            "the Session Viewer refuses to pool native currency across currencies too."
        )
    if ev.status == STATUS_UNSUPPORTED and ev.calculated_hands:
        notes.append("All-in adjusted EV has priced hands but no usable big blind for a bb/100 rate.")
    elif ev.status == STATUS_UNSUPPORTED:
        notes.append(
            "All-in adjusted EV is unsupported in this window: no hand was priced by the equity engine, "
            "and missing EV is never filled from observed profit."
        )
    elif ev.coverage is not None and ev.coverage < 1.0:
        notes.append(
            f"All-in adjusted EV covers {ev.calculated_hands} of {ev.hands} hands "
            f"({ev.coverage * 100:.4g}%); the unpriced hands are excluded, not estimated."
        )
    notes.append(
        "Rewards/rakeback are not recorded in the schema (status: not_recorded) and are never derived from profit."
    )
    notes.append(
        "Descriptive only: observed profit and stake changes are not evidence of skill, coaching or a "
        "recommendation to move up."
    )

    money_pooled = len(currencies) <= 1
    return WindowReport(
        window=window.describe(),
        hands=len(hand_ids),
        sessions=len(sessions),
        distinct_days=distinct_days,
        players=len({row.player_id for row in rows}),
        profit_minor=(sum(row.profit_minor for row in rows) if money_pooled else None),
        currency=(currencies[0] if len(currencies) == 1 else None),
        profit_bb=summary.get("profit_bb"),
        bb_per_100=summary.get("bb_per_100"),
        bb_hands=int(summary.get("bb_hands") or 0),
        ev=ev,
        rake_minor=(rake_minor if money_pooled else None),
        rake_per_100_hands=(rake_minor / len(hand_ids) * 100) if money_pooled and hand_ids else None,
        rewards_status=STATUS_NOT_RECORDED,
        max_drawdown_minor=drawdown_minor if money_pooled else None,
        max_drawdown_bb=drawdown_bb,
        stake_exposure=exposure,
        games=games,
        formats=formats,
        currencies=currencies,
        mixed_stakes=mixed_stakes,
        uncertainty=_bootstrap(sessions),
        actual_start=rows[0].start_time,
        actual_end=rows[-1].start_time,
        hand_ids=hand_ids,
        notes=tuple(notes),
    )


# ---------------------------------------------------------------------------
# Fixed pre/post comparison.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WindowComparison:
    """Two fixed windows side by side, with what changed disclosed."""

    before: WindowReport
    after: WindowReport
    delta_bb_per_100: float | None
    delta_hands: int
    delta_sessions: int
    composition_changed: bool
    notes: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "before": self.before.as_dict(),
            "after": self.after.as_dict(),
            "delta_bb_per_100": self.delta_bb_per_100,
            "delta_hands": self.delta_hands,
            "delta_sessions": self.delta_sessions,
            "composition_changed": self.composition_changed,
            "notes": list(self.notes),
        }


def _stake_composition(report: WindowReport) -> tuple[tuple[float, float], ...]:
    """The stake identities and their relative hand volumes, without results.

    A pre/post comparison attributes a bb/100 difference to composition only
    when the mix of stakes changed. The realized result at each stake is the
    performance being compared, so it stays out of the composition: two
    windows at the same stakes with the same relative volumes compare as the
    same composition even when one won and the other lost.
    """
    total = sum(exposure.hands for exposure in report.stake_exposure)
    if total == 0:
        return ()
    return tuple((exposure.big_blind_minor, exposure.hands / total) for exposure in report.stake_exposure)


def _check_comparison_windows(
    before: Window,
    after: Window,
    before_report: WindowReport,
    after_report: WindowReport,
) -> None:
    """Ordered, disjoint, bounded: the checks every pre/post comparison shares.

    Extracted so the paired analysis enforces exactly what compare_windows
    enforces -- a comparison whose windows interleave or overlap compares
    nothing, and strict cutoffs keep either side from seeing the other's
    future.
    """
    if before.end is not None and after.start is not None and before.end > after.start:
        raise ValueError("pre/post windows must be ordered and disjoint: before.end <= after.start")
    if before.end is None or after.start is None:
        raise ValueError("a pre/post comparison needs bounded windows: before.end and after.start")
    overlap = set(before_report.hand_ids) & set(after_report.hand_ids)
    if overlap:
        raise ValueError(f"the windows share {len(overlap)} hands: a pre/post comparison needs disjoint windows")


def compare_windows(
    db: Any,
    filters: Mapping[str, Any],
    before: Window,
    after: Window,
) -> WindowComparison:
    """Compare two fixed, disjoint, ordered windows.

    The windows must not overlap and must be ordered in time: a pre/post
    comparison whose windows interleave compares nothing. Both are bounded by
    strict cutoffs, so neither side can see the other's future.
    """
    before_report = window_report(db, filters, before)
    after_report = window_report(db, filters, after)
    _check_comparison_windows(before, after, before_report, after_report)

    delta_bb: float | None = None
    if before_report.bb_per_100 is not None and after_report.bb_per_100 is not None:
        delta_bb = round(after_report.bb_per_100 - before_report.bb_per_100, 4)
    composition_changed = (
        before_report.games != after_report.games
        or _stake_composition(before_report) != _stake_composition(after_report)
        or before_report.formats != after_report.formats
    )
    notes: list[str] = []
    if before_report.hands != after_report.hands:
        notes.append(
            f"Unequal volume: {before_report.hands} hands before vs {after_report.hands} after; "
            "rate differences over unequal volumes are not strength differences."
        )
    if composition_changed:
        notes.append(
            "Game or stake composition changed between the windows; part of any bb/100 difference is "
            "composition, not performance."
        )
    if before_report.sessions != after_report.sessions:
        notes.append(
            f"Session count changed ({before_report.sessions} vs {after_report.sessions}); the uncertainty "
            "unit differs between the two sides."
        )
    notes.append(
        "Descriptive comparison only: a bb/100 difference between fixed windows is not evidence of "
        "improvement, decline or a coaching effect."
    )
    return WindowComparison(
        before=before_report,
        after=after_report,
        delta_bb_per_100=delta_bb,
        delta_hands=after_report.hands - before_report.hands,
        delta_sessions=after_report.sessions - before_report.sessions,
        composition_changed=composition_changed,
        notes=tuple(notes),
    )


# ---------------------------------------------------------------------------
# Drilldown and #1061 export compatibility.
# ---------------------------------------------------------------------------


def window_hand_ids(db: Any, filters: Mapping[str, Any], window: Window) -> list[int]:
    """The window's source hands, through the engine's own drilldown.

    The report's ``hand_ids`` and this list come from the same compiled
    population, so a reader can open exactly the hands a window counted.
    Hand-count windows trim the series after the fact and are not expressible
    as an engine query; they are refused here rather than answered with the
    untrimmed population.
    """
    if window.hand_count is not None:
        raise ValueError(
            "a hand-count window is not an engine-expressible population: "
            "drill down through the report's hand_ids instead"
        )
    return run_hand_ids(db, _window_query(filters, window))


def export_window(
    db: Any,
    filters: Mapping[str, Any],
    window: Window,
    *,
    config: ExportConfig | None = None,
    study_id: str = "",
) -> ResearchExport:
    """The window's population as a #1061 privacy-preserving export.

    Calendar windows carry engine-expressible criteria, so they leave the
    machine under the same contract as any research export (redaction,
    small-cell suppression, deterministic manifest hash). Hand-count windows
    are refused: their criterion is a position in a chronological series, not
    a filter, and naming the hands would put hand ids into a shareable file.
    """
    if window.hand_count is not None:
        raise ValueError(
            "a hand-count window cannot be exported through #1061: its criterion is not engine-expressible "
            "and naming the hands would leak them"
        )
    return build_export(db, _window_query(filters, window), config=config, study_id=study_id)


def window_scope(db: Any, filters: Mapping[str, Any], window: Window) -> rb.PopulationScope:
    """The games, limits and rooms the window's population spans (#1061 scope)."""
    return rb.population_scope(db, _window_query(filters, window))


__all__ = [
    "BOOTSTRAP_LEVEL",
    "BOOTSTRAP_REPLICATES",
    "BOOTSTRAP_SEED",
    "CLUSTER_UNIT",
    "STATUS_BOOTSTRAP",
    "STATUS_NOT_RECORDED",
    "STATUS_PRICED",
    "STATUS_UNSUPPORTED",
    "EvCoverage",
    "HandRow",
    "StakeExposure",
    "Uncertainty",
    "Window",
    "WindowComparison",
    "WindowReport",
    "compare_windows",
    "export_window",
    "read_series",
    "window_hand_ids",
    "window_report",
    "window_scope",
]
