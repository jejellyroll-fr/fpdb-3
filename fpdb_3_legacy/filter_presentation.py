"""How a compact selector says what it holds (#1089). Qt-free.

A closed selector is three words long at most -- **All**, **None**, the one value
it holds, or **N selected** -- and the whole of it behind that line: a tooltip, an
accessible description, and the detail a preview can expand. This module is that
vocabulary, and nothing else: no database, no preset, no predicate, no storage.
The multi-select of the filter sidebar and its preset selector both draw on it,
and the annotation pickers of #1083/#976 can say the same things the same way
without sharing their own semantics with this one.

Nothing here translates a name at import time. ``fpdb.pyw`` imports the hand
viewer, which imports the filters, which imports this module, and only then does
startup install the catalogue: a table translated here would be frozen in English
for the life of the process, and the date selector would stay English under a
French catalogue. The tables below therefore hold message ids (:func:`N_`), and
the functions that hand a name to a widget translate it when it is shown.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.tourney_format import FORMAT_ALL, FORMAT_FREEZEOUT, FORMAT_KNOCKOUT

__all__ = [
    "ALL",
    "MANY",
    "NONE",
    "ONE",
    "Summary",
    "combined",
    "format_label",
    "period_label",
    "range_text",
    "summarize",
]

#: The four things a closed selector of several values can be showing.
ALL: Final = "all"
NONE: Final = "none"
ONE: Final = "one"
MANY: Final = "many"

#: A period preset as the sidebar lists it, by message id. One source of truth: the
#: date selector, the applied chip and a preset preview name the same range the same way.
PERIOD_MESSAGES: Final[dict[str, str]] = {
    dp.ALL_HISTORY: N_("All history"),
    dp.TODAY: N_("Today"),
    dp.LAST_7_DAYS: N_("Last 7 days"),
    dp.THIS_MONTH: N_("This month"),
    dp.THIS_YEAR: N_("This year"),
    dp.CUSTOM: N_("Custom dates"),
}

#: The tournament formats a preset can name, as the format selector shows them, by message id.
FORMAT_MESSAGES: Final[dict[str, str]] = {
    FORMAT_ALL: N_("All tournaments"),
    FORMAT_KNOCKOUT: N_("Knockouts only"),
    FORMAT_FREEZEOUT: N_("Freezeouts only"),
}


@dataclass(frozen=True)
class Summary:
    """One line for a closed control, and the whole of what it stands for.

    ``text`` is what the control draws, ``detail`` is the value of every row it
    holds (one per line, for a tooltip or a screen reader), and ``kind`` is which
    of the four states this is -- a caller styling a control or a test asserting a
    state reads that instead of comparing translated words.
    """

    kind: str
    text: str
    detail: str = ""
    labels: tuple[str, ...] = field(default_factory=tuple)

    @property
    def many(self) -> bool:
        """True for "N selected", the one state that hides which values they are."""
        return self.kind == MANY

    def named(self, label: str) -> str:
        """``Games: 2 selected`` -- what a screen reader announces, name and value."""
        return combined(label, self.text)


def combined(label: str, value: str) -> str:
    """``Games: 2 selected``; the value alone when the control has no name of its own."""
    return f"{label}: {value}" if label else value


def summarize(mode: str, labels: Sequence[str]) -> Summary:
    """All, None, the one label, or a count -- never an empty line for a selection.

    ``labels`` are the labels of the values the control holds, in its own order.
    A subset holding one label says the label; holding several, it says how many
    and keeps the list in the detail, so a long selection stays one line wide.
    """
    shown = tuple(labels)
    if mode == ALL:
        return Summary(ALL, _("All"))
    if mode == NONE:
        return Summary(NONE, _("None"))
    if not shown:  # a subset with nothing in it is None, as the model reports it
        return Summary(NONE, _("None"))
    if len(shown) == 1:
        return Summary(ONE, shown[0], shown[0], shown)
    return Summary(MANY, _("{n} selected").format(n=len(shown)), "\n".join(shown), shown)


def period_label(preset: str) -> str:
    """A date preset's name; an unknown one is shown by its id, never dropped."""
    return _(PERIOD_MESSAGES.get(preset, preset))


def format_label(format_: str | None) -> str:
    """A tournament format's name; ``None`` is "all of them", as the selector says."""
    return _(FORMAT_MESSAGES.get(format_ or FORMAT_ALL, format_ or FORMAT_ALL))


def range_text(low: int | None, high: int | None) -> str:
    """A from-to criterion in words: any, up to N, N or more, one value or a span."""
    if low is None and high is None:
        return _("Any")
    if low is None:
        return _("up to {high}").format(high=high)
    if high is None:
        return _("{low} or more").format(low=low)
    if low == high:
        return str(low)
    return f"{low}\u2013{high}"
