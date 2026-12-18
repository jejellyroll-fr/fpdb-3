"""The report presets fpdb ships with, offered beside the user's own (#1090).

A built-in preset is a starting point, not a saved one: it lives in this module,
never in the settings file, so opening a report writes nothing, a user who
deletes their own presets does not get one back, and no copy is recreated at the
next start. It is chosen the way a saved preset is (#1089): previewed first,
applied as an unapplied edit, querying nothing. Turning one into something the
user may edit is an explicit **Save as a custom copy…**.

Two rules make the catalogue safe to ship against databases that differ:

* **capabilities first.** A built-in is only offered where the catalogue's scope
  is one the report reads and at least one of its criteria has a control on that
  report. A knockout preset never appears on a cash screen, and a preset asking
  for a field the screen has no control for is still offered, saying so in the
  preview (#1089) rather than disappearing.
* **values at use time.** A stake key carries the big blind, so it belongs to one
  database (``"100nl"``). The catalogue therefore asks for a *betting structure*
  or a set of *canonical ids*, and :func:`resolve` keeps what the report offers
  right now -- after the hero cascade, on this database. A built-in whose values
  have all gone is not offered at all, so a selection can never be widened to
  *All* to make an empty preset look applicable: the values simply are not there,
  and a subset with nothing in it stays *None* (#951).

One canonical id is deliberately *not* in an entry: ``6_holdem`` is Six-plus
(Six Deck) Hold'em, a different game that the rooms spell ``ShortDeck``,
``6+ Hold'em`` and the like, so *No Limit Hold'em* asks for ``holdem`` alone and a
database holding both keeps them apart.

Periods are stored as the names of #942 (``last7``), never as dates, so a
built-in means the last seven days whenever it is used, under the configured
``day_start``. The hero is not part of a preset (#1045) and neither is the
database: a built-in belongs to the catalogue, and its values are read from
whichever database is open.

Nothing here translates at import time. ``fpdb.pyw`` imports the reports, which
import the filter bar, which imports this module, and only then does startup
install the catalogue: a name translated in the table below would be frozen in
English for the life of the process. The table holds message ids (:func:`N_`)
and :func:`display_name` / :func:`display_description` translate them where they
are shown.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.filter_model import ReportCapabilities, Scope
from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.stake_keys import parse_stake_key
from fpdb_3_legacy.tourney_format import FORMAT_KNOCKOUT

__all__ = [
    "CATALOGUE",
    "BuiltinPreset",
    "Offered",
    "display_description",
    "display_name",
    "get",
    "is_offered",
    "keys_of",
    "resolve",
]

#: The prefix of every built-in key. A user preset id is twelve hexadecimal
#: characters of a uuid4, so the two can never name the same entry.
KEY_PREFIX: Final = "builtin:"

_BOTH: Final[frozenset[Scope]] = frozenset(Scope)
_CASH: Final[frozenset[Scope]] = frozenset({Scope.CASH})
_TOURNAMENT: Final[frozenset[Scope]] = frozenset({Scope.TOURNAMENT})


@dataclass(frozen=True)
class Offered:
    """The values a built-in asks for, read from what the report offers when it is used.

    ``keys`` are canonical ids the database may or may not hold (a game category,
    for instance); ``structures`` name a stake's betting structure, whose key also
    carries the big blind and therefore belongs to one database. Either way, only
    the values the report actually offers are kept, in the order it offers them.
    """

    keys: tuple[str, ...] = ()
    structures: tuple[str, ...] = ()


@dataclass(frozen=True)
class BuiltinPreset:
    """One shipped preset: a stable key, message ids, and the criteria it asks for."""

    key: str
    name: str  # a message id, translated where it is shown
    description: str  # a message id, translated where it is shown
    scopes: frozenset[Scope]
    criteria: Mapping[str, Any] = field(default_factory=dict)


#: What fpdb ships. Nothing here is stored, and no entry names a database, a
#: hero or a date: those are read from the report it is chosen on.
CATALOGUE: Final[tuple[BuiltinPreset, ...]] = (
    BuiltinPreset(
        f"{KEY_PREFIX}time:today",
        N_("Today"),
        N_("The hands and tournaments of the poker day you are in, from your day start hour."),
        _BOTH,
        {"period": {"preset": dp.TODAY, "start": None, "end": None}},
    ),
    BuiltinPreset(
        f"{KEY_PREFIX}time:last7",
        N_("Last 7 days"),
        N_("The last seven poker days, including today."),
        _BOTH,
        {"period": {"preset": dp.LAST_7_DAYS, "start": None, "end": None}},
    ),
    BuiltinPreset(
        f"{KEY_PREFIX}time:this_month",
        N_("This month"),
        N_("The poker days since the first of the month. A starting point for a review."),
        _BOTH,
        {"period": {"preset": dp.THIS_MONTH, "start": None, "end": None}},
    ),
    BuiltinPreset(
        f"{KEY_PREFIX}cash:nlhe",
        N_("No Limit Hold'em"),
        N_("Hold'em hands at the no limit stakes this database holds. Cash screens only."),
        _CASH,
        {
            "games": Offered(keys=("holdem",)),
            "stakes": Offered(structures=("nl",)),
        },
    ),
    BuiltinPreset(
        f"{KEY_PREFIX}cash:plo",
        N_("Pot Limit Omaha"),
        N_("Omaha High hands at the pot limit stakes this database holds. Cash screens only."),
        _CASH,
        {
            "games": Offered(keys=("omahahi",)),
            "stakes": Offered(structures=("pl",)),
        },
    ),
    BuiltinPreset(
        f"{KEY_PREFIX}tournament:knockouts_this_month",
        N_("Knockouts this month"),
        N_("Knockout tournaments of the month so far, on the screens that can tell a knockout from a freezeout."),
        _TOURNAMENT,
        {
            "tourney_format": FORMAT_KNOCKOUT,
            "period": {"preset": dp.THIS_MONTH, "start": None, "end": None},
        },
    ),
)

_BY_KEY: Final[dict[str, BuiltinPreset]] = {preset.key: preset for preset in CATALOGUE}


def get(key: str) -> BuiltinPreset | None:
    """The built-in preset with this stable key, or None for a user preset's id."""
    return _BY_KEY.get(key)


