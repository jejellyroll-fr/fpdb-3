"""Dated series derivatives of the longitudinal windows (#1062, second tranche).

The first tranche (:mod:`research_longitudinal`) reports what a fixed window
*means*; this module reads the same per-hand series *along* its axis: the
dated stake-transition events, the per-session bankroll quotes a time-series
graph draws, and the incremental watermark a stored study refreshes from.
Everything here is a derivative of :func:`research_longitudinal.read_series`
and :func:`session_analytics.build_sessions` -- no second analytics engine,
no new population definition, no network, nothing live.

Descriptive only, as the first tranche: an observed transition or a rising
quote curve is not evidence of skill, coaching or a recommendation to move
up, and every public function says so in its docstring.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from .hud_day import parse_time
from .research_longitudinal import HandRow, Window, read_series
from .session_analytics import build_sessions

#: The transition directions: the big blind rose, fell, or stayed level
#: within one currency.
DIRECTION_UP: Final = "up"
DIRECTION_DOWN: Final = "down"
DIRECTION_FLAT: Final = "flat"

#: The two stakes cannot be ordered: the currency changed, or a side has no
#: usable big blind, and guessing an order between them would invent a move.
DIRECTION_INCOMPARABLE: Final = "incomparable"


# ---------------------------------------------------------------------------
# Dated stake-transition events.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StakeTransition:  # pylint: disable=too-many-instance-attributes  # one recorded field per side of the change, read together
    """One dated change of the played stake along the series.

    Fires when the big blind, the currency or the game category changes
    between two consecutive hands -- a move from NLHE to PLO at the same big
    blind is a transition too. ``direction`` orders the big blinds within one
    currency only; a currency change, or a side without a usable big blind,
    makes the two stakes ``incomparable`` rather than guessing an order
    between them.
    """

    at: datetime
    hand_id: int
    from_currency: str
    to_currency: str
    from_big_blind_minor: float
    to_big_blind_minor: float
    from_game: str
    to_game: str
    direction: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "at": str(self.at),
            "hand_id": self.hand_id,
            "from_currency": self.from_currency,
            "to_currency": self.to_currency,
            "from_big_blind_minor": self.from_big_blind_minor,
            "to_big_blind_minor": self.to_big_blind_minor,
            "from_game": self.from_game,
            "to_game": self.to_game,
            "direction": self.direction,
        }


def stake_transitions(rows: Sequence[HandRow]) -> tuple[StakeTransition, ...]:
    """The dated stake changes of a chronological series, in order.

    Descriptive only: an observed transition -- including a move up -- is not
    evidence of skill and not a recommendation to move up.
    """
    transitions: list[StakeTransition] = []
    previous: HandRow | None = None
    for row in rows:
        if previous is not None and (
            row.big_blind_minor != previous.big_blind_minor
            or row.currency != previous.currency
            or row.game != previous.game
        ):
            if row.currency == previous.currency and row.big_blind_minor > 0 and previous.big_blind_minor > 0:
                if row.big_blind_minor > previous.big_blind_minor:
                    direction = DIRECTION_UP
                elif row.big_blind_minor < previous.big_blind_minor:
                    direction = DIRECTION_DOWN
                else:
                    direction = DIRECTION_FLAT
            else:
                direction = DIRECTION_INCOMPARABLE
            transitions.append(
                StakeTransition(
                    at=row.start_time,
                    hand_id=row.hand_id,
                    from_currency=previous.currency,
                    to_currency=row.currency,
                    from_big_blind_minor=previous.big_blind_minor,
                    to_big_blind_minor=row.big_blind_minor,
                    from_game=previous.game,
                    to_game=row.game,
                    direction=direction,
                )
            )
        previous = row
    return tuple(transitions)


# ---------------------------------------------------------------------------
# The per-session bankroll quotes.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SessionQuote:  # pylint: disable=too-many-instance-attributes  # one recorded field per candle dimension, read together
    """One session's bankroll candle in bb, chaining across the window.

    ``open_bb`` is the cumulative bb carried into the session, ``close_bb``
    the cumulative bb after it, ``high_bb``/``low_bb`` the extremes of the
    curve inside it; consecutive quotes chain (a close is the next open).
    bb figures are unitless, so they stay across a currency change, as in the
    window report. A session with no usable big blind carries null bb figures
    and does not advance the curve; ``high_bb``/``low_bb`` are null when the
    session mixes hands with and without a usable big blind, because the
    extremes would be partial.
    """

    number: int
    start: datetime
    end: datetime
    hands: int
    open_bb: float | None
    high_bb: float | None
    low_bb: float | None
    close_bb: float | None
    profit_bb: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "start": str(self.start),
            "end": str(self.end),
            "hands": self.hands,
            "open_bb": self.open_bb,
            "high_bb": self.high_bb,
            "low_bb": self.low_bb,
            "close_bb": self.close_bb,
            "profit_bb": self.profit_bb,
        }


def session_quotes(rows: Sequence[HandRow]) -> tuple[SessionQuote, ...]:
    """One bankroll candle per session of the series, in order.

    The segmentation is the Session Viewer's own
    (:func:`session_analytics.build_sessions`: a 30-minute gap or a currency
    change ends a session); the candles only reshape its per-session figures
    into a chained open/high/low/close curve. Descriptive only: a rising
    curve is not evidence of skill and not a recommendation to move up.
    """
    # The same order build_sessions sorts by, so the chunks below align with
    # the sessions exactly.
    ordered = sorted(rows, key=lambda row: (calendar.timegm(row.start_time.utctimetuple()), row.hand_id))
    sessions = build_sessions([row.session_row() for row in ordered])
    quotes: list[SessionQuote] = []
    cumulative = 0.0
    cursor = 0
    for session in sessions:
        chunk = ordered[cursor : cursor + len(session.hand_ids)]
        cursor += len(session.hand_ids)
        if session.profit_bb is None:
            quotes.append(
                SessionQuote(
                    number=session.number,
                    start=chunk[0].start_time,
                    end=chunk[-1].start_time,
                    hands=session.hands,
                    open_bb=None,
                    high_bb=None,
                    low_bb=None,
                    close_bb=None,
                    profit_bb=None,
                )
            )
            continue
        open_bb = cumulative
        close_bb = open_bb + session.profit_bb
        quotes.append(
            SessionQuote(
                number=session.number,
                start=chunk[0].start_time,
                end=chunk[-1].start_time,
                hands=session.hands,
                open_bb=open_bb,
                high_bb=(open_bb + session.peak_bb) if session.peak_bb is not None else None,
                low_bb=(open_bb + session.low_bb) if session.low_bb is not None else None,
                close_bb=close_bb,
                profit_bb=session.profit_bb,
            )
        )
        cumulative = close_bb
    return tuple(quotes)


# ---------------------------------------------------------------------------
# The incremental watermark.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SeriesWatermark:
    """The position a series was read up to, for an incremental refresh.

    A stored study keeps the watermark of its last read and asks for the rows
    strictly after it, so a refresh reads the new hands instead of the whole
    history. The position is a (start time, hand id) pair: hands sharing a
    timestamp are ordered by hand id, the same order the series SQL uses.
    """

    last_start_time: datetime | None = None
    last_hand_id: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "last_start_time": str(self.last_start_time) if self.last_start_time is not None else None,
            "last_hand_id": self.last_hand_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SeriesWatermark:
        """The watermark a JSON round-trip handed back."""
        raw_time = data.get("last_start_time")
        raw_id = data.get("last_hand_id")
        return cls(
            last_start_time=parse_time(raw_time) if raw_time else None,
            last_hand_id=int(raw_id) if raw_id is not None else None,
        )


def read_series_since(
    db: Any,
    filters: Mapping[str, Any],
    watermark: SeriesWatermark,
) -> tuple[list[HandRow], SeriesWatermark]:
    """The rows strictly after a watermark, and the watermark they advance it to.

    The lower bound goes to the engine as the inclusive ``date_from`` filter
    at the watermark's timestamp; the rows at that exact timestamp are then
    dropped in Python against the (start time, hand id) position, so a hand
    sharing the watermark's timestamp with a higher hand id is new and one
    already read is not re-read. An empty watermark reads the whole history,
    and a watermark past the last hand returns no rows and stays unchanged.
    The filters must not carry their own date bounds, as with windows, and
    the series stays per player. Local only: nothing here monitors a live
    session or calls a network.
    """
    if watermark.last_start_time is None:
        rows = read_series(db, filters, Window())
    else:
        rows = read_series(db, filters, Window(start=watermark.last_start_time))
        position = (
            watermark.last_start_time,
            watermark.last_hand_id if watermark.last_hand_id is not None else -1,
        )
        rows = [row for row in rows if (row.start_time, row.hand_id) > position]
    if not rows:
        return [], watermark
    last = rows[-1]
    return rows, SeriesWatermark(last_start_time=last.start_time, last_hand_id=last.hand_id)


__all__ = [
    "DIRECTION_DOWN",
    "DIRECTION_FLAT",
    "DIRECTION_INCOMPARABLE",
    "DIRECTION_UP",
    "SeriesWatermark",
    "SessionQuote",
    "StakeTransition",
    "read_series_since",
    "session_quotes",
    "stake_transitions",
]
