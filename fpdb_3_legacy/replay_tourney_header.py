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

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_number
from fpdb_3_legacy.tourney_payouts import TourneyFacts, tourney_facts

_FL = "fl"
_HORSE_GAMES = frozenset({("holdem", _FL), ("omahahilo", _FL), ("razz", _FL), ("studhi", _FL), ("studhilo", _FL)})
# The mixes a room runs, by the (game, limit) pairs they deal. A name is given only to a set that matches exactly:
# a tournament seen through a few of its hands would otherwise be called by the nearest mix, wrongly.
KNOWN_MIXES: tuple[tuple[str, frozenset[tuple[str, str]]], ...] = (
    ("HORSE", _HORSE_GAMES),
    ("HOSE", _HORSE_GAMES - {("razz", _FL)}),
    (
        "8-Game",
        frozenset(
            {
                ("27_3draw", _FL),
                ("holdem", _FL),
                ("omahahilo", _FL),
                ("razz", _FL),
                ("studhi", _FL),
                ("studhilo", _FL),
                ("holdem", "nl"),
                ("omahahi", "pl"),
            }
        ),
    ),
)
MIXED_HOLDEM_GAMES = frozenset({("holdem", _FL), ("holdem", "nl")})


def mixed_game_label(games: Iterable[tuple[str, str]]) -> str:
    """The name of the mix a tournament was played in, from its (game, limit) pairs; empty for a single game.

    HORSE, HOSE and the 8-Game are named when the games dealt are exactly theirs, and so is Mixed Hold'em
    (limit and no-limit hold'em). Any other mix, or a mix seen through only some of its games, is "Mixed games".
    """
    dealt = frozenset((str(category).lower(), str(limit).lower()) for category, limit in games if category)
    if len(dealt) <= 1:
        return ""
    for name, mix in KNOWN_MIXES:
        if dealt == mix:
            return name
    if dealt == MIXED_HOLDEM_GAMES:
        return _("Mixed Hold'em")
    return _("Mixed games")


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
    mixed = mixed_game_label([(row[0], row[1]) for row in games])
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