def display_name(preset: BuiltinPreset) -> str:
    """The preset's name, translated where it is shown and never stored."""
    return _(preset.name)


def display_description(preset: BuiltinPreset) -> str:
    """What the preset is for, translated where it is shown."""
    return _(preset.description)


def resolve(preset: BuiltinPreset, available: Mapping[str, tuple[str, ...]]) -> dict[str, Any]:
    """The criteria of ``preset`` for a report offering ``available`` values (#1090).

    ``available`` is what the report offers each multi-value criterion right now
    (``PresetEdit.options``): the values a database holds, after the hero cascade.
    An :class:`Offered` criterion keeps those of its values the report has.

    A criterion the report has no control for keeps the ids the catalogue names,
    or *None* when they cannot be named without the database's keys, so the
    preview can still report it as unsupported instead of dropping it. Nothing is
    ever widened: a subset that matches nothing stays *None*, never *All*.
    """
    criteria: dict[str, Any] = {}
    for criterion, asked in preset.criteria.items():
        if not isinstance(asked, Offered):
            criteria[criterion] = asked
            continue
        offered = available.get(criterion)
        if offered is None:  # this report has no control for it
            criteria[criterion] = _subset(asked.keys) if asked.keys else _none()
            continue
        criteria[criterion] = _subset([key for key in offered if _matches(key, asked)])
    return criteria


def is_offered(
    preset: BuiltinPreset,
    capabilities: ReportCapabilities,
    available: Mapping[str, tuple[str, ...]],
    shown: frozenset[str] | set[str],
) -> bool:
    """Whether this report is worth offering ``preset`` on (#1090).

    Three things have to hold: the report reads a scope the preset is for, it
    shows at least one of the criteria the preset names (nothing else would be a
    starting point), and every value the preset asks for that this report offers
    still exists there. The last one is what keeps a new user from picking a
    preset that can only load nothing: a database with no pot limit stake is not
    offered *Pot Limit Omaha*, and a room's Hold'em stored under one category is
    offered the category it has.
    """
    if not preset.scopes & capabilities.scopes:
        return False
    if not shown & set(preset.criteria):
        return False
    resolved = resolve(preset, available)
    return not any(criterion in available and not keys_of(resolved.get(criterion)) for criterion in resolved)


def keys_of(value: Any) -> tuple[str, ...]:
    """The values a resolved subset holds; nothing for All, None, a range or a period."""
    if not isinstance(value, Mapping) or value.get("mode") != "subset":
        return ()
    values = value.get("values")
    return tuple(values) if isinstance(values, list) else ()


def _matches(key: str, asked: Offered) -> bool:
    """Whether an offered value is one the preset asks for."""
    if key in asked.keys:
        return True
    return bool(asked.structures) and _structure(key) in asked.structures


def _structure(key: str) -> str | None:
    """A stake key's betting structure; None for anything that is not a stake."""
    try:
        structure, _big_blind = parse_stake_key(key)
    except ValueError:
        return None
    return structure


def _subset(values: Any) -> dict[str, Any]:
    """A subset, or *None* when nothing matched: a selection with no values is never *All*."""
    keys = list(values)
    return {"mode": "subset", "values": keys} if keys else _none()


def _none() -> dict[str, Any]:
    return {"mode": "none", "values": []}
