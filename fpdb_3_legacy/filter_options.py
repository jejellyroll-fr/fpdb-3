"""Readable labels, groups and order for the filter values (#951).

Qt-free. The legacy sidebar keeps its stored keys (``"2nl"``, ``"500,50,USD"``):
they are what presets, queries and the hero cascade use. This module turns a key
into what the user reads, in the one place that decides it:

* ``Option``: the key, its label, its group and its sort key;
* ``stake_option`` / ``buyin_option``: the descriptors of cash stakes and
  tournament buy-ins.

A buy-in that was never read from the room (**Unknown**) is not a **Freeroll**
(a buy-in of zero): the two used to be shown as ``None`` and ``$0.00``.
"""

from __future__ import annotations

from dataclasses import dataclass

from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency
from fpdb_3_legacy.stake_keys import parse_stake_key

__all__ = ["UNKNOWN_BUYIN_KEY", "Option", "buyin_option", "parse_buyin_key", "stake_option"]

#: The stored key of a tournament whose buy-in and fee were never read.
UNKNOWN_BUYIN_KEY = "None"

_LIMIT_TYPES = {
    "fl": N_("Fixed Limit"),
    "nl": N_("No Limit"),
    "pl": N_("Pot Limit"),
    "cn": N_("Cap No Limit"),
    "hp": N_("Half Pot Limit"),
}


@dataclass(frozen=True)
class Option:
    key: str
    label: str
    group: str | None = None
    sort_key: tuple[int, ...] = (0,)


def parse_buyin_key(key: str) -> tuple[int, int, str]:
    """``"500,50,USD"`` to ``(500, 50, "USD")``, accepting the historical two-part form."""
    buyin, fee, *currency = key.split(",")
    return int(buyin), int(fee), currency[0] if currency else ""


def stake_option(key: str) -> Option:
    """``"2nl"``: ``NL2 (BB 0.02)``, grouped by betting structure, sorted by big blind.

    ``"Nonefl"`` (#1311) is the unknown-stakes box: it labels as such and sorts
    with the other unknowns, the way ``buyin_option`` treats ``UNKNOWN_BUYIN_KEY``.
    """
    try:
        limit_type, big_blind = parse_stake_key(key)
    except ValueError:
        return Option(key, key)
    name = _(_LIMIT_TYPES[limit_type]) if limit_type in _LIMIT_TYPES else limit_type.upper()
    if big_blind is None:
        return Option(key, _("Unknown stakes"), name, (-1,))
    label = _("{structure}{bb} (BB {amount})").format(
        structure=limit_type.upper(),
        bb=big_blind,
        amount=f"{big_blind / 100:.2f}",
    )
    return Option(key, label, name, (big_blind,))


def buyin_option(key: str) -> Option:
    """A buy-in: its total (and the split when there is a fee), grouped by currency."""
    if key == UNKNOWN_BUYIN_KEY:
        return Option(key, _("Unknown buy-in"), None, (-1,))
    try:
        buyin, fee, currency = parse_buyin_key(key)
    except ValueError:
        return Option(key, key)
    code = currency or "USD"
    sort_key = (buyin + fee, buyin)
    group = currency or "?"
    if buyin + fee == 0:
        return Option(key, _("Freeroll"), group, sort_key)
    total = format_currency((buyin + fee) / 100, code)
    if fee == 0:
        return Option(key, total, group, sort_key)
    label = _("{total} ({buyin} + {fee})").format(
        total=total,
        buyin=format_currency(buyin / 100, code),
        fee=format_currency(fee / 100, code),
    )
    return Option(key, label, group, sort_key)
