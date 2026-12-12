"""The tournament lines of the replayer's header: the game mix, the clock and the tournament's figures (#1013).

The pure parts (what the lines say) come first; the one database read comes
last. Nothing here draws: the replayer asks for strings and paints them.

* the mix: a tournament that changes game between hands is a HORSE or an
  8-Game, and the game on screen is only one of its games;
* the clock: how far into the tournament the hand on screen was dealt, against
  the span of the hands stored for it;
* the figures: the room's tournament number, the buy-in, the field and the
  prize pool, as far as they are stored.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_number
from fpdb_3_legacy.tourney_payouts import TourneyFacts, tourney_facts

MIXED_HORSE = "HORSE"
MIXED_8_GAME = "8-Game"
# Games and limits that only the 8-Game spreads over: HORSE is all fixed limit, and none of these.
_EIGHT_GAME_CATEGORIES = frozenset({"27_3draw", "badugi"})
_EIGHT_GAME_LIMITS = frozenset({"nl", "pl"})


def mixed_game_label(categories: Collection[str], limit_types: Collection[str]) -> str:
    """The name of the mix, HORSE or 8-Game, for the games a tournament was played in; empty for a single game.

    Limit and no-limit hold'em are two games of the 8-Game, so one category is not
    enough to tell a single game from a mix: a second limit makes it one too.
    """
    cats = {str(category).lower() for category in categories if category}
    limits = {str(limit).lower() for limit in limit_types if limit}
    if len(cats) <= 1 and len(limits) <= 1:
        return ""
    if cats & _EIGHT_GAME_CATEGORIES or limits & _EIGHT_GAME_LIMITS:
        return MIXED_8_GAME
    return MIXED_HORSE


def _hours_minutes(minutes: int) -> str:
    return f"{minutes // 60:02d}h {minutes % 60:02d}m"


def tournament_clock(hand_start: datetime | None, first: datetime | None, last: datetime | None) -> str:
    """How far into the tournament a hand was dealt, as "Tournament time: 01h 05m / 03h 12m".

    Empty when a time is unknown, or when the tournament's stored hands span no time.
    """
    if hand_start is None or first is None or last is None:
        return ""
    total = int((last - first).total_seconds() // 60)
    if total <= 0:
        return ""
    elapsed = min(total, max(0, int((hand_start - first).total_seconds() // 60)))
    return _("Tournament time: %(elapsed)s / %(total)s") % {
        "elapsed": _hours_minutes(elapsed),
        "total": _hours_minutes(total),
    }


def tournament_figures(facts: TourneyFacts) -> str:
    """The tournament's figures on one line, leaving out what is not stored.

    For instance "Tournament #123  ·  Buy-in $10.00  ·  90 entries  ·  Prize pool $900.00".
    """
    currency = facts.currency or "USD"
    parts: list[str] = []
    if facts.number:
        parts.append(_("Tournament #%s") % facts.number)
    if facts.buy_in:
        parts.append(_("Buy-in %s") % format_currency(facts.buy_in / 100, currency))
    if facts.entries:
        parts.append(_("%s entries") % format_number(facts.entries, 0))
    if facts.prize_pool:
        parts.append(_("Prize pool %s") % format_currency(facts.prize_pool / 100, currency))
    return "  ·  ".join(parts)


def span_of(times: Iterable[datetime | None]) -> tuple[datetime, datetime] | None:
    """The first and last of the times that are known; None when none is."""
    known = [moment for moment in times if moment is not None]
    return (min(known), max(known)) if known else None


@dataclass(frozen=True)
class TourneyHeader:
    """What the header says of the tournament a hand belongs to."""

    mixed_label: str = ""
    figures: str = ""
    first_hand: datetime | None = None
    last_hand: datetime | None = None

    def clock(self, hand_start: datetime | None) -> str:
        return tournament_clock(hand_start, self.first_hand, self.last_hand)


def load_tourney_header(db: Any, tourney_id: int) -> TourneyHeader:
    """Read a tournament's games, figures and the span of its stored hands (parameterised queries)."""
    figures = tournament_figures(tourney_facts(db, tourney_id))
    cursor = db.get_cursor()
    cursor.execute(db.sql.query["selectTourneyGames"], (tourney_id,))
    games = cursor.fetchall()
    mixed = mixed_game_label([row[0] for row in games], [row[1] for row in games])
    cursor.execute(db.sql.query["selectTourneyHandSpan"], (tourney_id,))
    row = cursor.fetchone()
    span = span_of(_as_datetime(value) for value in row) if row else None
    return TourneyHeader(mixed, figures, *(span or (None, None)))


def _as_datetime(value: Any) -> datetime | None:
    """A time column as the drivers return it: a datetime, or the text SQLite stores."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value[:19])
        except ValueError:
            return None
    return None
