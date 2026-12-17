"""Money that may come in several currencies, as Ring Player Stats shows it.

A hero profile can span rooms that play in dollars and in euros. Their results are kept
apart per currency: adding -51.20 USD to +1.98 EUR gives a number in no currency at all,
and labelling it with one of them is a number that is simply wrong.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import SupportsFloat

from fpdb_3_legacy.localized_formats import format_currency

#: What a row without a currency is filed under, so it is never added to another one.
NO_CURRENCY = ""


def add_by_currency(totals: dict[str, float], currency: object, amount: SupportsFloat | None) -> None:
    """Add ``amount`` to the total of ``currency`` in ``totals``; ``None`` adds nothing."""
    if amount is None:
        return
    code = str(currency) if currency else NO_CURRENCY
    totals[code] = totals.get(code, 0.0) + float(amount)


def net_totals(stats: Mapping[str, object]) -> dict[str, float]:
    """The per-currency net of a dashboard or position entry.

    ``net_by_currency`` when the controller provided it; otherwise the older pair
    ``net`` / ``currency``, which a single-currency caller may still pass.
    """
    by_currency = stats.get("net_by_currency")
    if isinstance(by_currency, Mapping):
        return {str(code): float(value) for code, value in by_currency.items()}
    net = stats.get("net")
    if net is None:
        return {}
    return {str(stats.get("currency") or "EUR"): float(net)}  # type: ignore[arg-type]


def single_currency(totals: Mapping[str, float]) -> str | None:
    """The one currency of ``totals``, or ``None`` when there are several (or none)."""
    return next(iter(totals)) if len(totals) == 1 else None


def format_by_currency(totals: Mapping[str, float], *, fallback_currency: str = "EUR") -> str:
    """One signed amount per currency, largest result first, joined by a middle dot."""
    if not totals:
        return format_currency(0.0, fallback_currency)
    return " · ".join(
        format_currency(value, code or fallback_currency, show_plus=value > 0)
        for code, value in _ordered(totals.items())
    )


def tone(totals: Mapping[str, float]) -> str:
    """``green`` when every currency won, ``red`` when every one lost, ``normal`` otherwise."""
    values = [round(value, 2) for value in totals.values()]
    if values and all(value > 0 for value in values):
        return "green"
    if values and all(value < 0 for value in values):
        return "red"
    return "normal"


def _ordered(items: Iterable[tuple[str, float]]) -> list[tuple[str, float]]:
    """Currencies by the size of their result, then by code, so the order is stable."""
    return sorted(items, key=lambda item: (-abs(item[1]), item[0]))
