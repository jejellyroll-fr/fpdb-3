"""What a profit graph may write next to a money curve (#1140).

A curve cumulates every row its query returned. When the population spans several
currencies the running total is in none of them -- -51.20 USD added to 1.98 EUR is not
-49.22 of anything -- so the legend writes no figure and names the currencies instead.
That is the rule Ring Player Stats already follows for its KPI tile (#1106): one currency,
one figure; several, never a sum.
"""

from __future__ import annotations

from collections.abc import Iterable

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import currency_symbol, format_currency, format_number

#: What a row without a currency counts as, so it is never added to a real one.
NO_CURRENCY = ""


def population_currencies(codes: Iterable[object]) -> tuple[str, ...]:
    """The distinct currencies of a population, sorted so the legend reads the same twice."""
    return tuple(sorted({str(code) if code else NO_CURRENCY for code in codes}))


def money_figure(amount: float, currencies: tuple[str, ...], *, big_blinds: bool = False) -> str:
    """The figure a legend may write for a cumulative money value: one currency, or none."""
    if big_blinds:
        # Big blinds are one unit whatever the money: summing them is honest.
        return f"{format_number(amount)} BB"
    code = currencies[0] if len(currencies) == 1 else None
    if code is None:
        return _("no total (several currencies: %(currencies)s)") % {"currencies": ", ".join(currencies)}
    if code == NO_CURRENCY:
        # An empty symbol would make Qt fall back to the locale's own currency.
        return format_number(amount, show_plus=True)
    return format_currency(amount, code, show_plus=True)


def axis_label(currencies: tuple[str, ...], *, big_blinds: bool = False) -> str:
    """The unit on the y axis: big blinds, one currency's symbol, or the note saying several."""
    if big_blinds:
        return "BB"
    code = currencies[0] if len(currencies) == 1 else None
    if code is None:
        return _("Mixed currencies")
    return currency_symbol(code) if code else ""
